import asyncio
import base64
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from httpx2 import ASGITransport, AsyncClient
from mantle_protocol import ResultPayload
from pydantic import SecretStr
from test_device_access_store import ALICE, BOB, LAPTOP, NOW, RUN_ID, _running
from test_device_access_store import access_db as access_db
from test_device_store import registry_db as registry_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.agents import PostgresAgentStore
from mantle.substrate.agents_protocol import Adapter, AgentSession
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore


@pytest.mark.integration
async def test_patch_requires_current_owner_and_completed_verified_session(
    migrated_database: DatabaseUrls, access_db: Database, tmp_path: Path
) -> None:
    origin = "https://network.example.test"
    secrets = tmp_path / "keys"
    init_secrets(secrets)
    init_device_ca(secrets, SystemClock())
    await _running(PostgresDeviceAccessStore(access_db))
    agents = PostgresAgentStore(access_db)
    agent = Adapter(UUID(int=817), "editor", "acp", None, "unknown", True, NOW)
    await agents.refresh(ALICE, LAPTOP, [agent], NOW)
    data = b"private patch bytes" * 30000
    digest = sha256(data).hexdigest()
    key = UUID(int=818)
    session = AgentSession(
        key, agent.id, RUN_ID, 0, {"patch": key.hex + ".patch", "patch_sha256": digest}, NOW
    )
    await agents.start(ALICE, session)
    await agents.finish(ALICE, replace(session, status="done", finished_at=NOW))
    pending = UUID(int=820)
    await agents.start(
        ALICE,
        replace(
            session, id=pending, workspace={"patch": pending.hex + ".patch", "patch_sha256": digest}
        ),
    )
    url = f"/v1/devices/{LAPTOP}/agents/sessions/{key}/patch"
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m6"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.207", 12345))
    password = "synthetic fourteen green mountains"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as other,
        asyncio.timeout(30),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)

        async def login(client: AsyncClient, ctx: TenantContext) -> dict[str, str]:
            user = await auth.user_by_id(ctx.user_id)
            assert user
            digest = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.update_user(user.id, {"password_hash": digest})
            logged = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": password}
            )
            headers = {CSRF_HEADER: logged.json()["csrf_token"]}

            assert (await client.post(url, headers=headers)).status_code == 401
            renewed = await client.post(
                "/v1/auth/step-up", headers=headers, json={"password": password}
            )
            assert renewed.status_code == 204
            return {CSRF_HEADER: renewed.headers[CSRF_HEADER]}

        class Links:
            offsets: list[int] = []

            def online(self, owner, device):
                return frozenset({"invoke.v1", "agents.v1", "agent.patch.v1"})

            def connection(self, owner, device):
                return UUID(int=819)

            async def invoke(self, owner, device, op, args, *, run_id, timeout_s):
                assert (owner, device, op, run_id) == (ALICE.user_id, LAPTOP, "agent.patch", key)
                offset = args["offset"]
                assert args == {"session_key": key.hex, "sha256": digest, "offset": offset}
                self.offsets.append(offset)
                return ResultPayload(
                    ok=True,
                    data={
                        "data": base64.b64encode(data[offset : offset + 524288]).decode(),
                        "offset": offset,
                        "size": len(data),
                    },
                )

        assert (await owner.post(url)).status_code == 401
        alice = await login(owner, ALICE)
        bob = await login(other, BOB)
        links = Links()
        app.state.device_links = links
        try:
            assert (await owner.post(url)).status_code == 403
            assert (
                await owner.post(url.replace(str(key), str(pending)), headers=alice)
            ).status_code == 404
            assert (await other.post(url, headers=bob)).status_code == 404
            assert links.offsets == []
            response = await owner.post(url, headers=alice)
            assert response.status_code == 200 and response.content == data
            assert "no-store" in response.headers["cache-control"]
            assert links.offsets == [0, 524288]
        finally:
            app.state.device_links = None
