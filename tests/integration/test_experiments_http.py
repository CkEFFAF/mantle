"""Experiments over HTTP: an SDK token writes, the browser session reads."""

import asyncio
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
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
async def test_sdk_tokens_log_experiments_that_the_owner_reads(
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
    transport = ASGITransport(app=app, client=("192.0.2.131", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as stranger,
        AsyncClient(base_url=origin, transport=transport) as script,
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

        async def token(ops: list[str]) -> dict[str, str]:
            grant = await owner.post(
                "/v1/tokens",
                json={
                    "name": "Training script",
                    "expires_at": (SystemClock().now() + timedelta(minutes=10)).isoformat(),
                    "grants": [{"scope_pattern": f"user:{OWNER}", "ops": ops}],
                },
                headers=headers,
            )
            assert grant.status_code == 201, grant.text
            return {"Authorization": "Bearer " + grant.json()["token"]}

        assert (await script.get("/v1/experiments")).status_code == 401
        headers = await login(owner, OWNER)
        stranger_headers = await login(stranger, STRANGER)
        writer = await token(["experiments.write"])
        reader_only = await token(["experiments.read"])

        made = await script.post(
            "/v1/experiments",
            json={"project": "vision", "name": "resnet", "config": {"lr": 0.1}, "host": "gpu1"},
            headers=writer,
        )
        assert made.status_code == 201, made.text
        experiment = made.json()
        path = f"/v1/experiments/{experiment['id']}"
        assert experiment["status"] == "running" and experiment["config"] == {"lr": 0.1}

        refused = await script.post(
            "/v1/experiments", json={"project": "vision", "name": "x"}, headers=reader_only
        )
        assert refused.status_code == 403
        invalid = await script.post(
            "/v1/experiments", json={"project": "bad project", "name": "x"}, headers=writer
        )
        assert invalid.status_code == 422

        points = [{"key": "train/loss", "step": s, "value": 1 / (s + 1)} for s in range(100)]
        logged = await script.post(f"{path}/metrics", json={"points": points}, headers=writer)
        assert logged.status_code == 200 and logged.json() == {"accepted": 100}
        heartbeat = await script.post(f"{path}/metrics", json={"points": []}, headers=writer)
        assert heartbeat.json() == {"accepted": 0}
        nan = await script.post(
            f"{path}/metrics",
            content=b'{"points": [{"key": "x", "step": 0, "value": NaN}]}',
            headers={**writer, "Content-Type": "application/json"},
        )
        assert nan.status_code == 422
        huge = {"data": "x" * 65536}
        too_big = await script.post(
            "/v1/experiments",
            json={"project": "vision", "name": "x", "config": huge},
            headers=writer,
        )
        assert too_big.status_code == 422 and "65536" in too_big.text
        too_big = await script.patch(
            path, json={"summary": huge, "status": "failed"}, headers=writer
        )
        assert too_big.status_code == 422 and "65536" in too_big.text
        assert (await owner.get(path)).json()["status"] == "running"
        finished = await script.patch(
            path, json={"status": "finished", "summary": {"best": 0.99}}, headers=writer
        )
        assert finished.status_code == 200 and finished.json()["finished_at"] is not None

        listed = await owner.get("/v1/experiments?project=vision")
        assert [e["name"] for e in listed.json()["items"]] == ["resnet"]
        assert listed.json()["items"][0]["summary"] == {"train/loss": 0.01, "best": 0.99}
        assert (await owner.get("/v1/experiment-projects")).json()[0]["project"] == "vision"
        keys = await owner.get(f"{path}/metrics")
        assert keys.json() == [
            {"key": "train/loss", "points": 100, "last_step": 99, "last_value": 0.01}
        ]
        series = await owner.get(f"{path}/series", params={"key": "train/loss", "max_points": 10})
        (loss,) = series.json()
        assert loss["steps"][0] == 0 and loss["steps"][-1] == 99 and len(loss["steps"]) <= 11
        assert (await owner.get(f"{path}/series")).status_code == 422

        # Other tenants get 404 everywhere; session writes need the CSRF header.
        assert (await stranger.get(path)).status_code == 404
        assert (await stranger.get(f"{path}/metrics")).status_code == 404
        assert (await stranger.get("/v1/experiments")).json()["items"] == []
        foreign = await stranger.post(
            f"{path}/metrics", json={"points": []}, headers=stranger_headers
        )
        assert foreign.status_code == 404
        foreign_delete = await stranger.delete(path, headers=stranger_headers)
        assert foreign_delete.status_code == 404
        unprotected_delete = await owner.delete(path)
        assert unprotected_delete.status_code == 403
        deleted = await owner.delete(path, headers=headers)
        assert deleted.status_code == 204
        missing = await owner.get(path)
        assert missing.status_code == 404
