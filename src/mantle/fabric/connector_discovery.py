"""Discover and call MCP tools through a server-owned Streamable HTTP transport."""

import asyncio
import hmac
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from ipaddress import ip_address, ip_network
from typing import Literal, Protocol
from urllib.parse import urlsplit

from pydantic import SecretStr

from .connector_catalog import (
    MAX_DISCOVERY_BYTES,
    MAX_TOOLS,
    ConnectorTool,
    InvalidCatalog,
    _call_schema_accepts,
    _catalog_snapshot,
    _check_schema_shape,
)

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
MAX_PAGES = 16
DISCOVERY_TIMEOUT = 15
CALL_TIMEOUT = 30
MAX_CALL_TEXT_BYTES = 32 * 1024
_MAX_CALL_REQUEST_BYTES = 64 * 1024
# Catalog page identifiers start at two. Reserve the next unique identifier for the call.
_CALL_ID = 2 + MAX_PAGES
_MAX_CURSOR_CHARS = 4096
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_SESSION_ID = re.compile(r"[!-~]{1,256}")
_BEARER_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*")
_PUBLIC_IPV6 = ip_network("2000::/3")
_IPV6_TRANSITION = ip_network("2002::/16")

type DiscoveryFailure = Literal[
    "auth_required",
    "invalid_credentials",
    "invalid_endpoint",
    "invalid_response",
    "session_expired",
    "unreachable",
]


class ConnectorDiscoveryError(Exception):
    def __init__(self, reason: DiscoveryFailure) -> None:
        super().__init__(reason)
        self.reason = reason


type CallFailure = DiscoveryFailure | Literal["invalid_arguments", "tool_changed", "tool_failed"]


class ConnectorCallError(Exception):
    def __init__(self, reason: CallFailure) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class UntrustedConnectorText:
    text: str = field(repr=False)
    trust: Literal["untrusted"] = field(default="untrusted", init=False)


@dataclass(slots=True)
class _SendAuthorization:
    check: Callable[[], Awaitable[None]] = field(repr=False)
    started: bool = field(default=False, init=False)
    allowed: bool = field(default=False, init=False)
    error: Exception | None = field(default=None, init=False, repr=False)

    async def __call__(self) -> None:
        if self.started:
            raise ConnectorDiscoveryError("invalid_response")
        self.started = True
        try:
            await self.check()
        except Exception as error:
            self.error = error
        if self.error is not None:
            raise ConnectorDiscoveryError("unreachable")
        self.allowed = True


@dataclass(frozen=True, slots=True)
class DiscoveryRequest:
    method: Literal["POST", "DELETE"]
    endpoint: SecretStr = field(repr=False)
    headers: Mapping[str, str] = field(repr=False)
    _body: bytes = field(repr=False)
    before_send: _SendAuthorization | None = field(default=None, repr=False)

    @property
    def body_length(self) -> int:
        return len(self._body)

    @property
    def body(self) -> bytes:
        if self.before_send is not None and not self.before_send.allowed:
            raise ConnectorDiscoveryError("invalid_response")
        return self._body


@dataclass(frozen=True, slots=True)
class DiscoveryResponse:
    status: int
    headers: tuple[tuple[str, str], ...] = field(repr=False)
    body: AsyncIterator[bytes] = field(repr=False)


class ConnectorDiscoveryTransport(Protocol):
    """Trusted server adapter. The request may contain a credential and session ID.

    Resolve and validate all destination addresses against public egress policy,
    pin the connection to an approved address, and verify TLS for the URL host.
    Disable proxies, redirects, cookies, decompression and request logging. Return
    an identity-encoded raw body stream and close it on context exit. The adapter
    must also bound its headers, read buffers and timeouts before yielding data.
    When before_send is set, await it exactly once after DNS and TLS setup, just
    before writing HTTP headers. The tool body is available only after approval.
    """

    def request(
        self, request: DiscoveryRequest
    ) -> AbstractAsyncContextManager[DiscoveryResponse]: ...


def _valid_endpoint(endpoint: str) -> bool:
    if (
        not 0 < len(endpoint) <= 3072
        or not endpoint.isascii()
        or any(ord(char) <= 32 or ord(char) == 127 or char in "\\#" for char in endpoint)
    ):
        return False
    try:
        parsed = urlsplit(endpoint)
        host = parsed.hostname
        if (
            parsed.scheme != "https"
            or host is None
            or parsed.username is not None
            or parsed.port not in (None, 443)
            or "%" in parsed.netloc
            or parsed.netloc.endswith(":")
        ):
            return False
    except ValueError:
        return False
    authority = f"[{host}]" if ":" in host else host
    if parsed.netloc.lower() not in {authority, f"{authority}:443"}:
        return False
    try:
        address = ip_address(host)
    except ValueError:
        # Demand an unambiguous DNS name, not an alternate spelling of an IP.
        labels = host.split(".")
        return (
            len(host) <= 253
            and len(labels) >= 2
            and labels[-1][0:1].isalpha()
            and all(_DNS_LABEL.fullmatch(label) for label in labels)
            and labels[-1] not in {"home", "internal", "local", "localhost", "onion"}
            and not host.endswith(".home.arpa")
        )
    return (
        address.is_global
        and not address.is_multicast
        and not address.is_reserved
        and (address.version == 4 or address in _PUBLIC_IPV6 and address not in _IPV6_TRANSITION)
    )


def _configuration_failure(endpoint: str, bearer: SecretStr | None) -> DiscoveryFailure | None:
    if not _valid_endpoint(endpoint):
        return "invalid_endpoint"
    if bearer is not None:
        token = bearer.get_secret_value()
        if len(token) > 8192 or not _BEARER_TOKEN.fullmatch(token):
            return "invalid_credentials"
    return None


def _encode_message(method: str, identifier: int, params: Mapping[str, object]) -> bytes:
    return json.dumps(
        {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params},
        separators=(",", ":"),
        allow_nan=False,
    ).encode("ascii")


def _header(response: DiscoveryResponse, name: str) -> str | None:
    values = [value for key, value in response.headers if key.lower() == name]
    if len(values) > 1:
        raise ConnectorDiscoveryError("invalid_response")
    return values[0] if values else None


def _unique_object(items: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def _reject_constant(_: str) -> object:
    raise ValueError


def _message(data: bytes) -> dict[str, object]:
    try:
        message: object = json.loads(
            data.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant
        )
    except (ValueError, RecursionError):
        message = None
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise ConnectorDiscoveryError("invalid_response")
    return message


def _result(message: dict[str, object], identifier: int) -> dict[str, object]:
    result = message.get("result")
    if (
        type(message.get("id")) is not int
        or message["id"] != identifier
        or "method" in message
        or "error" in message
        or not isinstance(result, dict)
    ):
        raise ConnectorDiscoveryError("invalid_response")
    return result


async def _sse_result(chunks: AsyncIterator[bytes], identifier: int) -> dict[str, object]:
    line = bytearray()
    data: list[bytes] = []
    event_type = b""
    previous_cr = False
    async for chunk in chunks:
        if not chunk:
            continue
        normalized = chunk.removeprefix(b"\n") if previous_cr else chunk
        previous_cr = chunk.endswith(b"\r")
        lines = normalized.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
        for segment in lines[:-1]:
            line.extend(segment)
            if not line:
                if any(data) and event_type in (b"", b"message"):
                    message = _message(b"\n".join(data))
                    is_notification = isinstance(message.get("method"), str) and not (
                        {"id", "result", "error"} & message.keys()
                    )
                    if not is_notification:
                        return _result(message, identifier)
                event_type = b""
                data.clear()
            else:
                key, _, value = line.partition(b":")
                if key == b"data":
                    data.append(bytes(value.removeprefix(b" ")))
                elif key == b"event":
                    event_type = bytes(value.removeprefix(b" "))
            line.clear()
        line.extend(lines[-1])
    raise ConnectorDiscoveryError("invalid_response")


@dataclass
class _ResponseBudget:
    remaining: int = MAX_DISCOVERY_BYTES

    async def take(self, body: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        async for chunk in body:
            self.remaining -= len(chunk)
            if self.remaining < 0:
                raise ConnectorDiscoveryError("invalid_response")
            yield chunk


@dataclass
class _DiscoverySession:
    transport: ConnectorDiscoveryTransport
    endpoint: SecretStr
    bearer: SecretStr | None
    budget: _ResponseBudget
    version: str | None = None
    session_id: SecretStr | None = None
    previous_session_id: SecretStr | None = None

    def _protected_values(self) -> list[str]:
        return [
            secret.get_secret_value()
            for secret in (self.bearer, self.session_id, self.previous_session_id)
            if secret is not None
        ]

    def _reject_credential_echo(self, tools: list[object]) -> None:
        protected = self._protected_values()
        if not protected:
            return
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            for key in ("name", "description"):
                value = tool.get(key)
                if isinstance(value, str) and any(secret in value for secret in protected):
                    raise ConnectorDiscoveryError("invalid_response")

    def _request(
        self,
        method: Literal["POST", "DELETE"],
        body: bytes,
        before_send: _SendAuthorization | None = None,
    ) -> AbstractAsyncContextManager[DiscoveryResponse]:
        headers = {"Accept": "application/json, text/event-stream", "Accept-Encoding": "identity"}
        if method == "POST":
            headers["Content-Type"] = "application/json"
        if self.bearer is not None:
            headers["Authorization"] = "Bearer " + self.bearer.get_secret_value()
        if self.version is not None:
            headers["MCP-Protocol-Version"] = self.version
        if self.session_id is not None:
            headers["MCP-Session-Id"] = self.session_id.get_secret_value()
        return self.transport.request(
            DiscoveryRequest(method, self.endpoint, headers, body, before_send)
        )

    def _validate_response(self, response: DiscoveryResponse, status: int) -> None:
        if response.status in (401, 403):
            raise ConnectorDiscoveryError("auth_required")
        if response.status == 404 and self.session_id is not None:
            raise ConnectorDiscoveryError("session_expired")
        if response.status != status:
            raise ConnectorDiscoveryError("unreachable")
        encoding = _header(response, "content-encoding")
        if encoding is not None and encoding.strip().lower() != "identity":
            raise ConnectorDiscoveryError("invalid_response")
        session_id = _header(response, "mcp-session-id")
        if session_id is None:
            return
        if not _SESSION_ID.fullmatch(session_id) or "," in session_id:
            raise ConnectorDiscoveryError("invalid_response")
        if self.version is None:
            self.session_id = SecretStr(session_id)
        elif self.session_id is None or not hmac.compare_digest(
            self.session_id.get_secret_value(), session_id
        ):
            raise ConnectorDiscoveryError("invalid_response")

    async def rpc(
        self, method: str, identifier: int, params: Mapping[str, object]
    ) -> dict[str, object]:
        return await self.post(_encode_message(method, identifier, params), identifier, self.budget)

    async def post(
        self,
        content: bytes,
        identifier: int,
        budget: _ResponseBudget,
        before_send: _SendAuthorization | None = None,
    ) -> dict[str, object]:
        async with self._request("POST", content, before_send) as response:
            if before_send is not None and not before_send.allowed:
                raise ConnectorDiscoveryError("invalid_response")
            self._validate_response(response, 200)
            raw_type = _header(response, "content-type") or ""
            content_type = raw_type.partition(";")[0].strip().lower()
            chunks = budget.take(response.body)
            if content_type == "application/json":
                data = b"".join([chunk async for chunk in chunks])
                return _result(_message(data), identifier)
            if content_type == "text/event-stream":
                return await _sse_result(chunks, identifier)
            raise ConnectorDiscoveryError("invalid_response")

    async def catalog(
        self, selected_tool: str | None = None
    ) -> tuple[tuple[ConnectorTool, ...], bytes | None]:
        result = await self.rpc(
            "initialize",
            1,
            {
                "protocolVersion": PROTOCOL_VERSIONS[0],
                "clientInfo": {"name": "Mantle", "version": "1.0"},
                "capabilities": {},
            },
        )
        version, server_info, capabilities = (
            result.get("protocolVersion"),
            result.get("serverInfo"),
            result.get("capabilities"),
        )
        if (
            not isinstance(version, str)
            or version not in PROTOCOL_VERSIONS
            or not isinstance(server_info, dict)
            or not isinstance(server_info.get("name"), str)
            or not isinstance(server_info.get("version"), str)
            or not isinstance(capabilities, dict)
            or not isinstance(capabilities.get("tools"), dict)
        ):
            raise ConnectorDiscoveryError("invalid_response")
        self.version = version
        notice = b'{"jsonrpc":"2.0","method":"notifications/initialized"}'
        async with self._request("POST", notice) as response:
            self._validate_response(response, 202)
            async for chunk in self.budget.take(response.body):
                if chunk:
                    raise ConnectorDiscoveryError("invalid_response")

        tools: list[object] = []
        cursors: set[str] = set()
        params: dict[str, object] = {}
        for identifier in range(2, 2 + MAX_PAGES):
            result = await self.rpc("tools/list", identifier, params)
            page = result.get("tools")
            if not isinstance(page, list) or len(tools) + len(page) > MAX_TOOLS:
                raise ConnectorDiscoveryError("invalid_response")
            self._reject_credential_echo(page)
            tools.extend(page)
            if "nextCursor" not in result:
                return _catalog_snapshot(tools, selected_tool)
            cursor = result["nextCursor"]
            if (
                not isinstance(cursor, str)
                or not 0 < len(cursor) <= _MAX_CURSOR_CHARS
                or cursor in cursors
            ):
                raise ConnectorDiscoveryError("invalid_response")
            cursors.add(cursor)
            params = {"cursor": cursor}
        raise ConnectorDiscoveryError("invalid_response")

    async def close(self) -> None:
        if self.version is not None and self.session_id is not None:
            try:
                async with asyncio.timeout(2), self._request("DELETE", b""):
                    # The server may decline explicit cleanup; the response body is unused.
                    pass
            except Exception:
                pass


async def discover_connector_tools(
    transport: ConnectorDiscoveryTransport, endpoint: SecretStr, *, bearer: SecretStr | None = None
) -> tuple[ConnectorTool, ...]:
    """Return a complete catalog snapshot, leaving persistence to the caller."""
    if (failure := _configuration_failure(endpoint.get_secret_value(), bearer)) is not None:
        raise ConnectorDiscoveryError(failure)

    budget = _ResponseBudget()
    session = _DiscoverySession(transport, endpoint, bearer, budget)
    try:
        async with asyncio.timeout(DISCOVERY_TIMEOUT):
            try:
                tools, _ = await session.catalog()
            except ConnectorDiscoveryError as error:
                if error.reason != "session_expired":
                    raise
                # Expired sessions can only be retried from an empty cursor and catalog.
                session = _DiscoverySession(
                    transport, endpoint, bearer, budget, previous_session_id=session.session_id
                )
                tools, _ = await session.catalog()
    except ConnectorDiscoveryError:
        raise
    except InvalidCatalog:
        reason: DiscoveryFailure = "invalid_response"
    except Exception:
        reason = "unreachable"
    else:
        await session.close()
        return tools
    raise ConnectorDiscoveryError(reason)


def _call_request(name: str, arguments: Mapping[str, object]) -> bytes:
    try:
        params = dict(arguments)
        _check_schema_shape(params, 0, _MAX_CALL_REQUEST_BYTES)
        body = _encode_message("tools/call", _CALL_ID, {"name": name, "arguments": params})
    except (TypeError, ValueError, RecursionError):
        body = b""
    if not body or len(body) > _MAX_CALL_REQUEST_BYTES:
        raise ConnectorCallError("invalid_arguments")
    return body


def _call_text(result: dict[str, object], protected: list[str]) -> UntrustedConnectorText:
    is_error = result.get("isError", False)
    if is_error is True:
        raise ConnectorCallError("tool_failed")
    content = result.get("content")
    if (
        is_error is not False
        or not isinstance(content, list)
        or result.keys() - {"content", "isError", "_meta"}
    ):
        raise ConnectorCallError("invalid_response")
    parts: list[str] = []
    remaining = MAX_CALL_TEXT_BYTES
    for block in content:
        if (
            not isinstance(block, dict)
            or block.get("type") != "text"
            or block.keys() - {"type", "text", "annotations", "_meta"}
            or not isinstance(text := block.get("text"), str)
        ):
            raise ConnectorCallError("invalid_response")
        try:
            size = len(text.encode("utf-8"))
        except UnicodeError:
            size = MAX_CALL_TEXT_BYTES + 1
        remaining -= size + bool(parts)
        if remaining < 0:
            raise ConnectorCallError("invalid_response")
        parts.append(text)
    # Detect credentials echoed across multiple content blocks as well as within one.
    combined = "".join(parts)
    if any(secret in combined for secret in protected):
        raise ConnectorCallError("invalid_response")
    return UntrustedConnectorText("\n".join(parts))


async def _call_io[T](operation: Awaitable[T]) -> T:
    try:
        return await operation
    except ConnectorDiscoveryError as error:
        reason: CallFailure = error.reason
    except InvalidCatalog:
        reason = "invalid_response"
    except Exception:
        reason = "unreachable"
    raise ConnectorCallError(reason)


async def call_connector_tool(
    transport: ConnectorDiscoveryTransport,
    endpoint: SecretStr,
    *,
    approved_tool: ConnectorTool,
    arguments: Mapping[str, object],
    before_call: Callable[[], Awaitable[None]],
    bearer: SecretStr | None = None,
) -> UntrustedConnectorText:
    """Call a previously approved tool once after live catalog and authorization checks.

    The caller owns the authorization decision. The callback must recheck that
    decision immediately before the POST. Its exceptions propagate unchanged.
    A failed call may have reached the server and must not be replayed here.
    """
    address = endpoint.get_secret_value()
    if "?" in address:
        raise ConnectorCallError("invalid_endpoint")
    if (failure := _configuration_failure(address, bearer)) is not None:
        raise ConnectorCallError(failure)
    body = _call_request(approved_tool.name, arguments)
    session = _DiscoverySession(transport, endpoint, bearer, _ResponseBudget())
    authorization = _SendAuthorization(before_call)
    deadline = asyncio.timeout(CALL_TIMEOUT)
    try:
        async with deadline:
            # Compare the entire persisted tool entry, including the approved description.
            tools, schema = await _call_io(session.catalog(approved_tool.name))
            if approved_tool not in tools or schema is None:
                raise ConnectorCallError("tool_changed")
            # Validate the serialized arguments. The caller may change the
            # original mapping while we read the catalog or await authorization.
            arguments_to_send = json.loads(body)["params"]["arguments"]
            try:
                valid = _call_schema_accepts(schema, arguments_to_send)
            except InvalidCatalog:
                raise ConnectorCallError("invalid_response") from None
            if not valid:
                raise ConnectorCallError("invalid_arguments")
            result = await _call_io(session.post(body, _CALL_ID, _ResponseBudget(), authorization))
            return _call_text(result, session._protected_values())
    except ConnectorCallError:
        if authorization.error is None:
            raise
    except TimeoutError:
        if not deadline.expired():
            raise
    finally:
        await session.close()
    if authorization.error is not None:
        raise authorization.error
    raise ConnectorCallError("unreachable")
