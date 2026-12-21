"""Direct public HTTPS transport for MCP connector discovery."""

import asyncio
import logging
import socket
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable
from contextlib import aclosing, asynccontextmanager
from contextvars import ContextVar
from ipaddress import ip_address

import httpx2

from .connector_catalog import MAX_DISCOVERY_BYTES
from .connector_discovery import (
    ConnectorDiscoveryError,
    DiscoveryRequest,
    DiscoveryResponse,
    _valid_endpoint,
)

_DNS_TIMEOUT = 3
_MAX_DNS_RESULTS = 32
_MAX_HEADERS = 64
_MAX_HEADER_BYTES = 32 * 1024
_MAX_REQUEST_BYTES = 64 * 1024
_TIMEOUTS = {"connect": 5.0, "read": 5.0, "write": 5.0, "pool": 1.0}
_REQUEST_HEADERS = {"authorization", "mcp-protocol-version", "mcp-session-id"}
_RESPONSE_HEADERS = {b"content-type", b"content-encoding", b"mcp-session-id"}
_CONNECTOR_HTTP = ContextVar("connector_http", default=False)


class _ConnectorLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _CONNECTOR_HTTP.get()


_LOG_FILTER = _ConnectorLogFilter()
_HTTP_LOGGERS = ("httpx2", "httpcore2.connection", "httpcore2.http11")


async def _quiet_http[T](operation: Awaitable[T]) -> T:
    token = _CONNECTOR_HTTP.set(True)
    try:
        return await operation
    except ConnectorDiscoveryError:
        raise
    except Exception:
        pass
    finally:
        _CONNECTOR_HTTP.reset(token)
    raise ConnectorDiscoveryError("unreachable")


async def _public_address(host: str) -> str:
    try:
        return str(ip_address(host))
    except ValueError:
        pass
    # An absolute name avoids the OS DNS search suffix list. TLS still uses the URL host.
    async with asyncio.timeout(_DNS_TIMEOUT):
        addresses = await asyncio.get_running_loop().getaddrinfo(
            host + ".", 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        )
    if not 0 < len(addresses) <= _MAX_DNS_RESULTS:
        raise ConnectorDiscoveryError("unreachable")
    approved: list[str] = []
    for _, _, _, _, sockaddr in addresses:
        address = ip_address(sockaddr[0])
        authority = f"[{address}]" if address.version == 6 else str(address)
        # Apply the same direct-address exclusions to every DNS result.
        if not _valid_endpoint(f"https://{authority}") or (len(sockaddr) == 4 and sockaddr[3]):
            raise ConnectorDiscoveryError("invalid_endpoint")
        approved.append(str(address))
    return approved[0]


async def _prepare_request(request: DiscoveryRequest) -> httpx2.Request:
    endpoint = request.endpoint.get_secret_value()
    if not _valid_endpoint(endpoint):
        raise ConnectorDiscoveryError("invalid_endpoint")
    if request.method not in ("POST", "DELETE") or request.body_length > _MAX_REQUEST_BYTES:
        raise ConnectorDiscoveryError("invalid_response")
    url = httpx2.URL(endpoint)
    headers = {
        "host": url.netloc.decode("ascii"),
        "accept": "application/json, text/event-stream",
        "accept-encoding": "identity",
    }
    if request.method == "POST":
        headers["content-type"] = "application/json"
    for name, value in request.headers.items():
        name = name.lower()
        if name in _REQUEST_HEADERS:
            if name in headers or len(value) > 8199 or any(not 32 <= ord(c) <= 126 for c in value):
                raise ConnectorDiscoveryError("invalid_credentials")
            headers[name] = value
    public_address = await _public_address(url.host)
    extensions: dict[str, object] = {"sni_hostname": url.host, "timeout": _TIMEOUTS.copy()}
    content: bytes | AsyncIterator[bytes]
    if (before_send := request.before_send) is not None:

        async def authorize(event: str, _: dict[str, object]) -> None:
            # HTTP/1 emits this after verified TLS and before writing the first HTTP bytes.
            if event == "http11.send_request_headers.started":
                await before_send()

        async def call_body() -> AsyncIterator[bytes]:
            # Fail closed if a transport version omits the pre-header trace event.
            yield request.body

        extensions["trace"] = authorize
        headers["content-length"] = str(request.body_length)
        content = call_body()
    else:
        content = request.body
    return httpx2.Request(
        request.method,
        url.copy_with(host=public_address),
        headers=headers,
        content=content,
        extensions=extensions,
    )


def _response_headers(response: httpx2.Response) -> tuple[tuple[str, str], ...]:
    headers = response.headers.raw
    if (
        len(headers) > _MAX_HEADERS
        or sum(len(key) + len(value) + 4 for key, value in headers) > _MAX_HEADER_BYTES
    ):
        raise ConnectorDiscoveryError("invalid_response")
    return tuple(
        (key.decode("ascii"), value.decode("latin-1"))
        for key, value in headers
        if key.lower() in _RESPONSE_HEADERS
    )


async def _response_body(response: httpx2.Response) -> AsyncGenerator[bytes, None]:
    remaining = MAX_DISCOVERY_BYTES
    async with aclosing(response.aiter_raw()) as stream:
        while True:
            chunk = await _quiet_http(anext(stream, None))
            if chunk is None:
                return
            remaining -= len(chunk)
            if remaining < 0:
                raise ConnectorDiscoveryError("invalid_response")
            yield chunk


class PublicConnectorHttpTransport:
    """Use a fresh direct HTTP/1 connection for each request to isolate TLS origins."""

    def __init__(self) -> None:
        # Low-level httpcore debug tracing includes response headers. Suppress only
        # connector I/O in this task while keeping other tasks' network logs.
        for name in _HTTP_LOGGERS:
            logging.getLogger(name).addFilter(_LOG_FILTER)

    @asynccontextmanager
    async def request(self, request: DiscoveryRequest) -> AsyncIterator[DiscoveryResponse]:
        outgoing = await _quiet_http(_prepare_request(request))
        transport = httpx2.AsyncHTTPTransport(
            verify=True, trust_env=False, http1=True, http2=False, retries=0
        )
        try:
            response = await _quiet_http(transport.handle_async_request(outgoing))
            try:
                headers = _response_headers(response)
                if 300 <= response.status_code < 400:
                    raise ConnectorDiscoveryError("unreachable")
                body = _response_body(response)
                try:
                    yield DiscoveryResponse(response.status_code, headers, body)
                finally:
                    await _quiet_http(body.aclose())
            finally:
                await _quiet_http(response.aclose())
        finally:
            await _quiet_http(transport.aclose())
