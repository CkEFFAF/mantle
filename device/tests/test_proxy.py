"""Local web services open through allowed loopback ports only (M6-07)."""

import base64
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from mantle_device import proxy
from mantle_device.files import OperationError

BIG = bytes(range(256)) * (proxy.CHUNK // 256 * 2 + 3)
seen: list[dict[str, str]] = []


class Service(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def _answer(self, body: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Set-Cookie", "_xsrf=abc; Path=/")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        seen.append({k.lower(): v for k, v in self.headers.items()} | {"path": self.path})
        self._answer(BIG if self.path == "/big" else b"tensorboard", 200)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        self._answer(self.rfile.read(length)[::-1], 201)


@pytest.fixture
def service() -> Iterator[int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def test_only_allowed_ports_answer_and_large_replies_come_in_chunks(
    tmp_path: Path, service: int
) -> None:
    local = proxy.LocalProxy(tmp_path)
    request = {"port": service, "method": "GET", "target": "/data/runs?x=1", "headers": []}
    with pytest.raises(OperationError) as refused:
        local.run("proxy.http", request)
    assert refused.value.code == "forbidden"
    proxy.set_ports(tmp_path, [service, 70000, service])
    assert proxy.allowed_ports(tmp_path) == [service]
    headers = [["Accept", "text/html"], ["Connection", "close"], ["Host", "evil"]]
    small = local.run("proxy.http", request | {"headers": headers})
    assert (small["status"], small["handle"], small["size"]) == (200, None, 11)
    assert base64.b64decode(small["data"]) == b"tensorboard"
    assert ["Set-Cookie", "_xsrf=abc; Path=/"] in small["headers"]
    assert not any(name.lower() == "content-length" for name, _ in small["headers"])
    last = seen[-1]
    assert (last["path"], last["host"], last["accept"]) == (
        "/data/runs?x=1",
        f"127.0.0.1:{service}",
        "text/html",
    )

    big = local.run("proxy.http", request | {"target": "/big"})
    assert big["size"] == len(BIG) and big["handle"]
    body = base64.b64decode(big["data"])
    while len(body) < big["size"]:
        part = local.run("proxy.read", {"handle": big["handle"], "offset": len(body)})
        body += base64.b64decode(part["data"])
    assert body == BIG
    with pytest.raises(OperationError) as gone:
        local.run("proxy.read", {"handle": big["handle"], "offset": 0})
    assert gone.value.code == "not_found"

    posted = local.run(
        "proxy.http",
        request | {"method": "POST", "target": "/api", "body": base64.b64encode(b"abc").decode()},
    )
    assert (posted["status"], base64.b64decode(posted["data"])) == (201, b"cba")


@pytest.mark.parametrize(
    "change",
    [
        {"method": "CONNECT"},
        {"target": "http://other/"},
        {"target": "//other/x"},
        {"target": "/a b"},
        {"headers": [["X-Evil", "a\r\nInjected: 1"]]},
        {"headers": "nope"},
        {"body": "!!"},
        {"body": base64.b64encode(b"x" * (proxy.MAX_BODY + 1)).decode()},
    ],
)
def test_malformed_requests_are_refused(
    tmp_path: Path, service: int, change: dict[str, object]
) -> None:
    proxy.set_ports(tmp_path, [service])
    request = {"port": service, "method": "GET", "target": "/", "headers": []} | change
    with pytest.raises(OperationError) as refused:
        proxy.LocalProxy(tmp_path).run("proxy.http", request)
    assert refused.value.code == "validation_failed"


def test_a_closed_port_reports_that_nothing_answered(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
    port = server.server_address[1]
    server.server_close()
    proxy.set_ports(tmp_path, [port])
    with pytest.raises(OperationError) as failed:
        proxy.LocalProxy(tmp_path).run(
            "proxy.http", {"port": port, "method": "GET", "target": "/", "headers": []}
        )
    assert failed.value.code == "service_unavailable"


async def test_websocket_stays_on_an_allowed_loopback_port(tmp_path: Path) -> None:
    from mantle_device.proxy_socket import Sockets
    from websockets.asyncio.server import ServerConnection, serve

    async def echo(ws: ServerConnection) -> None:
        assert ws.request is not None and ws.request.path == prefix + "channels"
        async for msg in ws:
            await ws.send(msg)

    sockets = Sockets(tmp_path)
    async with serve(echo, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        args = {"port": port, "target": "/channels"}
        with pytest.raises(OperationError):
            await sockets.run("proxy.ws.open", args)
        prefix = f"/v1/devices/{'a' * 36}/proxy/{port}/"
        args["prefix"] = prefix
        proxy.set_ports(tmp_path, [port], configure=(port, True))
        for bad in ["//other", "/abc#url", "/\r\nrequest"]:
            with pytest.raises(OperationError):
                await sockets.run("proxy.ws.open", {**args, "target": bad})
        opened = await sockets.run("proxy.ws.open", args)
        key = {"port": port, "handle": opened["handle"]}
        for field in [{"text": "你好"}, {"binary": "AAEC"}]:
            await sockets.run("proxy.ws.write", {**key, **field})
            assert await sockets.run("proxy.ws.read", key) == field
        proxy.set_ports(tmp_path, [])
        with pytest.raises(OperationError):
            await sockets.run("proxy.ws.write", {**key, "text": "denied"})
        await sockets.run("proxy.ws.close", key)
        assert not sockets._live
        await sockets.close()


def test_mounted_paths_and_active_replies(
    tmp_path: Path, service: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy.set_ports(tmp_path, [service], configure=(service, True))
    local = proxy.LocalProxy(tmp_path)
    prefix = f"/v1/devices/{'b' * 36}/proxy/{service}/"
    request = {"port": service, "prefix": prefix, "method": "GET", "target": "/notebook%20file"}
    local.run("proxy.http", request)
    assert seen[-1]["path"] == prefix + "notebook%20file"
    proxy.set_ports(tmp_path, [service], configure=(service, False))
    monkeypatch.setattr(proxy, "MAX_HELD", 1)
    big = local.run("proxy.http", request | {"target": "/big"})
    with pytest.raises(OperationError):
        local.run("proxy.http", request | {"target": "/big"})
    assert local.run("proxy.read", {"handle": big["handle"], "offset": proxy.CHUNK})["data"]
