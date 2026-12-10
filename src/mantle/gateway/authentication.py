from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, Request, Response, WebSocket
from starlette.requests import HTTPConnection

from mantle.auth.management import administrator
from mantle.auth.memberships import MembershipResolver
from mantle.auth.sessions import (
    CSRF_HEADER,
    SESSION_COOKIE,
    SessionService,
    authentication_required,
    browser_session_id,
    session_digest,
    stepped_session,
)
from mantle.auth.tokens import TokenService
from mantle.core import context
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import MantleSecrets
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.auth import PostgresLoginStore, PostgresTokenStore
from mantle.substrate.auth_protocol import SESSION_TOUCH_INTERVAL, SessionIdentity, SessionRecord
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.groups import PostgresGroupStore

from .readiness import DatabaseProvider


async def identity_database(request: HTTPConnection) -> Database:
    provider: DatabaseProvider = request.app.state.databases
    database = await provider.get()
    if database is None:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "Authentication storage unavailable", status_code=503
        )
    return database


async def cookie_session(
    request: Request, background: BackgroundTasks
) -> tuple[SessionService, SessionIdentity] | None:
    clock: Clock | None = getattr(request.app.state, "login_clock", None)
    if clock is None or request.headers.getlist("Authorization"):
        return None
    token = request.cookies.get(SESSION_COOKIE)
    if session_digest(token) is None:
        return None
    database = await identity_database(request)
    store = PostgresLoginStore(database, PostgresEventLog(database, clock))
    secrets: MantleSecrets = request.app.state.secrets
    service = SessionService(store, PostgresInstanceAdmin(database), secrets.token_hmac_key)
    csrf_values = request.headers.getlist(CSRF_HEADER)
    csrf = csrf_values[0] if len(csrf_values) == 1 else None
    now = clock.now()
    identity = await service.authenticate(
        token, csrf, method=request.method, path=request.url.path, now=now
    )
    if identity is None:
        return None
    session = identity.session
    if (
        request.url.path != "/v1/auth/session"
        and not session.mfa_pending
        and now - session.last_seen_at > SESSION_TOUCH_INTERVAL
    ):
        background.add_task(service.touch, session.id, now)
    return service, identity


CookieSession = Annotated[tuple[SessionService, SessionIdentity] | None, Depends(cookie_session)]


async def authenticated_browser(identity: CookieSession) -> SessionIdentity:
    if identity is None:
        raise authentication_required()
    return identity[1]


AuthenticatedBrowser = Annotated[SessionIdentity, Depends(authenticated_browser)]


def set_session_cookie(response: Response, token: str, session: SessionRecord) -> None:
    duration = session.absolute_expires_at - session.created_at
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(duration.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"


async def token_service(request: HTTPConnection) -> TokenService:
    database = await identity_database(request)
    clock: Clock = request.app.state.login_clock
    ids: IdSource = request.app.state.login_ids
    secrets: MantleSecrets = request.app.state.secrets
    return TokenService(
        PostgresTokenStore(database, PostgresEventLog(database, clock)),
        secrets.token_hmac_key,
        clock,
        ids,
    )


TokenDependency = Annotated[TokenService, Depends(token_service)]


async def resolve_principal(
    request: Request, background: BackgroundTasks, authenticated: CookieSession
) -> Principal | None:
    principal = await _authenticate(request, background, authenticated)
    resolver: MembershipResolver | None = getattr(request.app.state, "memberships", None)
    if principal is None or resolver is None:
        return principal
    database = await identity_database(request)
    clock: Clock = request.app.state.login_clock
    groups = PostgresGroupStore(database, PostgresEventLog(database, clock))
    return await resolver.attach(principal, groups.memberships)


async def _authenticate(
    request: Request, background: BackgroundTasks, authenticated: CookieSession
) -> Principal | None:
    authorization = request.headers.getlist("Authorization")
    if authorization:
        if len(authorization) != 1 or not hasattr(request.app.state, "login_clock"):
            return None
        parts = authorization[0].split()
        if (
            len(parts) != 2
            or parts[0].casefold() != "bearer"
            or not parts[1].startswith("mtl_pat_")
        ):
            return None
        service = await token_service(request)
        verified = await service.authenticate_bearer(parts[1])
        if verified is None:
            return None
        if verified.touch:
            background.add_task(service.touch, verified)
        return verified.principal
    if authenticated is None:
        return None
    session_service, identity = authenticated
    return session_service.principal(identity)


async def current_principal(
    principal: Annotated[Principal | None, Depends(resolve_principal)],
) -> Principal:
    if principal is None:
        raise MantleError(
            ErrorCode.UNAUTHENTICATED,
            "Authentication required",
            status_code=HTTPStatus.UNAUTHORIZED,
        )
    context.user_id.set(str(principal.user_id))
    context.device_id.set(str(principal.device_id) if principal.device_id is not None else None)
    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


async def require_browser(principal: CurrentPrincipal) -> Principal:
    browser_session_id(principal)
    return principal


BrowserPrincipal = Annotated[Principal, Depends(require_browser)]


def require_grant(
    operation: GrantOperation, scope_param: str | None = None
) -> Callable[[Request, Principal], Awaitable[Principal]]:
    """Authorize an operation on a path scope or, by default, the caller's own root."""

    async def check(request: Request, principal: CurrentPrincipal) -> Principal:
        if scope_param is None and principal.kind is PrincipalKind.SESSION:
            return principal
        scope = (
            f"user:{principal.user_id}"
            if scope_param is None
            else request.path_params.get(scope_param)
        )
        if not isinstance(scope, str):
            raise MantleError(ErrorCode.NOT_FOUND, "Scope was not found", status_code=404)
        service = await token_service(request)
        await service.require_grant(principal, operation, scope)
        return principal

    return check


async def authorize_scope(
    request: Request,
    principal: Principal,
    operation: GrantOperation,
    scope: str,
    *,
    qualifier: str | None = None,
    include_descendants: bool = False,
) -> None:
    """Check a token grant (or a session's visible roots) for a scope taken from a body or query."""
    service = await token_service(request)
    await service.require_grant(
        principal, operation, scope, qualifier=qualifier, include_descendants=include_descendants
    )


async def require_step_up(request: Request, principal: CurrentPrincipal) -> Principal:
    clock: Clock = request.app.state.login_clock
    stepped_session(principal, clock.now())
    return principal


RecentPrincipal = Annotated[Principal, Depends(require_step_up)]


async def require_admin(principal: CurrentPrincipal) -> Principal:
    return administrator(principal)


AdminPrincipal = Annotated[Principal, Depends(require_admin)]


async def require_recent_admin(request: Request, principal: AdminPrincipal) -> Principal:
    clock: Clock = request.app.state.login_clock
    stepped_session(principal, clock.now())
    return principal


RecentAdmin = Annotated[Principal, Depends(require_recent_admin)]


async def socket_principal(websocket: WebSocket) -> tuple[Principal | None, str | None]:
    """Authenticate a WebSocket by session cookie or by a ``bearer.<token>`` subprotocol.

    Returns the principal (with current group memberships) and the subprotocol to accept.
    Cookie sessions must come from the instance origin, so another site cannot open a
    socket with the user's cookie.
    """
    app: FastAPI = websocket.app
    clock: Clock | None = getattr(app.state, "login_clock", None)
    if clock is None:
        return None, None
    database = await identity_database(websocket)
    offered = [
        item.strip() for item in websocket.headers.get("sec-websocket-protocol", "").split(",")
    ]
    bearer = [item.removeprefix("bearer.") for item in offered if item.startswith("bearer.")]
    principal: Principal | None = None
    subprotocol: str | None = None
    if bearer:
        if len(bearer) != 1 or "mantle.v1" not in offered:
            return None, None
        service = await token_service(websocket)
        verified = await service.authenticate_bearer(bearer[0])
        principal = None if verified is None else verified.principal
        subprotocol = "mantle.v1"
    else:
        public_url = getattr(app.state, "public_origin", None)
        if public_url is None or websocket.headers.get("origin") != public_url:
            return None, None
        token = websocket.cookies.get(SESSION_COOKIE)
        if session_digest(token) is None:
            return None, None
        store = PostgresLoginStore(database, PostgresEventLog(database, clock))
        secrets: MantleSecrets = app.state.secrets
        sessions = SessionService(store, PostgresInstanceAdmin(database), secrets.token_hmac_key)
        try:
            identity = await sessions.authenticate(
                token, None, method="GET", path="/v1/ws", now=clock.now()
            )
        except MantleError:
            identity = None
        principal = None if identity is None else sessions.principal(identity)
        subprotocol = "mantle.v1" if "mantle.v1" in offered else None
    if principal is None:
        return None, None
    resolver: MembershipResolver | None = getattr(app.state, "memberships", None)
    if resolver is not None:
        groups = PostgresGroupStore(database, PostgresEventLog(database, clock))
        principal = await resolver.attach(principal, groups.memberships)
    return principal, subprotocol
