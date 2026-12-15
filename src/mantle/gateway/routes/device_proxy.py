"""Open a web service running on a device, such as TensorBoard, in the browser (M6-07).

The owner asks for a view on the instance origin (``POST .../proxy-sessions``) and gets a link
to ``MANTLE_PROXY_ORIGIN``, a hostname of its own: proxied pages are untrusted and must never
share the instance's origin or cookies. The link carries a 10-minute capability bound to the
user, device, port and login session. The first request trades it for a cookie scoped to that
device and port, and every request renews it, so an idle view expires after 10 minutes and a
signed-out session ends every view at once. Requests reach ``127.0.0.1:PORT`` on the device,
which allows only the ports its owner listed (``mantle device proxy allow``). WebSockets require a separate negotiated capability.
"""

import asyncio
import base64
import hmac
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from struct import Struct
from typing import Annotated, cast
from urllib.parse import parse_qsl, quote, urlencode, urlsplit
from uuid import UUID

from fastapi import APIRouter, FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field, JsonValue
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send

from mantle.auth.sessions import SESSION_COOKIE, SessionService, browser_session_id
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import KeyRing
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.runtime.devices import DeviceOffline
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.admin_protocol import requires_mfa
from mantle.substrate.auth import PostgresAuthStore, PostgresLoginStore
from mantle.substrate.events import PostgresEventLog

from ..authentication import BrowserPrincipal, identity_database
from ..device_work import LinkBridge, bridge

FEATURE = "proxy.v1"
COOKIE = "mantle_proxy"
TTL = timedelta(minutes=10)
RENEW_BELOW = timedelta(minutes=8)
MAX_REQUEST = 512 * 1024
TIMEOUT_S = 45.0
_CLAIMS = Struct("!16s16s16sHQQ")
_DOMAIN = b"mantle.device.proxy.v1\0"
_PATH = re.compile(r"^/v1/devices/([0-9a-f-]{36})/proxy/([0-9]{1,5})(/.*)?$")
_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
    }
)
_DROPPED_REQUEST = frozenset({"forwarded", "x-real-ip", "cookie"})
_DROPPED_REPLY = frozenset(
    {
        "content-security-policy",
        "content-security-policy-report-only",
        "x-frame-options",
        "strict-transport-security",
        "service-worker-allowed",
        "clear-site-data",
        "alt-svc",
        "refresh",
        "set-cookie",
        "access-control-allow-origin",
        "access-control-allow-credentials",
    }
)
# The service runs on its own origin; the sandbox keeps the rest of the page's powers small.
_CSP = (
    "sandbox allow-scripts allow-forms allow-same-origin allow-popups allow-downloads "
    "allow-modals; frame-ancestors 'self'"
)

router = APIRouter()


@dataclass(frozen=True, slots=True)
class ProxyAccess:
    user: UUID
    device: UUID
    session: UUID
    port: int
    expires: datetime


class InvalidProxyAccess(Exception):
    """Never include the capability or its decoded fields in errors."""


def _encode(message: bytes) -> str:
    return base64.urlsafe_b64encode(message).rstrip(b"=").decode("ascii")


def issue(keys: KeyRing, now: datetime, access: ProxyAccess, *, cookie: bool = False) -> str:
    start = int(now.timestamp())
    claims = _CLAIMS.pack(
        access.user.bytes,
        access.device.bytes,
        access.session.bytes,
        access.port,
        start,
        start + int(TTL.total_seconds()),
    )
    signed = keys.active_id.encode("ascii") + claims
    tag = hmac.digest(
        keys.active.get_secret_value(),
        _DOMAIN + (b"cookie:" if cookie else b"link:") + signed,
        "sha256",
    )
    return _encode(signed + tag)


def verify(
    keys: KeyRing, now: datetime, raw: str, device: UUID, port: int, *, cookie: bool = False
) -> ProxyAccess:
    """Authenticate the claims for this device and port. The caller still checks the session,
    the device's owner and whether it is online."""
    if not 1 <= len(raw) <= 160 or not raw.isascii():
        raise InvalidProxyAccess
    try:
        data = base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True)
        key = keys.keys_by_id().get(data[:8].decode("ascii"))
    except ValueError:
        raise InvalidProxyAccess from None
    if len(data) != 8 + _CLAIMS.size + 32 or not key or not hmac.compare_digest(raw, _encode(data)):
        raise InvalidProxyAccess
    if not hmac.compare_digest(
        data[-32:],
        hmac.digest(
            key.get_secret_value(),
            _DOMAIN + (b"cookie:" if cookie else b"link:") + data[:-32],
            "sha256",
        ),
    ):
        raise InvalidProxyAccess
    user, target, session, bound_port, start, end = _CLAIMS.unpack(data[8:-32])
    if (
        target != device.bytes
        or bound_port != port
        or not start <= now.timestamp() < end
        or end - start != TTL.total_seconds()
    ):
        raise InvalidProxyAccess
    return ProxyAccess(
        UUID(bytes=user),
        device,
        UUID(bytes=session),
        port,
        datetime.fromtimestamp(end, UTC),
    )


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").rstrip(".").lower()


def _request_host(scope: Scope) -> str:
    for name, value in scope.get("headers", []):
        if name == b"host":
            raw = bytes(value).decode("latin-1").strip().lower()
            if raw.startswith("["):
                return str(raw.split("]", 1)[0] + "]")
            return str(raw.rsplit(":", 1)[0].rstrip("."))
    return ""


class ProxyHostGuard:
    """Keep proxied pages and the instance apart: the proxy hostname serves nothing but
    proxied views, and proxied views are served on no other hostname."""

    def __init__(self, app: ASGIApp, proxy_host: str | None) -> None:
        self.app = app
        self.proxy_host = proxy_host

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            on_proxy = self.proxy_host is not None and _request_host(scope) == self.proxy_host
            path = scope.get("path", "")
            # Reject non-canonical parameters too: UUID and int coercion accepts
            # forms which do not match the canonical view pattern.
            view_route = re.match(r"^/v1/devices/[^/]+/proxy(?:/|$)", path)
            if (on_proxy and not _PATH.fullmatch(path)) or (not on_proxy and view_route):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                await PlainTextResponse("Not found", status_code=404)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class ProxySessionBody(BaseModel):
    port: Annotated[int, Field(ge=1, le=65535)]


class ProxySessionReply(BaseModel):
    url: str
    expires_at: datetime


_ERRORS: dict[int | str, dict[str, object]] = {
    404: {"description": "The device is not yours"},
    409: {"description": "Local web services cannot be opened"},
    503: {"description": "The device is offline"},
}


@router.post(
    "/v1/devices/{device_id}/proxy-sessions",
    status_code=201,
    responses=_ERRORS,
    summary="Open a web service running on a device",
)
async def open_view(
    device_id: UUID, body: ProxySessionBody, request: Request, principal: BrowserPrincipal
) -> ProxySessionReply:
    """Return a short-lived link to a local web service (such as TensorBoard on port 6006)
    on one of your devices. The device must allow the port."""
    origin: str | None = request.app.state.proxy_origin
    if origin is None:
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "This instance has no proxy origin (MANTLE_PROXY_ORIGIN)",
            status_code=409,
            details={"reason": "proxy_disabled"},
        )
    ctx = principal.tenant()
    found = await bridge(request)
    device = await found.owned(ctx, device_id)
    if device is None:
        raise MantleError(ErrorCode.NOT_FOUND, "Device unavailable", status_code=404)
    if not device.online:
        raise MantleError(ErrorCode.DEVICE_UNAVAILABLE, "The device is offline", status_code=503)
    if FEATURE not in device.features:
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "The device cannot open local web services; update its client",
            status_code=409,
            details={"reason": "device_unsupported"},
        )
    clock: Clock = request.app.state.work_clock
    now = clock.now()
    access = ProxyAccess(ctx.user_id, device_id, browser_session_id(principal), body.port, now)
    token = issue(request.app.state.secrets.token_hmac_key, now, access)
    return ProxySessionReply(
        url=f"{origin}/v1/devices/{device_id}/proxy/{body.port}/?{urlencode({COOKIE: token})}",
        expires_at=now + TTL,
    )


def _refused(status: int, message: str) -> PlainTextResponse:
    return PlainTextResponse(
        message,
        status_code=status,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
            "Referrer-Policy": "no-referrer",
        },
    )


async def _owner(request: HTTPConnection, access: ProxyAccess) -> TenantContext | None:
    """The owner's context, if the login session the view was opened from is still live."""
    clock: Clock = request.app.state.work_clock
    database = await identity_database(request)
    now = clock.now()
    sessions = await PostgresAuthStore(database).list_sessions(access.user, now)
    session = next((s for s in sessions if s.id == access.session), None)
    if session is None:
        return None
    store = PostgresLoginStore(database, PostgresEventLog(database, clock))
    identity = await store.active_session(session.token_hash, now)
    if (
        identity is None
        or identity.session.user_id != access.user
        or identity.session.id != access.session
        or identity.session.mfa_pending
    ):
        return None
    if not identity.mfa_enabled:
        policy = (await PostgresInstanceAdmin(database).registration_policy()).mfa_required
        if requires_mfa(policy, is_admin=identity.is_admin):
            return None
    return SessionService.principal(identity).tenant()


def _cookie_path(device: UUID, port: int) -> str:
    return f"/v1/devices/{device}/proxy/{port}/"


def _local_path(request: HTTPConnection, device: UUID, port: int, rest: str) -> str:
    prefix = _cookie_path(device, port)
    raw: bytes = request.scope.get("raw_path", b"")
    if raw.startswith(prefix.encode()) and raw.isascii():
        return "/" + raw[len(prefix) :].decode("ascii")
    return "/" + quote(rest, safe="/")


def _set_cookie(response: Response, token: str, device: UUID, port: int) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(TTL.total_seconds()),
        path=_cookie_path(device, port),
        secure=True,
        httponly=True,
        samesite="lax",
    )


def _forwarded_headers(request: HTTPConnection) -> list[list[str]]:
    kept: list[list[str]] = []
    for name, value in request.headers.items():
        lower = name.lower()
        if lower in _HOP or lower in _DROPPED_REQUEST or lower.startswith("x-forwarded-"):
            continue
        kept.append([name, value])
    # The service's own cookies pass through; Mantle's capability never does.
    cookies = [
        f"{name}={value}"
        for name, value in request.cookies.items()
        if name not in {COOKIE, SESSION_COOKIE}
    ]
    if cookies:
        kept.append(["Cookie", "; ".join(cookies)])
    return kept


def _reply_headers(raw: object, device: UUID, port: int) -> list[tuple[str, str]]:
    kept: list[tuple[str, str]] = []
    for pair in raw if isinstance(raw, list) else []:
        if not (
            isinstance(pair, list) and len(pair) == 2 and all(isinstance(p, str) for p in pair)
        ):
            continue
        name, value = pair
        if not re.fullmatch(r"[A-Za-z0-9-]+", name) or not all(
            32 <= ord(c) <= 255 and ord(c) != 127 for c in value
        ):
            continue
        lower = name.lower()
        if lower == "location":
            prefix = _cookie_path(device, port)
            if value.startswith("/") and not value.startswith("//") and "\\" not in value:
                kept.append((name, value if value.startswith(prefix) else prefix + value[1:]))
        elif lower == "set-cookie":
            if "=" in value and value.split("=", 1)[0].strip() not in {
                COOKIE,
                SESSION_COOKIE,
            }:  # A service cannot replace ours.
                kept.append((name, _scoped_cookie(value, device, port)))
        elif lower not in _HOP and lower not in _DROPPED_REPLY and "\n" not in value:
            kept.append((name, value))
    return kept


def _scoped_cookie(value: str, device: UUID, port: int) -> str:
    """Keep a service's cookie to its own view: no domain, the view's path, never ours."""
    parts = [p.strip() for p in value.split(";")]
    kept = [parts[0]] + [
        p for p in parts[1:] if p and p.split("=", 1)[0].strip().lower() not in ("domain", "path")
    ]
    return "; ".join([*kept, f"Path={_cookie_path(device, port)}"])


@router.api_route(
    "/v1/devices/{device_id}/proxy/{port}/{rest:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
async def proxied(device_id: UUID, port: int, rest: str, request: Request) -> Response:
    state = request.app.state
    clock: Clock = state.work_clock
    keys: KeyRing = state.secrets.token_hmac_key
    if not 1 <= port <= 65535:
        return _refused(404, "Not found")
    now = clock.now()
    query = parse_qsl(request.url.query, keep_blank_values=True)
    offered = [value for name, value in query if name == COOKIE]
    query = [(name, value) for name, value in query if name not in {COOKIE, SESSION_COOKIE}]
    if len(offered) > 1 or request.headers.get("service-worker"):
        return _refused(400, "Invalid proxy request.")
    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and request.headers.get("origin") != state.proxy_origin
    ):
        return _refused(403, "Open this view from the proxy origin.")
    raw = offered[0] if offered else request.cookies.get(COOKIE)
    try:
        access = verify(keys, now, raw or "", device_id, port, cookie=not offered)
    except InvalidProxyAccess:
        return _refused(401, "This view has expired. Open it again from Mantle.")
    ctx = await _owner(request, access)
    if ctx is None or ctx.user_id != access.user:
        return _refused(401, "This view has expired. Open it again from Mantle.")
    if offered:
        # Trade the link's capability for a cookie, and drop it from the address bar.
        if request.method not in ("GET", "HEAD"):
            return _refused(400, "Open this view with its link.")
        target = (
            _cookie_path(device_id, port).rstrip("/")
            + _local_path(request, device_id, port, rest)
            + (f"?{urlencode(query)}" if query else "")
        )
        moved = RedirectResponse(target, status_code=303)
        _set_cookie(moved, issue(keys, now, access, cookie=True), device_id, port)
        moved.headers["Referrer-Policy"] = "no-referrer"
        moved.headers["Cache-Control"] = "no-store"
        return moved
    found: LinkBridge = await bridge(request)
    device = await found.owned(ctx, device_id)
    if device is None:
        return _refused(404, "Not found")
    if not device.online or FEATURE not in device.features:
        return _refused(503, "The device is offline.")
    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > MAX_REQUEST:
            return _refused(413, "The request is too large to send to the device.")
        body.extend(part)
    ids: IdSource = state.work_ids
    run = ids()
    target = _local_path(request, device_id, port, rest) + (f"?{urlencode(query)}" if query else "")
    try:
        first = await found.invoke(
            ctx,
            device_id,
            "proxy.http",
            {
                "port": port,
                "method": request.method,
                "target": target,
                "prefix": _cookie_path(device_id, port),
                "headers": cast(JsonValue, _forwarded_headers(request)),
                "body": base64.b64encode(body).decode("ascii"),
            },
            run_id=run,
            timeout_s=TIMEOUT_S,
        )
    except DeviceOffline:
        return _refused(503, "The device is offline.")
    if not first.ok or not isinstance(first.data, dict):
        if first.error_code == "forbidden":
            return _refused(403, "This port is not allowed on the device.")
        if first.error_code == "service_unavailable":
            return _refused(502, "Nothing answered on this port of the device.")
        return _refused(502, "The device could not open this page.")
    data = first.data
    status, size = data.get("status"), data.get("size")
    try:
        opening = base64.b64decode(str(data.get("data") or ""), validate=True)
    except ValueError:
        return _refused(502, "The device returned an invalid page.")
    if (
        type(status) is not int
        or not 200 <= status <= 599
        or type(size) is not int
        or not len(opening) <= size <= 64 * 1024 * 1024
        or (len(opening) < size and not isinstance(data.get("handle"), str))
    ):
        return _refused(502, "The device returned an invalid page.")
    handle = data.get("handle")

    async def stream() -> AsyncIterator[bytes]:
        yield opening
        sent = len(opening)
        while isinstance(handle, str) and sent < size:
            more = await found.invoke(
                ctx,
                device_id,
                "proxy.read",
                {"handle": handle, "offset": sent},
                run_id=run,
                timeout_s=TIMEOUT_S,
            )
            if not more.ok or not isinstance(more.data, dict):
                return
            chunk = base64.b64decode(str(more.data.get("data") or ""))
            if not chunk:
                return
            sent += len(chunk)
            yield chunk

    headers = _reply_headers(data.get("headers"), device_id, port)
    response = StreamingResponse(stream(), status_code=status)
    for name, value in headers:
        response.headers.append(name, value)
    if status not in {204, 304}:
        response.headers["Content-Length"] = str(size)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Content-Security-Policy"] = _CSP
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if access.expires - now < RENEW_BELOW:
        renewed = ProxyAccess(access.user, device_id, access.session, port, now)
        _set_cookie(response, issue(keys, now, renewed, cookie=True), device_id, port)
    return response


def install(app: FastAPI, settings: Settings) -> None:
    app.state.proxy_origin = settings.proxy_origin
    app.add_middleware(
        ProxyHostGuard, proxy_host=host_of(settings.proxy_origin) if settings.proxy_origin else None
    )
    app.include_router(router)


@router.websocket("/v1/devices/{device_id}/proxy/{port}/{rest:path}")
async def proxied_socket(device_id: UUID, port: int, rest: str, websocket: WebSocket) -> None:
    """Only a view opened over HTTPS can upgrade, never a link from the query."""
    state = websocket.app.state
    clock: Clock = state.work_clock
    if (
        not state.proxy_origin
        or websocket.headers.get("origin") != state.proxy_origin
        or COOKIE in websocket.query_params
        or not 1 <= port <= 65535
    ):
        await websocket.close(code=1008)
        return
    try:
        access = verify(
            state.secrets.token_hmac_key,
            clock.now(),
            websocket.cookies.get(COOKIE, ""),
            device_id,
            port,
            cookie=True,
        )
    except InvalidProxyAccess:
        await websocket.close(code=1008)
        return
    ctx = await _owner(websocket, access)
    if ctx is None or ctx.user_id != access.user:
        await websocket.close(code=1008)
        return
    found = await bridge(websocket)
    device = await found.owned(ctx, device_id)
    if not device or not device.online or "proxy.ws.v1" not in device.features:
        await websocket.close(code=1008)
        return
    ids: IdSource = state.work_ids
    run = ids()
    handle: str | None = None

    async def send_op(action: str, extra: dict[str, JsonValue]) -> dict[str, JsonValue]:
        if action != "close" and (
            clock.now() >= access.expires or await _owner(websocket, access) is None
        ):
            raise InvalidProxyAccess
        result = await found.invoke(
            ctx,
            device_id,
            "proxy.ws." + action,
            {"port": port, "handle": handle, **extra},
            run_id=run,
            timeout_s=12,
        )
        if not result.ok or not isinstance(result.data, dict):
            raise DeviceOffline
        return result.data

    async def upstream() -> None:
        while True:
            data = await websocket.receive()
            if data["type"] == "websocket.disconnect":
                return
            if (text := data.get("text")) is not None:
                if len(text.encode()) > MAX_REQUEST:
                    raise InvalidProxyAccess
                await send_op("write", {"text": text})
            else:
                raw = data.get("bytes", b"")
                if len(raw) > MAX_REQUEST:
                    raise InvalidProxyAccess
                await send_op("write", {"binary": base64.b64encode(raw).decode("ascii")})

    async def downstream() -> None:
        while True:
            event = await send_op("read", {})
            if clock.now() >= access.expires or await _owner(websocket, access) is None:
                raise InvalidProxyAccess
            if isinstance(text := event.get("text"), str):
                await websocket.send_text(text)
            elif isinstance(binary := event.get("binary"), str):
                await websocket.send_bytes(base64.b64decode(binary, validate=True))
            elif event.get("idle") is not True:
                raise InvalidProxyAccess

    protocol = "v1.kernel.websocket.jupyter.org"
    requested = protocol if protocol in websocket.scope.get("subprotocols", ()) else None
    query = urlencode(websocket.query_params.multi_items())
    fields: dict[str, JsonValue] = {
        "prefix": _cookie_path(device_id, port),
        "target": _local_path(websocket, device_id, port, rest) + ("?" + query if query else ""),
        "protocol": requested,
    }
    for key, value in _forwarded_headers(websocket):
        if key.lower() in {"cookie", "authorization"}:
            fields[key.title()] = value
    code = 1000
    try:
        ready = await send_op("open", fields)
        session_key = ready.get("handle")
        if not isinstance(session_key, str) or not 1 <= len(session_key) <= 128:
            raise InvalidProxyAccess
        handle = session_key
        selected = ready.get("protocol")
        if selected not in (None, requested):
            raise InvalidProxyAccess
        await websocket.accept(subprotocol=requested if selected else None)
        tasks = [asyncio.create_task(upstream()), asyncio.create_task(downstream())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    except (WebSocketDisconnect, DeviceOffline, OSError, ValueError, InvalidProxyAccess):
        code = 1008
    finally:
        if handle is not None:
            try:
                await send_op("close", {})
            except DeviceOffline:
                pass
        if websocket.client_state.name != "DISCONNECTED":
            await websocket.close(code=code)
