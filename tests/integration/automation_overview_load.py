"""Measure authenticated W-03 reads in process, on the disposable PostgreSQL database."""

import asyncio
import json
import os
from pathlib import Path
from time import perf_counter

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER
from test_group_store import group_db as group_db
from test_workspaces_http import PASSWORD

from mantle.auth.sessions import CSRF_HEADER
from mantle.bench.cli import AUTOMATION_OVERVIEW, main
from mantle.bench.http_reads import ENDPOINTS, p95
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database

SAMPLES = 50
BUDGETS = Path(__file__).resolve().parents[2] / "bench/budgets.json"


async def _seed(client: AsyncClient, username: str) -> set[str]:
    login = await client.post("/v1/auth/login", json={"login": username, "password": PASSWORD})
    assert login.status_code == 200
    recent = await client.post(
        "/v1/auth/step-up",
        json={"password": PASSWORD},
        headers={CSRF_HEADER: login.json()["csrf_token"]},
    )
    assert recent.status_code == 204
    headers = {CSRF_HEADER: recent.headers[CSRF_HEADER]}
    assert (await client.get("/v1/workspaces")).status_code == 200
    provision = await client.post("/v1/workspaces/bootstrap", headers=headers)
    assert provision.status_code == 200
    members = {row["key"]: set(row["bot_ids"]) for row in provision.json()}
    research = members["research"]
    outside = members["daily"] - research
    assert research and outside
    for bot_id in research | outside:
        trigger = await client.post(
            "/v1/triggers",
            headers=headers,
            json={
                "bot_id": bot_id,
                "kind": "schedule",
                "name": "Weekly review",
                "spec": {"cron": "30 12 * * 5"},
                "task_template": {"title": "Review results"},
            },
        )
        assert trigger.status_code == 201
    return research


async def _measure(client: AsyncClient, path: str, members: set[str]) -> float:
    timings = []
    for _ in range(1 + SAMPLES):
        start = perf_counter()
        reply = await client.get(path)
        timings.append((perf_counter() - start) * 1000)
        assert reply.status_code == 200
        if path == AUTOMATION_OVERVIEW:
            overview = reply.json()
            assert overview["key"] == "research"
            assert overview["summary"]["schedule"] == len(members)
            assert {b["bot_id"] for b in overview["bots"]} == members
            assert {i["bot_id"] for i in overview["items"]} == members
    return p95(timings[1:])


@pytest.mark.integration
async def test_automation_overview_load(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path
) -> None:
    origin = "https://mantle.example.test"
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, SystemClock())
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m5"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    auth = PostgresAuthStore(group_db)
    user = await auth.user_by_id(OWNER)
    assert user is not None
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(base_url=origin, transport=ASGITransport(app=app)) as client,
            asyncio.timeout(60),
        ):
            while await app.state.databases.get() is None:
                await asyncio.sleep(0.01)
            digest = await app.state.password_hasher.hash_new(
                PASSWORD, username=user.username, email=user.email
            )
            await auth.update_user(OWNER, {"password_hash": digest})
            members = await _seed(client, user.username)
            report = {
                "samples_per_endpoint": SAMPLES,
                "p95_ms": {path: await _measure(client, path, members) for path in ENDPOINTS},
                "automation_p95_ms": {
                    AUTOMATION_OVERVIEW: await _measure(client, AUTOMATION_OVERVIEW, members)
                },
            }
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM public.triggers WHERE owner_id = %s",
                "DELETE FROM public.conversations WHERE owner_id = %s",
                "DELETE FROM public.bots WHERE owner_id = %s",
                "DELETE FROM public.events WHERE owner_id = %s",
                "DELETE FROM public.scopes WHERE owner_id = %s"
                " AND kind IN ('agent','project','domain')",
            ):
                conn.execute(statement, (OWNER,))

    path = Path(os.environ.get("MANTLE_TEST_AUTOMATION_OVERVIEW_REPORT", tmp_path / "report.json"))
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    assert main(["check", "--results", str(path), "--budgets", str(BUDGETS)]) == 0
