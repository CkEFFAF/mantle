"""Measure tenant scoped text recall with 100,000 stored memories per owner."""

import json
import os
from pathlib import Path
from time import perf_counter
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.bench.http_reads import p95
from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import RecallQuery

ROOT = Path(__file__).resolve().parents[2]
ROWS = 100_000
SAMPLES = 40
_DATA = {"source": "m2_recall_benchmark"}
_SEED = """
    INSERT INTO public.memory_items (
        id, owner_kind, owner_id, scope_id, kind, content, provenance, created_at, updated_at
    )
    SELECT (cast(%s AS text) || lpad(n::text, 12, '0'))::uuid,
        'user', %s, %s, 'fact',
        (CASE WHEN n %% 64 = 0 THEN '光谱校准' ELSE '库存跟踪' END)
            || ' 标签' || (n %% 1000)::text || ' 对照实验归档序号 ' || n::text,
        %s::jsonb, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
    FROM generate_series(1, %s) AS n
"""


@pytest.mark.integration
async def test_reference_memory_recall(migrated_database: DatabaseUrls) -> None:
    tenants = (
        (UUID(int=7100), "01937fc9-2900-7000-8100-"),
        (UUID(int=7200), "01937fc9-2900-7000-8200-"),
    )
    mark = json.dumps(_DATA)
    # Isolated scopes keep the fixture separate from other tests. The disposable
    # schema is dropped by migrated_database after the suite.
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        for owner, prefix in tenants:
            root = f"user:{owner}"
            connection.execute(
                "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                "VALUES (%s, 'user', %s, 'project')",
                (root, owner),
            )
            cursor = connection.execute(_SEED, (prefix, owner, root, mark, ROWS))
            assert cursor.rowcount == ROWS
    with psycopg.connect(psycopg_url(migrated_database.admin), autocommit=True) as connection:
        # Bring the GIN index up to its normal post-autovacuum state after the bulk seed.
        connection.execute("VACUUM (ANALYZE) public.memory_items")

    database = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        clock = SystemClock()
        memories = PostgresMemoryStore(database, PostgresEventLog(database, clock))
        results = []
        for index in range(SAMPLES + 4):
            owner, _ = tenants[index % len(tenants)]
            query = "光谱校准" if index % 4 < 2 else f"库存跟踪 标签{index}"
            start = perf_counter()
            found = await memories.recall(
                TenantContext(owner), RecallQuery((f"user:{owner}",), query), clock.now()
            )
            latency = (perf_counter() - start) * 1000
            assert len(found) == 10
            assert all(result.item.owner.id == owner for result in found)
            if index >= 4:
                results.append(latency)
    finally:
        await database.close()

    report = {
        "rows_per_tenant": ROWS,
        "tenants": len(tenants),
        "samples": SAMPLES,
        "recall_p95_ms": round(p95(results), 2),
    }
    evidence = json.dumps(report, indent=2) + "\n"
    print(evidence, end="")
    report_path = os.environ.get("MANTLE_TEST_MEMORY_RECALL_REPORT")
    if report_path:
        Path(report_path).write_text(evidence, encoding="utf-8")
    budgets = json.loads((ROOT / "bench/budgets.json").read_text("utf-8"))
    assert report["recall_p95_ms"] < budgets["memory_recall_p95_ms"]
