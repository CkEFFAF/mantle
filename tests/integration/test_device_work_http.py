"""Invoke operations on a connected device and manage folder grants over HTTP."""

import asyncio
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
import uvicorn
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from mantle_protocol import ErrorCode, ErrorPayload, InvokePayload, ResultPayload
from pydantic import SecretStr
from test_device_links import _loopback_socket, _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_device_store import registry_db as registry_db
from websockets.asyncio.client import connect

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from sim.device import SimulatedPeer

PASSWORD = "synthetic cherry sky and sandy fields"


async def _answer(call: InvokePayload) -> tuple[list[str], ResultPayload]:
    if call.op == "shell.exec":
        return ["collecting", "3 passed"], ResultPayload(
            ok=True, data={"exit_code": 0, "stdout_tail": "3 passed\n"}
        )
    if call.op == "files.read":
        return [], ResultPayload(
            ok=False,
            error=ErrorPayload(code=ErrorCode.FORBIDDEN, message="The path is outside"),
        )
    return [], ResultPayload(ok=True, data={"hostname": "sim", "agents": ["claude"]})


@pytest.mark.integration
async def test_owner_invokes_a_connected_device_and_manages_grants(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets"
    clock = FakeClock(SystemClock().now())
    _, device_key, _ = await _seed(registry_db, secrets, clock)
    with _loopback_socket() as listener:
        port = listener.getsockname()[1]
        origin = "https://mantle.example.test"
        app = create_app(
            Settings(
                database_url=SecretStr(migrated_database.app),
                secrets_dir=secrets,
                features=frozenset({"m1", "m2"}),
                public_url=origin,
                device_endpoint=f"wss://localhost:{port}/device/v4",
                device_auth="challenge",
                password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            )
        )
        app.state.run_bots = False
        server = uvicorn.Server(uvicorn.Config(app, ws="websockets-sansio", log_config=None))
        runner = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(30):
                while not server.started or await app.state.databases.get() is None:
                    if runner.done():
                        await runner
                        pytest.fail("Gateway stopped before startup")
                    await asyncio.sleep(0.01)
                db = await app.state.databases.get()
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
                    assert reply.status_code == 200, reply.text
                    return {CSRF_HEADER: reply.json()["csrf_token"]}

                transport = ASGITransport(app=app, client=("192.0.2.130", 12345))
                async with (
                    AsyncClient(base_url=origin, transport=transport) as owner,
                    AsyncClient(base_url=origin, transport=transport) as other,
                ):
                    headers = await login(owner, OWNER.user_id)
                    other_headers = await login(other, OTHER.user_id)
                    invoke = f"/v1/devices/{DEVICE}/invoke"
                    offline = await owner.post(invoke, json={"op": "system.info"}, headers=headers)
                    assert offline.status_code == 503

                    endpoint = f"ws://127.0.0.1:{port}/device/v4"
                    async with connect(endpoint, proxy=None) as socket:
                        peer = SimulatedPeer(
                            socket, features=("invoke.v1", "call.v1"), on_invoke=_answer
                        )
                        await peer.start(DEVICE, device_key)
                        try:
                            info = await owner.post(
                                invoke, json={"op": "system.info"}, headers=headers
                            )
                            assert info.status_code == 200, info.text
                            assert info.json()["data"] == {"hostname": "sim", "agents": ["claude"]}
                            ran = await owner.post(
                                invoke,
                                json={
                                    "op": "shell.exec",
                                    "args": {"command": "pytest", "cwd": "/w"},
                                },
                                headers=headers,
                            )
                            assert ran.json()["logs"] == ["[info] collecting", "[info] 3 passed"]
                            assert ran.json()["data"]["exit_code"] == 0
                            refused = await owner.post(
                                invoke,
                                json={"op": "files.read", "args": {"path": "/etc/passwd"}},
                                headers=headers,
                            )
                            assert refused.json()["ok"] is False
                            assert refused.json()["error_code"] == "forbidden"
                            assert [call.op for call in peer.invokes] == [
                                "system.info",
                                "shell.exec",
                                "files.read",
                            ]
                            # A tool call needs a running invocation of an agent bot.
                            stray = await peer.call(10_000, "memory.recall", {"query": "x"})
                            assert (stray.ok, stray.error) == (
                                False,
                                "No running operation can take tool calls",
                            )
                            held = asyncio.Event()

                            async def slow(call: InvokePayload) -> tuple[list[str], ResultPayload]:
                                await held.wait()
                                return [], ResultPayload(ok=True, data={})

                            peer._on_invoke = slow  # noqa: SLF001 - swap the answer for one call
                            running = asyncio.create_task(
                                owner.post(invoke, json={"op": "system.info"}, headers=headers)
                            )
                            async with asyncio.timeout(10):
                                while len(peer.invoke_ids) < 4:
                                    await asyncio.sleep(0.01)
                            # Not an agent bot's run: the gateway refuses after looking it up.
                            during = await peer.call(
                                peer.invoke_ids[-1], "memory.recall", {"query": "x"}
                            )
                            assert (during.ok, during.error) == (
                                False,
                                "The operation is no longer running",
                            )
                            held.set()
                            assert (await running).status_code == 200
                            peer._on_invoke = _answer  # noqa: SLF001
                            bad_op = await owner.post(
                                invoke, json={"op": "agent.run"}, headers=headers
                            )
                            assert bad_op.status_code == 422
                            foreign = await other.post(
                                invoke, json={"op": "system.info"}, headers=other_headers
                            )
                            assert foreign.status_code == 404
                            assert (
                                await owner.post(invoke, json={"op": "system.info"})
                            ).status_code == 403
                            copy = {
                                "from_device": str(DEVICE),
                                "from_path": "/etc/passwd",
                                "to_device": str(DEVICE),
                                "to_path": "/w/passwd",
                            }
                            refused_copy = await owner.post(
                                "/v1/device-transfers", json=copy, headers=headers
                            )
                            assert refused_copy.status_code == 409
                            assert refused_copy.json()["error"]["details"] == {
                                "reason": "forbidden"
                            }
                            foreign_copy = await other.post(
                                "/v1/device-transfers", json=copy, headers=other_headers
                            )
                            assert foreign_copy.status_code == 404
                        finally:
                            await peer.close()

                    grants = f"/v1/devices/{DEVICE}/folder-grants"
                    made = await owner.post(
                        grants,
                        json={"root": "/home/me/work/", "op_class": "shell"},
                        headers=headers,
                    )
                    assert made.status_code == 201, made.text
                    assert made.json()["root"] == "/home/me/work"
                    relative = await owner.post(
                        grants, json={"root": "work", "op_class": "shell"}, headers=headers
                    )
                    assert relative.status_code == 422
                    stolen = await other.post(
                        grants, json={"root": "/", "op_class": "shell"}, headers=other_headers
                    )
                    assert stolen.status_code == 404
                    assert [g["root"] for g in (await owner.get(grants)).json()] == [
                        "/home/me/work"
                    ]
                    assert (await other.get(grants)).status_code == 404
                    removed = await owner.delete(f"{grants}/{made.json()['id']}", headers=headers)
                    assert removed.status_code == 204
                    assert (await owner.get(grants)).json() == []

                    offline_copy = await owner.post(
                        "/v1/device-transfers",
                        json={
                            "from_device": str(DEVICE),
                            "from_path": "/a",
                            "to_device": str(DEVICE),
                            "to_path": "/b",
                        },
                        headers=headers,
                    )
                    assert offline_copy.status_code == 503
                    assert (await owner.get("/v1/approvals")).json() == []
                    unknown = await owner.post(
                        f"/v1/approvals/{UUID(int=7)}/decide",
                        json={"decision": "once"},
                        headers=headers,
                    )
                    assert unknown.status_code == 409
        finally:
            server.should_exit = True
            await runner
            with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
                conn.execute(
                    "DELETE FROM public.device_folder_grants WHERE owner_id = ANY(%s::uuid[])",
                    ([OWNER.user_id, OTHER.user_id],),
                )
