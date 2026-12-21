"""Measure W-08's HTTP budgets against a disposable PostgreSQL database.

Run explicitly with pytest -s tests/integration/memory_access_audit_load.py.
Set MANTLE_TEST_MEMORY_ACCESS_AUDIT_REPORT to also save the JSON report.
"""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.bench.http_reads import p95
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.core.secrets import init_secrets, load_secrets
from mantle.core.settings import Settings
from mantle.gateway.app import create_app
from mantle.gateway.authentication import resolve_principal
from mantle.gateway.fakes import FakeReadiness
from mantle.substrate import memory
from mantle.substrate.database import Database

BUDGETS = Path(__file__).resolve().parents[2] / "bench/budgets.json"
TENANTS = (
    (UUID(int=89001), "01937fc9-2900-7000-8911-", "01937fc9-2900-7000-8921-"),
    (UUID(int=89002), "01937fc9-2900-7000-8912-", "01937fc9-2900-7000-8922-"),
)
BOT = UUID(int=89003)
ROWS, HISTORY_DAYS, QUERY_DAYS = 100_000, 60, 30
SAMPLES, WARMUP = 80, 12
RECALL_LIMIT, PAGE_LIMIT = 10, 40
QUERIES = ("calibration", "reference", "measurement", "spectrometer")

_MEMORIES = """
    INSERT INTO public.memory_items (
        id, owner_kind, owner_id, scope_id, kind, content, provenance, created_at, updated_at
    )
    SELECT (%s || lpad(n::text, 12, '0'))::uuid, 'user', %s, %s, 'fact',
        COALESCE((%s::text[])[1 + (n %% 64)], 'inventory') || ' observation ' || n::text,
        '{}', %s, %s
    FROM generate_series(1, %s) AS n
"""
_AUDIT = """
    INSERT INTO public.memory_access_log (
        id, owner_kind, owner_id, at, actor, op, memory_ids, scope_id, decision
    )
    SELECT (%s || lpad(n::text, 12, '0'))::uuid, 'user', %s,
        %s::timestamptz - n * %s::interval,
        CASE WHEN n %% 2 = 0 THEN jsonb_build_object('kind', 'user', 'id', %s::uuid)
             ELSE jsonb_build_object('kind', 'bot', 'id', %s::uuid, 'user_id', %s::uuid)
        END,
        CASE WHEN n %% 3 = 0 THEN 'recall' ELSE 'read' END,
        ARRAY[(%s || lpad((1 + (n %% 256))::text, 12, '0'))::uuid], %s, 'allow'
    FROM generate_series(1, %s) AS n
"""


def _seed(urls: DatabaseUrls, now: datetime) -> str:
    with psycopg.connect(psycopg_url(urls.admin)) as conn:
        postgres = conn.info.parameter_status("server_version")
        assert postgres is not None
        for owner, memory_prefix, audit_prefix in TENANTS:
            scope = f"user:{owner}"
            conn.execute(
                "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                "VALUES (%s, 'user', %s, 'project')",
                (scope, owner),
            )
            memories = conn.execute(
                _MEMORIES, (memory_prefix, owner, scope, list(QUERIES), now, now, ROWS)
            )
            assert memories.rowcount == ROWS
            audit = conn.execute(
                _AUDIT,
                (
                    audit_prefix,
                    owner,
                    now,
                    timedelta(days=HISTORY_DAYS) / ROWS,
                    owner,
                    BOT,
                    owner,
                    memory_prefix,
                    scope,
                    ROWS,
                ),
            )
            assert audit.rowcount == ROWS
    with psycopg.connect(psycopg_url(urls.admin), autocommit=True) as conn:
        conn.execute("VACUUM (ANALYZE) public.memory_items")
        conn.execute("VACUUM (ANALYZE) public.memory_search_terms")
        conn.execute("ANALYZE public.memory_access_log")
    return postgres


def _authenticate(app: FastAPI, owner: UUID) -> None:
    principal = _issue_principal(kind=PrincipalKind.SESSION, user_id=owner, session_id=owner)
    app.dependency_overrides[resolve_principal] = FakeAuth(principal).resolve_principal


async def _measure_audit(client: AsyncClient, app: FastAPI, now: datetime) -> dict[str, float]:
    start = now - timedelta(days=QUERY_DAYS)
    timings: dict[str, list[float]] = {key: [] for key in ("all", "actor", "op", "memory_id")}
    for index in range(WARMUP + SAMPLES):
        owner, prefix, _ = TENANTS[index % len(TENANTS)]
        _authenticate(app, owner)
        filters = {
            "actor": str(BOT),
            "op": "recall",
            "memory_id": f"{prefix}000000000001",
        }
        for name, samples in timings.items():
            params = {"view": "access", "from": start.isoformat(), "to": now.isoformat()}
            if name in filters:
                params[name] = filters[name]
            before = perf_counter()
            reply = await client.get("/v1/memory/audit", params={**params, "limit": PAGE_LIMIT})
            elapsed_ms = (perf_counter() - before) * 1000
            assert reply.status_code == 200, reply.text
            page = reply.json()
            assert page["next_cursor"] and len(page["items"]) == PAGE_LIMIT
            for entry in page["items"]:
                assert entry["owner"] == {"kind": "user", "id": str(owner)}
                assert start <= datetime.fromisoformat(entry["at"]) < now
                if name == "actor":
                    assert entry["actor"]["id"] == filters[name]
                elif name == "op":
                    assert entry["op"] == filters[name]
                elif name == "memory_id":
                    assert filters[name] in entry["memory_ids"]
            if index >= WARMUP:
                samples.append(elapsed_ms)
    return {name: p95(samples) for name, samples in timings.items()}


async def _skip_audit(*_args: object, **_kwargs: object) -> None:
    """Isolate audit append overhead during the baseline sample."""


async def _measure_recall(client: AsyncClient, app: FastAPI) -> tuple[float, float]:
    baseline: list[float] = []
    audited: list[float] = []
    for index in range(WARMUP + SAMPLES):
        owner, _, _ = TENANTS[index % len(TENANTS)]
        repetition, query_index = divmod(index // len(TENANTS), len(QUERIES))
        query = QUERIES[query_index]
        _authenticate(app, owner)
        returned: list[list[str]] = []
        for samples in (baseline, audited) if repetition % 2 == 0 else (audited, baseline):
            # Switching only this call retains both scope filtering and the legacy read event.
            with pytest.MonkeyPatch.context() as patch:
                if samples is baseline:
                    patch.setattr(memory, "record_reads", _skip_audit)
                before = perf_counter()
                reply = await client.post(
                    "/v1/memory/recall",
                    json={"scopes": [f"user:{owner}"], "query": query, "limit": RECALL_LIMIT},
                )
                elapsed_ms = (perf_counter() - before) * 1000
            assert reply.status_code == 200, reply.text
            hits = reply.json()
            assert len(hits) == RECALL_LIMIT
            assert all(hit["memory"]["owner_id"] == str(owner) for hit in hits)
            returned.append([hit["memory"]["id"] for hit in hits])
            if index >= WARMUP:
                samples.append(elapsed_ms)
        assert returned[0] == returned[1]
    return p95(baseline), p95(audited)


@pytest.mark.integration
async def test_memory_access_audit_load(migrated_database: DatabaseUrls, tmp_path: Path) -> None:
    clock = FakeClock(SystemClock().now())
    now = clock.now()
    postgres = _seed(migrated_database, now)
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    app = create_app(
        Settings(features=frozenset({"m1", "m2", "m3"}), embedding_socket=None, smtp_host=None),
        readiness=FakeReadiness(),
    )
    app.state.memory_clock = app.state.memory_audit_clock = clock
    app.state.secrets = load_secrets(secrets)

    database = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        app.state.databases = SimpleNamespace(get=AsyncMock(return_value=database))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            query_ms = await _measure_audit(client, app, now)
            baseline_ms, audited_ms = await _measure_recall(client, app)
    finally:
        await database.close()

    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        actual = conn.execute(
            "SELECT count(*) FROM public.memory_access_log WHERE owner_id = ANY(%s) "
            "AND at = %s AND op = 'recall' AND cardinality(memory_ids) = %s",
            ([owner for owner, _, _ in TENANTS], now, RECALL_LIMIT),
        ).fetchone()
        assert actual == (WARMUP + SAMPLES,)

    increase_ms = audited_ms - baseline_ms
    report = {
        "postgres": postgres,
        "transport": "in-process ASGI, fixed browser principals, PostgreSQL as mantle_app",
        "recall_baseline": "same HTTP route and scope checks with the W-08 append stubbed",
        "tenants": len(TENANTS),
        "memories_per_tenant": ROWS,
        "audit_rows_per_tenant": ROWS,
        "audit_history_days": HISTORY_DAYS,
        "audit_query_days": QUERY_DAYS,
        "audit_page_limit": PAGE_LIMIT,
        "warmup_samples_per_variant": WARMUP,
        "samples_per_variant": SAMPLES,
        "recall_baseline_p95_ms": round(baseline_ms, 2),
        "recall_audited_p95_ms": round(audited_ms, 2),
        "recall_p95_increase_ms": round(increase_ms, 2),
        "query_30d_p95_ms_by_filter": {name: round(ms, 2) for name, ms in query_ms.items()},
    }
    evidence = json.dumps(report, indent=2) + "\n"
    print(evidence, end="")
    report_path = os.environ.get("MANTLE_TEST_MEMORY_ACCESS_AUDIT_REPORT")
    if report_path:
        Path(report_path).write_text(evidence, encoding="utf-8")

    budget = json.loads(BUDGETS.read_text("utf-8"))["memory_access_audit"]
    assert increase_ms <= budget["recall_p95_increase_ms"], report
    assert max(query_ms.values()) < budget["query_30d_p95_ms"], report
