"""Personal routing profiles over HTTP."""

import asyncio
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
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_routing_http_journey(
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
    transport = ASGITransport(app=app, client=("192.0.2.121", 12345))
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(base_url=origin, transport=transport) as owner,
            AsyncClient(base_url=origin, transport=transport) as stranger,
            asyncio.timeout(30),
        ):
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

            assert (await owner.get("/v1/routing")).status_code == 401
            headers = await login(owner, OWNER)
            stranger_headers = await login(stranger, STRANGER)
            binding = {
                "account_id": str(UUID(int=2950)),
                "model": "sim-chat",
                "conditions": {"avoid_peak": True, "min_quota_headroom": "10"},
            }
            body = {"bindings": [binding]}
            assert (await owner.put("/v1/routing/chat", json=body)).status_code == 403
            created = await owner.put("/v1/routing/chat", json=body, headers=headers)
            assert created.status_code == 200, created.text
            assert created.json()["version"] == 1
            assert created.json()["bindings"][0]["conditions"]["avoid_peak"] is True
            again = await owner.put("/v1/routing/chat", json=body, headers=headers)
            assert again.status_code == 409
            assert again.json()["error"]["details"]["current_version"] == 1
            replaced = await owner.put(
                "/v1/routing/chat", json={**body, "version": 1}, headers=headers
            )
            assert replaced.json()["version"] == 2
            for bad_body in (
                {"bindings": []},
                {"bindings": [{**binding, "extra": 1}]},
                {"bindings": [{**binding, "conditions": {"capabilities": ["magic"]}}]},
                {"bindings": [{**binding, "model": "bad model"}]},
            ):
                bad = await owner.put("/v1/routing/chat", json=bad_body, headers=headers)
                assert bad.status_code == 422, bad_body
            assert (
                await owner.put("/v1/routing/Not-OK", json=body, headers=headers)
            ).status_code == 422
            assert [p["profile"] for p in (await owner.get("/v1/routing")).json()] == ["chat"]
            assert (await stranger.get("/v1/routing")).json() == []
            foreign = await stranger.delete("/v1/routing/chat", headers=stranger_headers)
            assert foreign.status_code == 404
            deleted = await owner.delete("/v1/routing/chat", headers=headers)
            assert deleted.status_code == 204
            assert (await owner.get("/v1/routing")).json() == []
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.routing_profiles WHERE owner_id = ANY(%s::uuid[])",
                ([OWNER, STRANGER],),
            )
