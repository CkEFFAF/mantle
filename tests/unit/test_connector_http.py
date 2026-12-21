import asyncio
import logging
import socket
import ssl
from dataclasses import replace
from typing import Any

import httpcore2
import pytest
from pydantic import SecretStr

from mantle.fabric.connector_catalog import MAX_DISCOVERY_BYTES
from mantle.fabric.connector_discovery import (
    ConnectorDiscoveryError,
    DiscoveryRequest,
    _SendAuthorization,
)
from mantle.fabric.connector_http import PublicConnectorHttpTransport

HOST = "catalog.example.org"
PUBLIC_IP = "93.184.216.34"
PUBLIC_IPV6 = "2606:4700:4700::1111"
ENDPOINT = f"https://{HOST}/mcp?key=query-secret"

type AddrInfo = tuple[int, int, int, str, tuple[str, int] | tuple[str, int, int, int]]


def fake_dns(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> list[str]:
    lookups: list[str] = []

    async def resolve(host: str, port: int, **options: int) -> list[AddrInfo]:
        lookups.append(host)
        assert port == 443
        assert options == {"type": socket.SOCK_STREAM, "proto": socket.IPPROTO_TCP}
        return [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                (address, port, 0, 0) if ":" in address else (address, port),
            )
            for address in addresses
        ]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    return lookups


class CaptureStream(httpcore2.AsyncMockStream):
    def __init__(self, parts: list[bytes]) -> None:
        super().__init__(parts)
        self.writes: list[bytes] = []
        self.tls: tuple[bool, ssl.VerifyMode, str | None, float | None] | None = None
        self.closed = False

    async def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        self.tls = (
            ssl_context.check_hostname,
            ssl_context.verify_mode,
            server_hostname,
            timeout,
        )
        return self

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        assert timeout == 5
        self.writes.append(buffer)

    async def aclose(self) -> None:
        self.closed = True
        await super().aclose()


class CaptureBackend(httpcore2.AsyncNetworkBackend):
    def __init__(self, parts: list[bytes]) -> None:
        self.stream = CaptureStream(parts)
        self.connections: list[tuple[str, int, float | None]] = []

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore2.AsyncNetworkStream:
        assert local_address is None and socket_options is None
        self.connections.append((host, port, timeout))
        return self.stream


def fake_socket(monkeypatch: pytest.MonkeyPatch, *parts: bytes) -> CaptureBackend:
    backend = CaptureBackend(list(parts))
    real_pool = httpcore2.AsyncConnectionPool

    def offline_pool(**options: Any) -> httpcore2.AsyncConnectionPool:
        assert options["http1"] and not options["http2"]
        assert options["retries"] == 0
        return real_pool(network_backend=backend, **options)

    monkeypatch.setattr(httpcore2, "AsyncConnectionPool", offline_pool)
    return backend


def request(endpoint: str = ENDPOINT) -> DiscoveryRequest:
    return DiscoveryRequest(
        "POST",
        SecretStr(endpoint),
        {
            "Authorization": "Bearer credential-secret",
            "MCP-Session-Id": "session-secret",
            "MCP-Protocol-Version": "2025-11-25",
            "Cookie": "ignored-cookie",
            "Host": "ignored-host",
        },
        b"{}",
    )


@pytest.mark.parametrize("pinned", (PUBLIC_IP, PUBLIC_IPV6))
async def test_connector_pins_tcp_but_preserves_verified_tls_name_and_host_header(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, pinned: str
) -> None:
    lookups = fake_dns(monkeypatch, pinned)
    backend = fake_socket(
        monkeypatch,
        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Type: application/json\r\n"
        b"MCP-Session-Id: peer-secret\r\nSet-Cookie: private-cookie\r\n\r\n{}",
    )
    monkeypatch.setenv("HTTPS_PROXY", "http://invalid-proxy.example.org:3128")
    caplog.set_level(logging.DEBUG, logger="httpcore2")
    transport = PublicConnectorHttpTransport()
    async with transport.request(request()) as response:
        assert response.status == 200
        assert dict(response.headers) == {
            "Content-Type": "application/json",
            "MCP-Session-Id": "peer-secret",
        }
        assert b"".join([part async for part in response.body]) == b"{}"
        logging.getLogger("httpcore2.http11").debug("unrelated activity")
    assert lookups == [HOST + "."]
    assert backend.connections == [(pinned, 443, 5)]
    assert backend.stream.tls == (True, ssl.CERT_REQUIRED, HOST, 5)
    assert backend.stream.closed
    data = b"".join(backend.stream.writes).lower()
    assert b"post /mcp?key=query-secret http/1.1" in data
    assert b"host: catalog.example.org" in data
    assert b"accept-encoding: identity" in data
    assert b"authorization: bearer credential-secret" in data
    assert b"mcp-session-id: session-secret" in data
    assert b"ignored-cookie" not in data and b"ignored-host" not in data
    assert caplog.messages == ["unrelated activity"]


@pytest.mark.parametrize("allowed", (True, False))
async def test_connector_rechecks_after_tls_and_before_any_http_write(
    monkeypatch: pytest.MonkeyPatch, allowed: bool
) -> None:
    lookups = fake_dns(monkeypatch, PUBLIC_IP)
    backend = fake_socket(monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
    denied = PermissionError("revoked during network setup")
    checks = 0

    async def check() -> None:
        nonlocal checks
        checks += 1
        assert lookups == [HOST + "."]
        assert backend.connections == [(PUBLIC_IP, 443, 5)]
        assert backend.stream.tls == (True, ssl.CERT_REQUIRED, HOST, 5)
        assert not backend.stream.writes
        if not allowed:
            raise denied

    authorization = _SendAuthorization(check)
    guarded = replace(request(), before_send=authorization)
    transport = PublicConnectorHttpTransport()
    if allowed:
        async with transport.request(guarded) as response:
            assert response.status == 200
        data = b"".join(backend.stream.writes)
        assert b"content-length: 2\r\n" in data.lower()
        assert data.endswith(b"\r\n\r\n{}")
    else:
        with pytest.raises(ConnectorDiscoveryError, match="^unreachable$") as error:
            async with transport.request(guarded):
                pytest.fail("Revoked calls must not send request headers or body")
        assert error.value.__context__ is None
        assert authorization.error is denied
        assert not backend.stream.writes
    assert checks == 1
    assert backend.stream.closed


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.8", "169.254.1.2", "::1", "ff02::1"])
async def test_connector_rejects_dns_if_any_address_is_unsafe(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    fake_dns(monkeypatch, PUBLIC_IP, address)
    backend = fake_socket(monkeypatch)
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_endpoint$"):
        async with PublicConnectorHttpTransport().request(request()):
            pytest.fail("An unsafe DNS resolution must never open a connection")
    assert backend.connections == []


async def test_connector_rejects_a_direct_private_literal_before_dns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lookups = fake_dns(monkeypatch, PUBLIC_IP)
    backend = fake_socket(monkeypatch)
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_endpoint$"):
        async with PublicConnectorHttpTransport().request(request("https://127.0.0.1/mcp")):
            pytest.fail("An unsafe IP literal must never open a connection")
    assert not lookups and not backend.connections


async def test_connector_cleans_up_on_redirect_without_opening_location(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lookups = fake_dns(monkeypatch, PUBLIC_IP)
    backend = fake_socket(
        monkeypatch,
        b"HTTP/1.1 302 Found\r\nLocation: https://elsewhere.example.org/\r\nContent-Length: 0\r\n\r\n",
    )
    with pytest.raises(ConnectorDiscoveryError, match="^unreachable$"):
        async with PublicConnectorHttpTransport().request(request()):
            pytest.fail("A redirect must be rejected")
    assert lookups == [HOST + "."]
    assert backend.connections == [(PUBLIC_IP, 443, 5)]
    assert backend.stream.closed


@pytest.mark.parametrize("fields", (b"X-Test: a\r\n" * 65, b"X-Test: " + b"x" * 32768 + b"\r\n"))
async def test_connector_bounds_response_headers(
    monkeypatch: pytest.MonkeyPatch, fields: bytes
) -> None:
    fake_dns(monkeypatch, PUBLIC_IP)
    backend = fake_socket(
        monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n" + fields + b"\r\n"
    )
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        async with PublicConnectorHttpTransport().request(request()):
            pytest.fail("Oversized response heads must be rejected")
    assert backend.stream.closed


async def test_connector_bounds_stream_size_and_closes_early_consumers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_dns(monkeypatch, PUBLIC_IP)
    chunk = b"x" * 65536
    streamed_size = MAX_DISCOVERY_BYTES + len(chunk)
    prefix = f"HTTP/1.1 200 OK\r\nContent-Length: {streamed_size}\r\n\r\n".encode()
    parts = [prefix, *([chunk] * (streamed_size // len(chunk)))]
    transport = PublicConnectorHttpTransport()
    with monkeypatch.context() as patch:
        first_backend = fake_socket(patch, *parts)
        async with transport.request(request()) as response:
            assert await anext(response.body) == chunk
        assert first_backend.stream.closed

    second_backend = fake_socket(monkeypatch, *parts)
    consumed = 0
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        async with transport.request(request()) as response:
            async for part in response.body:
                consumed += len(part)
    assert consumed == MAX_DISCOVERY_BYTES and second_backend.stream.closed


async def test_resolver_failure_has_no_raw_exception_or_request_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail(*args: object, **kwargs: object) -> list[AddrInfo]:
        raise OSError("transport failure for " + ENDPOINT + " credential-secret")

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", fail)
    backend = fake_socket(monkeypatch)
    with pytest.raises(ConnectorDiscoveryError, match="^unreachable$") as caught:
        async with PublicConnectorHttpTransport().request(request()):
            pytest.fail("A DNS error must never open a connection")
    assert caught.value.__context__ is None
    assert not backend.connections
