"""Terminal, browser and desktop of your own device in Mantle (0014 §3.5, W-10).

Only the owner, signed in on a page and freshly confirmed, can open a session: no token, no
shared access and no bot reaches these routes. Every start and end is an event.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.principal import PrincipalKind
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.fabric.remote import (
    FEATURE,
    IDLE,
    LONGEST,
    Answer,
    Away,
    Gone,
    Kind,
    Reason,
    RemoteSession,
    RemoteSessions,
)
from mantle.runtime.devices import DeviceOffline
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.protocol import Owner

from ..authentication import (
    BrowserPrincipal,
    identity_database,
    require_step_up,
    socket_principal,
)
from ..device_work import bridge

CLOSE_UNAUTHENTICATED = 4401
CLOSE_ENDED = 4404
_ERRORS: dict[int | str, dict[str, object]] = {
    code: {"model": ErrorEnvelope, "description": text}
    for code, text in (
        (401, "Sign in, or confirm your password again"),
        (403, "CSRF verification failed"),
        (404, "The device is not yours"),
        (409, "The device does not offer this"),
        (429, "Too many sessions"),
        (502, "The session did not start"),
        (503, "The device is offline"),
    )
}
router = APIRouter(tags=["device remote sessions"], responses=_ERRORS)

type State = Literal["ready", "off", "ask", "missing", "root"]


class RemoteState(BaseModel):
    terminal: State
    browser: State
    desktop: State


class RemoteStart(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Kind
    cols: Annotated[int, Field(ge=2, le=500)] = 80
    rows: Annotated[int, Field(ge=1, le=300)] = 24
    width: Annotated[int, Field(ge=200, le=3840)] = 1280
    height: Annotated[int, Field(ge=150, le=2160)] = 800
    url: Annotated[str, Field(max_length=4096)] | None = None


class RemoteStarted(BaseModel):
    id: UUID
    expires_at: datetime
    idle_seconds: int


class RemoteConsent(BaseModel):
    allowed: bool


async def _device(request: Request, ctx: TenantContext, device_id: UUID) -> None:
    device = await (await bridge(request)).owned(ctx, device_id)
    if device is None:
        raise MantleError(ErrorCode.NOT_FOUND, "Device unavailable", status_code=404)
    if not device.online:
        raise _offline()
    if FEATURE not in device.features:
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "Update the device client",
            status_code=409,
            details={"reason": "old_client"},
        )


def _offline() -> MantleError:
    return MantleError(ErrorCode.DEVICE_UNAVAILABLE, "The device is offline", status_code=503)


@router.get("/v1/devices/{device_id}/remote", openapi_extra={"x-mantle-idempotent": False})
async def remote_state(
    device_id: UUID, request: Request, principal: BrowserPrincipal
) -> RemoteState:
    """What can be opened on this device right now, and what stands in the way."""
    ctx = principal.tenant()
    await _device(request, ctx, device_id)
    sessions: _Bound = request.app.state.remote_calls
    try:
        answer = await sessions.call(ctx, device_id, "remote.status", {}, 20)
        kinds = answer.data.get("kinds") if isinstance(answer.data, dict) else None
        return RemoteState.model_validate(kinds)
    except Away:
        raise _offline() from None
    except ValueError:
        raise MantleError(
            ErrorCode.DEVICE_UNAVAILABLE, "Invalid reply from the device", status_code=502
        ) from None


@router.post("/v1/devices/{device_id}/remote/consent", openapi_extra={"x-mantle-idempotent": False})
async def remote_consent(
    device_id: UUID, request: Request, principal: BrowserPrincipal
) -> RemoteConsent:
    """Show a question on the device's screen: may its desktop be used from Mantle?"""
    ctx = principal.tenant()
    await _device(request, ctx, device_id)
    await require_step_up(request, principal)
    sessions: _Bound = request.app.state.remote_calls
    try:
        answer = await sessions.call(ctx, device_id, "remote.ask", {"kind": "desktop"}, 75)
    except Away:
        raise _offline() from None
    if not answer.ok:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "The device cannot be asked now", status_code=409
        )
    return RemoteConsent(
        allowed=isinstance(answer.data, dict) and answer.data.get("allowed") is True
    )


@router.post(
    "/v1/devices/{device_id}/remote-sessions",
    status_code=201,
    openapi_extra={"x-mantle-idempotent": False},
)
async def remote_start(
    device_id: UUID, body: RemoteStart, request: Request, principal: BrowserPrincipal
) -> RemoteStarted:
    """Open a session. It ends unless a page connects to it within a minute."""
    ctx = principal.tenant()
    await _device(request, ctx, device_id)
    await require_step_up(request, principal)
    options: dict[str, JsonValue] = (
        {"cols": body.cols, "rows": body.rows}
        if body.kind == "terminal"
        else {"w": body.width, "h": body.height}
    )
    if body.kind == "browser" and body.url:
        options["url"] = body.url
    sessions: RemoteSessions = request.app.state.remote_sessions
    try:
        session = await sessions.open(ctx, device_id, body.kind, options)
    except Away:
        raise _offline() from None
    return RemoteStarted(
        id=session.id,
        expires_at=session.started + LONGEST,
        idle_seconds=int(IDLE.total_seconds()),
    )


class _Socket:
    def __init__(self, socket: WebSocket) -> None:
        self._socket = socket

    async def receive(self) -> str:
        try:
            return await self._socket.receive_text()
        except (WebSocketDisconnect, KeyError, RuntimeError):
            raise Gone from None

    async def send(self, text: str) -> None:
        try:
            await self._socket.send_text(text)
        except (WebSocketDisconnect, RuntimeError):
            raise Gone from None


@router.websocket("/v1/remote-sessions/{session_id}")
async def remote_socket(session_id: UUID, websocket: WebSocket) -> None:
    principal, _ = await socket_principal(websocket)
    # Accept first: a page cannot tell one refused handshake from another.
    await websocket.accept()
    if principal is None or principal.kind is not PrincipalKind.SESSION:
        await websocket.close(CLOSE_UNAUTHENTICATED)
        return
    sessions: RemoteSessions = websocket.app.state.remote_sessions
    session = sessions.find(principal.user_id, session_id)
    if session is None:
        await websocket.close(CLOSE_ENDED)
        return
    user, valid = principal.user_id, True

    async def signed_in() -> bool:
        nonlocal valid
        now = (await socket_principal(websocket))[0]
        valid = now is not None and now.user_id == user
        return valid

    await sessions.serve(session, _Socket(websocket), signed_in)
    try:
        await websocket.close(1000 if valid else CLOSE_UNAUTHENTICATED)
    except (WebSocketDisconnect, RuntimeError):
        pass  # The page closed it first.


class _Bound:
    """Reach devices and the event log of the running application."""

    def __init__(self, app: FastAPI, clock: Clock, ids: IdSource) -> None:
        self._app = app
        self._clock = clock
        self._ids = ids

    def _request(self) -> Request:
        return Request({"type": "http", "app": self._app, "headers": [], "state": {}})

    async def call(
        self,
        ctx: TenantContext,
        device: UUID,
        op: str,
        args: dict[str, JsonValue],
        timeout_s: float,
    ) -> Answer:
        found = await bridge(self._request())
        try:
            result = await found.invoke(
                ctx, device, op, args, run_id=self._ids(), timeout_s=timeout_s
            )
        except DeviceOffline:
            raise Away from None
        return Answer(result.ok, result.data, result.error_code, result.error)

    async def record(self, session: RemoteSession, reason: Reason | None) -> None:
        database = await identity_database(self._request())
        user = session.ctx.user_id
        payload: dict[str, JsonValue] = {
            "user_id": str(user),
            "device_id": str(session.device_id),
            "remote_id": str(session.id),
            "kind": session.kind,
        }
        if reason is not None:
            payload["reason"] = reason
        await PostgresEventLog(database, self._clock).append(
            session.ctx,
            EventDraft(
                owner=Owner("user", user),
                actor=EventActor("user", user, "session"),
                type="device.remote_started" if reason is None else "device.remote_ended",
                payload=payload,
            ),
        )


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    calls = _Bound(app, clock, ids)
    app.state.remote_calls = calls
    app.state.remote_sessions = RemoteSessions(calls.call, calls.record, clock, ids)
    app.include_router(router)
