"""Open a terminal on your own device over the real gateway (0014 §3.5)."""

import asyncio
import base64
import json
from pathlib import Path

import pytest
import uvicorn
from conftest import DatabaseUrls
from httpx2 import ASGITransport, AsyncClient
from mantle_protocol import ErrorCode, ErrorPayload, InvokePayload, ResultPayload
from pydantic import SecretStr
from test_device_links import _loopback_socket, _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_device_store import registry_db as registry_db
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from sim.device import SimulatedPeer

PASSWORD = "synthetic river lamps and quiet stones"
ORIGIN = "https://mantle.example.test"
PATH = f"/v1/devices/{DEVICE}"


class Shell:
    """Echo what is typed."""

    def __init__(self) -> None:
        self.typed = asyncio.Event()
        self.seen: list[object] = []
        self.sent = 0

    async def answer(self, call: InvokePayload) -> tuple[list[str], ResultPayload]:
        if call.op == "remote.status":
            data = {"kinds": {"terminal": "ready", "browser": "missing", "desktop": "ask"}}
            return [], ResultPayload(ok=True, data=data)  # type: ignore[arg-type]
        if call.op == "remote.ask":
            return [], ResultPayload(ok=True, data={"allowed": True})
        if call.op == "remote.open" and call.args["kind"] == "desktop":
            return [], ResultPayload(
                ok=False, error=ErrorPayload(code=ErrorCode.FORBIDDEN, message="ask")
            )
        if call.op == "remote.open":
            return [], ResultPayload(ok=True, data={"handle": "one"})
        if call.op == "remote.write":
            self.seen += call.args["items"]  # type: ignore[arg-type]
            self.typed.set()
        if call.op == "remote.read":
            try:
                await asyncio.wait_for(self.typed.wait(), 0.2)
            except TimeoutError:
                return [], ResultPayload(ok=True, data={"idle": True})
            self.typed.clear()
            self.sent += 1
            event = {"t": "data", "d": base64.b64encode(b"hello").decode()}
            return [], ResultPayload(ok=True, data={"seq": self.sent, "events": [event]})
        return [], ResultPayload(ok=True, data={})


@pytest.mark.integration
async def test_only_a_freshly_confirmed_owner_opens_a_terminal(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets"
    clock = FakeClock(SystemClock().now())
    _, device_key, _ = await _seed(registry_db, secrets, clock)
    with _loopback_socket() as listener:
        port = listener.getsockname()[1]
        app = create_app(
            Settings(
                database_url=SecretStr(migrated_database.app),
                secrets_dir=secrets,
                features=frozenset({"m1", "m2"}),
                public_url=ORIGIN,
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

            async def login(client: AsyncClient, user_id: object) -> dict[str, str]:
                user = await auth.user_by_id(user_id)  # type: ignore[arg-type]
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

            def page(session: str, client: AsyncClient, origin: str = ORIGIN) -> connect:
                return connect(
                    f"ws://127.0.0.1:{port}/v1/remote-sessions/{session}",
                    origin=origin,  # type: ignore[arg-type]
                    proxy=None,
                    additional_headers={
                        "Cookie": f"{SESSION_COOKIE}={client.cookies.get(SESSION_COOKIE)}"
                    },
                )

            async def refused(socket: connect) -> int:
                async with socket as held:
                    with pytest.raises(ConnectionClosed) as closed:
                        await asyncio.wait_for(held.recv(), 5)
                assert closed.value.rcvd is not None
                return closed.value.rcvd.code

            shell = Shell()
            transport = ASGITransport(app=app, client=("192.0.2.131", 12345))
            start = {"kind": "terminal", "cols": 100, "rows": 30}
            async with (
                AsyncClient(base_url=ORIGIN, transport=transport) as owner,
                AsyncClient(base_url=ORIGIN, transport=transport) as other,
                AsyncClient(base_url=ORIGIN, transport=transport) as anonymous,
            ):
                mine, theirs = await login(owner, OWNER.user_id), await login(other, OTHER.user_id)
                for path in ("/remote-sessions", "/remote/consent"):
                    nobody = await anonymous.post(PATH + path, json=start)
                    assert nobody.status_code in (401, 403)
                assert (await anonymous.get(PATH + "/remote")).status_code == 401
                away = await owner.post(PATH + "/remote-sessions", json=start, headers=mine)
                assert away.status_code == 503

                async with connect(f"ws://127.0.0.1:{port}/device/v4", proxy=None) as socket:
                    old = SimulatedPeer(socket, features=("invoke.v1",), on_invoke=shell.answer)
                    await old.start(DEVICE, device_key)
                    outdated = await owner.get(PATH + "/remote")
                    assert outdated.status_code == 409
                    assert outdated.json()["error"]["details"] == {"reason": "old_client"}
                    await old.close()
                async with connect(f"ws://127.0.0.1:{port}/device/v4", proxy=None) as socket:
                    peer = SimulatedPeer(
                        socket, features=("invoke.v1", "remote.v1"), on_invoke=shell.answer
                    )
                    await peer.start(DEVICE, device_key)
                    try:
                        state = await owner.get(PATH + "/remote")
                        assert state.json() == {
                            "terminal": "ready",
                            "browser": "missing",
                            "desktop": "ask",
                        }
                        assert (await other.get(PATH + "/remote")).status_code == 404
                        # Signing in is not enough: the password has to be confirmed again.
                        for path in ("/remote-sessions", "/remote/consent"):
                            early = await owner.post(PATH + path, json=start, headers=mine)
                            assert early.status_code == 401
                            assert early.json()["error"]["code"] == "step_up_required"
                            foreign = await other.post(PATH + path, json=start, headers=theirs)
                            assert foreign.status_code == 404
                        assert not any(c.op == "remote.open" for c in peer.invokes)
                        for client, headers in ((owner, mine), (other, theirs)):
                            stepped = await client.post(
                                "/v1/auth/step-up", json={"password": PASSWORD}, headers=headers
                            )
                            assert stepped.status_code == 204, stepped.text
                            headers[CSRF_HEADER] = stepped.headers[CSRF_HEADER]
                        foreign = await other.post(
                            PATH + "/remote-sessions", json=start, headers=theirs
                        )
                        assert foreign.status_code == 404
                        wrong = await owner.post(
                            PATH + "/remote-sessions", json={"kind": "phone"}, headers=mine
                        )
                        assert wrong.status_code == 422
                        ask = await owner.post(
                            PATH + "/remote-sessions", json={"kind": "desktop"}, headers=mine
                        )
                        assert ask.status_code == 409
                        assert ask.json()["error"]["details"] == {"reason": "ask"}
                        yes = await owner.post(PATH + "/remote/consent", headers=mine)
                        assert yes.json() == {"allowed": True}

                        opened = await owner.post(
                            PATH + "/remote-sessions", json=start, headers=mine
                        )
                        assert opened.status_code == 201, opened.text
                        session = opened.json()["id"]
                        sent = next(c for c in peer.invokes[::-1] if c.op == "remote.open")
                        assert sent.args == {"kind": "terminal", "cols": 100, "rows": 30}
                        assert await refused(page(session, other)) == 4404
                        assert await refused(page(session, owner, "https://evil.test")) == 4401
                        assert await refused(page(session, anonymous)) == 4401
                        async with page(session, owner) as live:
                            await live.send(
                                json.dumps({"items": [{"t": "data", "d": "secret-cmd"}]})
                            )
                            got = json.loads(await asyncio.wait_for(live.recv(), 5))
                            assert got["events"][0]["d"] == base64.b64encode(b"hello").decode()
                            await live.send('{"close":true}')
                            assert json.loads(await asyncio.wait_for(live.recv(), 5)) == {
                                "t": "end",
                                "reason": "closed",
                            }
                        assert shell.seen == [{"t": "data", "d": "secret-cmd"}]
                        assert await refused(page(session, owner)) == 4404
                    finally:
                        await peer.close()
                async with registry_db.unit_of_work(OWNER) as unit:
                    rows = await unit.connection_for(registry_db, OWNER).fetch(
                        "SELECT type, payload::text AS p FROM events"
                        " WHERE type LIKE 'device.remote%' ORDER BY id"
                    )
                assert [row["type"] for row in rows] == [
                    "device.remote_started",
                    "device.remote_ended",
                ]
                assert json.loads(rows[1]["p"])["reason"] == "closed"
                assert "secret-cmd" not in rows[0]["p"] + rows[1]["p"]
        finally:
            server.should_exit = True
            await runner
