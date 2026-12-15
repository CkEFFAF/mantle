"""Open a device's local web service through the proxy origin (M6-07)."""

import asyncio
import base64
from pathlib import Path
from urllib.parse import urlsplit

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
from websockets.exceptions import InvalidStatus

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from sim.device import SimulatedPeer

PASSWORD = "synthetic cherry sky and sandy fields"
ORIGIN = "https://mantle.example.test"
PROXY = "https://proxy.mantle.example.test"
PAGE = b"<html>tensorboard</html>"
BIG = bytes(range(256)) * 4096
_CHUNK = 512 * 1024


def _encoded(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


async def _answer(call: InvokePayload) -> tuple[list[str], ResultPayload]:
    args = call.args
    if call.op == "proxy.ws.open":
        return [], ResultPayload(ok=True, data={"handle": "channels", "protocol": args["protocol"]})
    if call.op == "proxy.ws.read":
        await asyncio.sleep(0.05)
        return [], ResultPayload(ok=True, data={"binary": "AAEC"})
    if call.op in {"proxy.ws.write", "proxy.ws.close"}:
        return [], ResultPayload(ok=True, data={})
    if call.op == "proxy.read":
        offset = int(args["offset"])  # type: ignore[arg-type]
        return [], ResultPayload(
            ok=True, data={"offset": offset, "data": _encoded(BIG[offset : offset + _CHUNK])}
        )
    if args.get("port") != 6006:
        return [], ResultPayload(
            ok=False, error=ErrorPayload(code=ErrorCode.FORBIDDEN, message="Port not allowed")
        )
    big = args.get("target") == "/data/big"
    body = BIG if big else PAGE
    return [], ResultPayload(
        ok=True,
        data={
            "status": 200,
            "headers": [
                ["Content-Type", "text/html"],
                ["X-Frame-Options", "DENY"],
                ["Set-Cookie", "_xsrf=1; Domain=evil.example; Path=/"],
            ],
            "size": len(body),
            "data": _encoded(body[:_CHUNK]),
            "handle": "held" if big else None,
        },
    )


@pytest.mark.integration
async def test_the_owner_opens_a_device_service_on_its_own_origin(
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
                proxy_origin=PROXY,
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

            transport = ASGITransport(app=app, client=("192.0.2.131", 12345))
            sessions = f"/v1/devices/{DEVICE}/proxy-sessions"
            async with (
                AsyncClient(base_url=ORIGIN, transport=transport) as owner,
                AsyncClient(base_url=ORIGIN, transport=transport) as other,
                AsyncClient(base_url=ORIGIN, transport=transport) as anonymous,
                AsyncClient(base_url=PROXY, transport=transport) as viewer,
                AsyncClient(base_url=PROXY, transport=transport) as stranger,
            ):
                headers = await login(owner, OWNER.user_id)
                other_headers = await login(other, OTHER.user_id)
                assert (await anonymous.post(sessions, json={"port": 6006})).status_code in (
                    401,
                    403,
                )
                offline = await owner.post(sessions, json={"port": 6006}, headers=headers)
                assert offline.status_code == 503

                async with connect(f"ws://127.0.0.1:{port}/device/v4", proxy=None) as socket:
                    peer = SimulatedPeer(
                        socket, features=("invoke.v1", "proxy.v1", "proxy.ws.v1"), on_invoke=_answer
                    )
                    await peer.start(DEVICE, device_key)
                    assert "proxy.v1" in peer.granted
                    try:
                        mine = await other.post(
                            sessions, json={"port": 6006}, headers=other_headers
                        )
                        assert mine.status_code == 404
                        invalid = await owner.post(sessions, json={"port": 0}, headers=headers)
                        assert invalid.status_code == 422
                        opened = await owner.post(sessions, json={"port": 6006}, headers=headers)
                        assert opened.status_code == 201, opened.text
                        link = urlsplit(opened.json()["url"])
                        assert f"{link.scheme}://{link.netloc}" == PROXY
                        view = link.path

                        # The instance origin never serves the view, even with the link.
                        assert (await owner.get(f"{view}?{link.query}")).status_code == 404
                        assert (await stranger.get(view)).status_code == 401

                        moved = await viewer.get(f"{view}?{link.query}")
                        assert moved.status_code == 303 and moved.headers["location"] == view
                        cookie = moved.headers["set-cookie"]
                        assert f"Path={view}" in cookie and "HttpOnly" in cookie
                        assert (
                            await viewer.get(view + "?" + link.query + "&" + link.query)
                        ).status_code == 400
                        assert (
                            await viewer.post(view, headers={"Origin": "https://other.test"})
                        ).status_code == 403
                        assert (
                            await viewer.get(view, headers={"Service-Worker": "script"})
                        ).status_code == 400
                        page = await viewer.get(view)
                        assert (page.status_code, page.content) == (200, PAGE)
                        assert page.headers["content-security-policy"].startswith("sandbox ")
                        assert "x-frame-options" not in page.headers
                        assert page.headers["set-cookie"].endswith(f"Path={view}")
                        assert "evil.example" not in page.headers["set-cookie"]
                        sent = peer.invokes[-1]
                        assert (sent.op, sent.args["target"]) == ("proxy.http", "/")
                        assert "mantle_proxy" not in str(sent.args["headers"])

                        encoded = "%E4%BD%A0%20file"
                        assert (await viewer.get(view + encoded)).status_code == 200
                        assert peer.invokes[-1].args["target"] == "/" + encoded
                        assert peer.invokes[-1].args["prefix"] == view
                        big = await viewer.get(f"{view}data/big")
                        assert big.content == BIG
                        assert [c.op for c in peer.invokes[-2:]] == ["proxy.http", "proxy.read"]
                        refused = await viewer.get(
                            view.replace("/6006/", "/7777/") + f"?{link.query}"
                        )
                        assert refused.status_code == 401  # Bound to its port.

                        ws_url = f"ws://{link.netloc}{view}api/kernels/channels"
                        auth_cookie = {"Cookie": cookie.split(";", 1)[0]}
                        with pytest.raises(InvalidStatus):
                            async with connect(
                                ws_url,
                                host="127.0.0.1",
                                port=port,
                                origin=ORIGIN,
                                proxy=None,
                                additional_headers=auth_cookie,
                            ):
                                pytest.fail("cross-origin websocket")
                        async with connect(
                            ws_url,
                            host="127.0.0.1",
                            port=port,
                            origin=PROXY,
                            proxy=None,
                            additional_headers=auth_cookie,
                        ) as channels:
                            await channels.send("kernel_info")
                            assert await asyncio.wait_for(channels.recv(), 5) == bytes(range(3))
                            async with asyncio.timeout(5):
                                while not any(
                                    c.op == "proxy.ws.write" and c.args["text"] == "kernel_info"
                                    for c in peer.invokes
                                ):
                                    await asyncio.sleep(0.01)
                        async with asyncio.timeout(5):
                            while not any(c.op == "proxy.ws.close" for c in peer.invokes):
                                await asyncio.sleep(0.01)
                        signed_out = await owner.post("/v1/auth/logout", headers=headers)
                        assert signed_out.status_code == 204
                        assert (await viewer.get(view)).status_code == 401
                    finally:
                        await peer.close()
        finally:
            server.should_exit = True
            await runner
