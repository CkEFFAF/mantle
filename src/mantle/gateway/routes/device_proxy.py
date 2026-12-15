"""Open a web service running on a device, such as TensorBoard, in the browser (M6-07).

The owner asks for a view on the instance origin (``POST .../proxy-sessions``) and gets a link
to ``MANTLE_PROXY_ORIGIN``, a hostname of its own: proxied pages are untrusted and must never
share the instance's origin or cookies. The link carries a 10-minute capability bound to the
user, device, port and login session. The first request trades it for a cookie scoped to that
device and port, and every request renews it, so an idle view expires after 10 minutes and a
signed-out session ends every view at once. Requests reach ``127.0.0.1:PORT`` on the device,
which allows only the ports its owner listed (``mantle device proxy allow``). WebSockets are
not relayed yet.
"""

import base64
import hmac
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from struct import Struct
from typing import Annotated, cast
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import UUID

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field, JsonValue
from starlette.types import ASGIApp, Receive, Scope, Send

from mantle.auth.sessions import SessionService, browser_session_id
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


def issue(keys: KeyRing, now: datetime, access: ProxyAccess) -> str:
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
    tag = hmac.digest(keys.active.get_secret_value(), _DOMAIN + signed, "sha256")
    return _encode(signed + tag)


def verify(keys: KeyRing, now: datetime, raw: str, device: UUID, port: int) -> ProxyAccess:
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
        data[-32:], hmac.digest(key.get_secret_value(), _DOMAIN + data[:-32], "sha256")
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
            if on_proxy != bool(_PATH.match(scope.get("path", ""))):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                await HTMLResponse("Not found", status_code=404)(scope, receive, send)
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
    device = next((d for d in await found.devices(ctx) if d.id == device_id), None)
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


def _refused(status: int, message: str) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><title>Mantle</title><p>{message}</p>",
        status_code=status,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
            "Referrer-Policy": "no-referrer",
        },
    )


async def _owner(request: Request, access: ProxyAccess) -> TenantContext | None:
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


def _forwarded_headers(request: Request) -> list[list[str]]:
    kept: list[list[str]] = []
    for name, value in request.headers.items():
        lower = name.lower()
        if lower in _HOP or lower in _DROPPED_REQUEST or lower.startswith("x-forwarded-"):
            continue
        kept.append([name, value])
    # The service's own cookies pass through; Mantle's capability never does.
    cookies = [f"{name}={value}" for name, value in request.cookies.items() if name != COOKIE]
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
        lower = name.lower()
        if lower == "set-cookie":
            if value.split("=", 1)[0].strip() != COOKIE:  # A service cannot replace ours.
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
    query = [(name, value) for name, value in query if name != COOKIE]
    raw = offered[0] if len(offered) == 1 else request.cookies.get(COOKIE)
    try:
        access = verify(keys, now, raw or "", device_id, port)
    except InvalidProxyAccess:
        return _refused(401, "This view has expired. Open it again from Mantle.")
    ctx = await _owner(request, access)
    if ctx is None or ctx.user_id != access.user:
        return _refused(401, "This view has expired. Open it again from Mantle.")
    if offered:
        # Trade the link's capability for a cookie, and drop it from the address bar.
        if request.method not in ("GET", "HEAD"):
            return _refused(400, "Open this view with its link.")
        target = request.url.path + (f"?{urlencode(query)}" if query else "")
        moved = RedirectResponse(target, status_code=303)
        _set_cookie(moved, raw or "", device_id, port)
        moved.headers["Referrer-Policy"] = "no-referrer"
        moved.headers["Cache-Control"] = "no-store"
        return moved
    found: LinkBridge = await bridge(request)
    device = next((d for d in await found.devices(ctx) if d.id == device_id), None)
    if device is None:
        return _refused(404, "Not found")
    if not device.online or FEATURE not in device.features:
        return _refused(503, "The device is offline.")
    body = await request.body()
    if len(body) > MAX_REQUEST:
        return _refused(413, "The request is too large to send to the device.")
    ids: IdSource = state.work_ids
    run = ids()
    target = "/" + rest + (f"?{urlencode(query)}" if query else "")
    try:
        first = await found.invoke(
            ctx,
            device_id,
            "proxy.http",
            {
                "port": port,
                "method": request.method,
                "target": target,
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
            return _refused(502, f"Nothing answered on port {port} of the device.")
        return _refused(502, "The device could not open this page.")
    data = first.data
    status, size = data.get("status"), data.get("size")
    try:
        opening = base64.b64decode(str(data.get("data") or ""), validate=True)
    except ValueError:
        return _refused(502, "The device returned an invalid page.")
    if type(status) is not int or not 100 <= status <= 599 or type(size) is not int:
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
    response.headers["Content-Length"] = str(size)
    response.headers["Content-Security-Policy"] = _CSP
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if access.expires - now < RENEW_BELOW:
        renewed = ProxyAccess(access.user, device_id, access.session, port, now)
        _set_cookie(response, issue(keys, now, renewed), device_id, port)
    return response


def install(app: FastAPI, settings: Settings) -> None:
    app.state.proxy_origin = settings.proxy_origin
    app.add_middleware(
        ProxyHostGuard, proxy_host=host_of(settings.proxy_origin) if settings.proxy_origin else None
    )
    app.include_router(router)
