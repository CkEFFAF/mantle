from http import HTTPStatus
from typing import Annotated

from fastapi import BackgroundTasks, Depends, Request, Response

from mantle.auth.sessions import (
    CSRF_HEADER,
    SESSION_COOKIE,
    SessionService,
    authentication_required,
    session_digest,
    stepped_session,
)
from mantle.core import context
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.principal import Principal
from mantle.core.protocol import Clock
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.auth import PostgresLoginStore
from mantle.substrate.auth_protocol import SESSION_TOUCH_INTERVAL, SessionIdentity, SessionRecord
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog

from .readiness import DatabaseProvider


async def identity_database(request: Request) -> Database:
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
    service = SessionService(store, PostgresInstanceAdmin(database), clock)
    csrf_values = request.headers.getlist(CSRF_HEADER)
    csrf = csrf_values[0] if len(csrf_values) == 1 else None
    now = clock.now()
    identity = await service.authenticate(
        token, csrf, method=request.method, path=request.url.path, now=now
    )
    if identity is None:
        return None
    session = identity.session
    if not session.mfa_pending and now - session.last_seen_at > SESSION_TOUCH_INTERVAL:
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


async def resolve_principal(authenticated: CookieSession) -> Principal | None:
    if authenticated is None:
        return None
    service, identity = authenticated
    return service.principal(identity)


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


async def require_step_up(request: Request, principal: CurrentPrincipal) -> Principal:
    clock: Clock = request.app.state.login_clock
    stepped_session(principal, clock.now())
    return principal


RecentPrincipal = Annotated[Principal, Depends(require_step_up)]
