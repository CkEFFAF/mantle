import asyncio
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_device_links import _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_device_store import registry_db as registry_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database


@pytest.mark.integration
async def test_network_is_owned_and_uses_recent_login(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> None:
    origin = "https://network.example.test"
    secrets = tmp_path / "keys"
    await _seed(registry_db, secrets, FakeClock(SystemClock().now()))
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
    graph = "/v1/devices/graph"
    root = f"/v1/devices/{DEVICE}/links"
    body = {"alias": "lab"}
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
            assert (await client.post(root, headers=headers, json=body)).status_code == 401
            step = await client.post(
                "/v1/auth/step-up", headers=headers, json={"password": password}
            )
            assert step.status_code == 204
            return {CSRF_HEADER: step.headers[CSRF_HEADER]}

        assert (await owner.get("/v1/transfers")).status_code == 401
        catalog = f"/v1/devices/{DEVICE}/agents"
        assert (await owner.get(catalog)).status_code == 401
        assert (await owner.get(graph)).status_code == 401
        alice = await login(owner, OWNER)
        assert "library_transfers" not in (await owner.get("/v1/features")).json()
        bob = await login(other, OTHER)
        assert (await other.get(catalog)).status_code == 404
        assert (await owner.get(catalog)).json() == {"items": [], "sessions": []}
        from unittest.mock import AsyncMock, Mock

        from mantle_protocol import ResultPayload

        from mantle.gateway.device_work import bridge
        from mantle.gateway.routes.agents import refresh
        from mantle.runtime.protocol import DeviceView, InvokeOutcome

        source = {
            "from_device": str(DEVICE),
            "to_device": str(DEVICE),
            "from_path": "/src",
            "to_path": "/dst",
        }
        assert (await owner.post("/v1/transfers", json=source)).status_code in (401, 403)
        connection = Mock()

        async def views(ctx):
            if ctx != OWNER:
                return []
            return [DeviceView(DEVICE, "laptop", True, frozenset({"files.v2", "transfer.v1"}))]

        async def owned(ctx, key):
            return next((d for d in await views(ctx) if d.id == key), None)

        connection.owned = owned
        started = asyncio.Event()

        probes = []

        async def wait_for_source(ctx, device, op, args, **kwargs):
            if op == "files.stat" and args.get("hash") is False:
                probes.append(args["path"])
                if args["path"] == "/dst":
                    return InvokeOutcome(True, {"kind": "file"})
                return InvokeOutcome(False, None, "not_found", "Absent")
            if op == "files.stat":
                started.set()
                await asyncio.Event().wait()
            return InvokeOutcome(True, {"written": 0})

        connection.invoke = wait_for_source
        app.dependency_overrides[bridge] = lambda: connection
        try:
            denied = await other.post("/v1/transfers", headers=bob, json=source)
            assert denied.status_code == 404
            created = await owner.post("/v1/transfers", headers=alice, json=source)
            assert created.status_code == 202, created.text
            await started.wait()
            url = "/v1/transfers/" + created.json()["id"]
            assert (await other.get(url)).status_code == 404
            assert (await other.get("/v1/transfers")).json() == {"items": []}
            assert (await other.post(url + "/cancel", headers=bob)).status_code == 404
            assert (await owner.post(url + "/pause", headers=alice)).json()["status"] == "paused"
            started.clear()
            assert (await owner.post(url + "/resume", headers=alice)).json()["status"] == "running"
            await started.wait()
            assert (await owner.post(url + "/cancel", headers=alice)).json()[
                "status"
            ] == "cancelled"
            assert (await owner.post(url + "/resume", headers=alice)).status_code == 409
            assert (await owner.get(url)).json()["status"] == "cancelled"
            rename = source | {"on_conflict": "rename"}
            assert (await other.post("/v1/transfers", headers=bob, json=rename)).status_code == 404
            assert probes == []
            started.clear()
            renamed = await owner.post("/v1/transfers", headers=alice, json=rename)
            assert renamed.status_code == 202
            url = "/v1/transfers/" + renamed.json()["id"]
            await asyncio.wait_for(started.wait(), 5)
            chosen = (await owner.get(url)).json()
            assert chosen["dest_path"] == "/dst (1)" and chosen["on_conflict"] == "rename"
            assert (await owner.post(url + "/pause", headers=alice)).status_code == 200
            started.clear()
            resumed = await owner.post(url + "/resume", headers=alice)
            assert resumed.json()["dest_path"] == chosen["dest_path"]
            await started.wait()
            assert probes == ["/dst", "/dst (1)"]
            assert (await owner.post(url + "/cancel", headers=alice)).status_code == 200
            active = []
            for _ in range(3):
                active.append(
                    (await owner.post("/v1/transfers", headers=alice, json=source)).json()["id"]
                )
            busy = await owner.post("/v1/transfers", headers=alice, json=rename)
            assert busy.status_code == 429 and probes == ["/dst", "/dst (1)"]
            for key in active:
                assert (
                    await owner.post("/v1/transfers/" + key + "/cancel", headers=alice)
                ).status_code == 200
        finally:
            app.dependency_overrides.pop(bridge)

        links = Mock()
        links.online.return_value = {"agents.v1"}
        links.invoke = AsyncMock(
            return_value=ResultPayload(
                ok=True, data={"items": [{"adapter": "editor", "tier": "cli", "available": True}]}
            )
        )
        await refresh(
            links, registry_db, OWNER, DEVICE, FakeClock(SystemClock().now()), app.state.work_ids
        )
        view = (await owner.get(catalog)).json()
        assert view["items"][0]["adapter"] == "editor"
        assert (await other.get(catalog)).status_code == 404
        assert (await other.post(root, headers=bob, json=body)).status_code == 404
        for invalid in [
            {"alias": "-oUnsafe"},
            {"alias": "user@host"},
            {"alias": "alias", "secret": "never"},
        ]:
            assert (await owner.post(root, headers=alice, json=invalid)).status_code == 422
        assert (
            await owner.post(root, headers=alice, json={**body, "to_device": str(UUID(int=123))})
        ).status_code == 404
        issued = await owner.post(root, headers=alice, json=body)
        assert issued.status_code == 201, issued.text
        assert (await owner.post(root, headers=alice, json=body)).status_code == 409
        route = root + "/" + issued.json()["id"]
        assert (await other.get(graph)).json() == {"devices": [], "links": []}
        for action in ("probe", "connect"):
            assert (await other.post(route + "/" + action, headers=bob)).status_code == 404
            probe = await owner.post(route + "/" + action, headers=alice)
            assert probe.status_code == 200 and probe.json()["status"] == "unavailable"
        view = (await owner.get(graph)).json()
        assert view["devices"][0]["path"] == [] and view["links"][0]["status"] == "unavailable"
        forbidden = await other.delete(route, headers=bob)
        assert forbidden.status_code == 404
        removed = await owner.delete(route, headers=alice)
        assert removed.status_code == 204
        assert (await owner.get(graph)).json()["links"] == []
