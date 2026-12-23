"""Usage totals, quota window refresh and usage limits over HTTP."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.usage_protocol import UsageEntry
from sim.provider import app as provider_app

PASSWORD = "synthetic cherry sky and sandy fields"
KEY = "synthetic-test-credential"


@pytest.mark.integration
async def test_usage_http_journey(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path
) -> None:
    origin = "https://mantle.example.test"
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, FakeClock(SystemClock().now()))
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.120", 12345))
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=provider_app)) as simulator,
            AsyncClient(base_url=origin, transport=transport) as owner,
            AsyncClient(base_url=origin, transport=transport) as stranger,
            asyncio.timeout(30),
        ):
            app.state.provider_http = simulator
            while (db := await app.state.databases.get()) is None:
                await asyncio.sleep(0.01)
            auth = PostgresAuthStore(db)

            async def login(client: AsyncClient, user_id: UUID) -> dict[str, str]:
                user = await auth.user_by_id(user_id)
                assert user is not None
                digest = await app.state.password_hasher.hash_new(
                    PASSWORD, username=user.username, email=user.email
                )
                await auth.update_user(user.id, {"password_hash": digest})
                reply = await client.post(
                    "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
                )
                assert reply.status_code == 200
                stepped = await client.post(
                    "/v1/auth/step-up",
                    json={"password": PASSWORD},
                    headers={CSRF_HEADER: reply.json()["csrf_token"]},
                )
                assert stepped.status_code == 204
                return {CSRF_HEADER: stepped.headers[CSRF_HEADER]}

            assert (await owner.get("/v1/usage")).status_code == 401
            assert (await owner.get("/v1/usage/overview")).status_code == 401
            headers = await login(owner, OWNER)
            stranger_headers = await login(stranger, STRANGER)

            now = SystemClock().now()
            calls = PostgresUsageStore(db, PostgresEventLog(db, SystemClock()))
            entry = UsageEntry(
                ts=now,
                account_id=UUID(int=2710),
                account_kind="user",
                model="sim-chat",
                outcome="ok",
                input_tokens=10,
                output_tokens=5,
                cost=Decimal("0.5"),
                currency="usd",
            )
            await calls.record(TenantContext(OWNER), entry)
            totals = await owner.get("/v1/usage", params={"group_by": "model"})
            assert totals.status_code == 200
            assert totals.json()["items"] == [
                {
                    "key": "sim-chat",
                    "input_tokens": 10,
                    "cached_tokens": 0,
                    "output_tokens": 5,
                    "reasoning_tokens": 0,
                    "requests": 1,
                    "errors": 0,
                    "cost": {"usd": "0.500000"},
                }
            ]
            assert (await stranger.get("/v1/usage")).json()["items"] == []
            overview = "/v1/usage/overview"
            summary = await owner.get(overview)
            assert summary.status_code == 200
            assert "no-store" in summary.headers["cache-control"]
            assert len(summary.json()["days"]) == 14
            assert summary.json()["days"][-1]["cost"] == {"usd": "0.500000"}
            assert summary.json()["total"]["tokens"] == 15
            assert summary.json()["models"][0]["key"] == "sim-chat"
            assert (await stranger.get(overview)).json()["total"]["requests"] == 0
            assert (await owner.get(overview, params={"period": "year"})).status_code == 422
            spaces = (await owner.get("/v1/workspaces")).json()
            filters = {"period": "month", "workspace_id": spaces[0]["id"]}
            scoped = await owner.get(overview, params=filters)
            assert scoped.status_code == 200
            assert scoped.json()["total"]["requests"] == 0
            assert scoped.json()["month"]["requests"] == 0
            assert scoped.json()["models"] == []
            assert (await stranger.get(overview, params=filters)).status_code == 404
            naive = await owner.get("/v1/usage", params={"from": "2026-01-01T00:00:00"})
            assert naive.status_code == 422
            assert (await owner.get("/v1/usage", params={"group_by": "user"})).status_code == 422

            created = await owner.post(
                "/v1/providers",
                json={
                    "adapter": "deepseek",
                    "label": "DeepSeek",
                    "base_url": "http://sim",
                    "credential": KEY,
                },
                headers={**headers, "Idempotency-Key": str(UUID(int=2790))},
            )
            assert created.status_code == 201, created.text
            account_id = created.json()["id"]
            assert (await owner.post("/v1/usage/windows/refresh")).status_code == 403
            refreshed = await owner.post("/v1/usage/windows/refresh", headers=headers)
            assert refreshed.status_code == 200
            (balance,) = refreshed.json()
            assert (balance["account_id"], balance["kind"], balance["unit"]) == (
                account_id,
                "balance",
                "cny",
            )
            assert balance["source"] == "provider" and balance["limit_value"] == "24.000000"
            assert (await owner.get("/v1/usage/windows")).json() == [balance]
            assert (await stranger.get("/v1/usage/windows")).json() == []

            opencode = await owner.post(
                "/v1/providers",
                json={
                    "adapter": "opencode_go",
                    "label": "Go",
                    "base_url": "http://sim/inference/go/v1",
                    "credential": KEY,
                },
                headers={**headers, "Idempotency-Key": str(UUID(int=2791))},
            )
            assert opencode.status_code == 201, opencode.text
            # Nothing is known about this account yet, so the cards ask its provider first.
            first = {c["kind"]: c for c in (await owner.get("/v1/usage/cards")).json()}
            assert {w["kind"] for w in first["opencode_go"]["windows"]} == {
                "rolling_5h",
                "weekly",
                "monthly",
            }
            assert (await owner.post("/v1/usage/windows/refresh", headers=headers)).is_success
            cards = await owner.get("/v1/usage/cards", params={"tz": "Asia/Shanghai"})
            assert cards.status_code == 200
            by_kind = {card["kind"]: card for card in cards.json()}
            deepseek = by_kind["deepseek"]
            assert deepseek["account_id"] == account_id
            assert deepseek["period"] in ("peak", "off_peak") and len(deepseek["hours"]) == 24
            assert deepseek["next_switch_in_s"] > 0
            assert [b["currency"] for b in deepseek["balances"]] == ["cny"]
            assert deepseek["balances"][0]["granted"] == 4.0
            assert set(deepseek["spend"]) == {"day", "week", "month"}
            assert deepseek["days_left"] is None  # No DeepSeek spending yet.
            go = by_kind["opencode_go"]
            assert {w["kind"]: w["status"] for w in go["windows"]} == {
                "rolling_5h": "ok",
                "weekly": "limited",
                "monthly": "ok",
            }
            assert go["extra_usage"] is None and go["time_of_day_pricing"] == "none"
            assert go["daily"] == {
                "spent": "0",
                "budget": None,
                "percent": None,
                "source": "mantle",
            }
            assert (await stranger.get("/v1/usage/cards")).json() == []

            limit = {
                "label": "Daily spend",
                "period": "day",
                "amount": "2",
                "unit": "usd",
                "action": "pause",
            }
            assert (await owner.post("/v1/usage/limits", json=limit)).status_code == 403
            bad = await owner.post(
                "/v1/usage/limits", json={**limit, "action": "switch"}, headers=headers
            )
            assert bad.status_code == 422
            made = await owner.post("/v1/usage/limits", json=limit, headers=headers)
            assert made.status_code == 201, made.text
            reply = made.json()
            assert (reply["spent"], reply["state"], reply["version"]) == ("0.500000", "ok", 1)
            path = f"/v1/usage/limits/{reply['id']}"
            listed = await owner.get("/v1/usage/limits", params={"tz": "Asia/Shanghai"})
            assert [item["id"] for item in listed.json()] == [reply["id"]]
            assert listed.json()[0]["period_start"].endswith("+08:00")
            unknown = await owner.get("/v1/usage/limits", params={"tz": "Mars/Base"})
            assert unknown.status_code == 422
            assert (await stranger.get("/v1/usage/limits")).json() == []

            changed = await owner.put(
                path, json={**limit, "amount": "0.5", "version": 1}, headers=headers
            )
            assert changed.status_code == 200 and changed.json()["state"] == "reached"
            stale = await owner.put(path, json={**limit, "version": 1}, headers=headers)
            assert stale.status_code == 409
            foreign = await stranger.put(
                path, json={**limit, "version": 2}, headers=stranger_headers
            )
            assert foreign.status_code == 404
            foreign_delete = await stranger.delete(path, headers=stranger_headers)
            assert foreign_delete.status_code == 404
            deleted = await owner.delete(path, headers=headers)
            assert deleted.status_code == 204
            deleted_again = await owner.delete(path, headers=headers)
            assert deleted_again.status_code == 404

            await calls.record(TenantContext(OWNER), replace(entry, scope_id=spaces[0]["scope_id"]))
            workspace = (await owner.get(overview, params=filters)).json()
            assert workspace["total"]["requests"] == 1
            assert workspace["workspaces"][0]["key"] == spaces[0]["id"]
            assert (await owner.get(overview)).json()["total"]["requests"] == 2

            issued = await owner.post(
                "/v1/tokens",
                headers=headers,
                json={
                    "name": "Usage overview fixture",
                    "expires_at": (now + timedelta(minutes=10)).isoformat(),
                    "grants": [{"scope_pattern": f"user:{OWNER}", "ops": ["usage.read"]}],
                },
            )
            assert issued.status_code == 201
            bearer = {"Authorization": "Bearer " + issued.json()["token"]}
            assert (await owner.get("/v1/usage", headers=bearer)).status_code == 200
            assert (await owner.get(overview, headers=bearer)).status_code == 401
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for table in (
                "usage_records",
                "usage_hourly",
                "quota_windows",
                "usage_limits",
                "provider_accounts",
                "events",
            ):
                conn.execute(
                    f"DELETE FROM public.{table} WHERE owner_id = ANY(%s::uuid[])",  # noqa: S608
                    ([OWNER, STRANGER],),
                )
