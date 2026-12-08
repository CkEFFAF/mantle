"""Password login and session status HTTP endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from mantle.auth.login import LoginBurstLimiter, LoginInput, LoginRejected, LoginService
from mantle.auth.mail import Mailer
from mantle.auth.passwords import PasswordHasher
from mantle.auth.sessions import SESSION_COOKIE, authentication_required
from mantle.auth.slider import BROWSER_COOKIE, SliderService, browser_binding, new_browser_cookie
from mantle.core.errors import ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import MantleSecrets
from mantle.substrate.auth import PostgresAuthStore, PostgresLoginStore
from mantle.substrate.events import PostgresEventLog

from ..authentication import CookieSession, identity_database
from ..middleware import error_json
from ..telemetry import Metrics
from .slider import EmailAttempt, VisualAttempt, set_browser_cookie

router = APIRouter(prefix="/v1/auth", tags=["auth"])
_STORAGE_UNAVAILABLE = {"model": ErrorEnvelope, "description": "Authentication storage unavailable"}
_UNAUTHENTICATED = {
    "model": ErrorEnvelope,
    "description": "Authentication required or unsuccessful",
}


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    login: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(max_length=4096)
    slider: VisualAttempt | EmailAttempt | None = None


class LoginReply(BaseModel):
    mfa_required: bool
    csrf_token: str


class SessionReply(BaseModel):
    user_id: UUID
    mfa_pending: bool
    csrf_token: str


async def login_service(request: Request) -> LoginService:
    database = await identity_database(request)
    state = request.app.state
    clock: Clock = state.login_clock
    ids: IdSource = state.login_ids
    passwords: PasswordHasher = state.password_hasher
    secrets: MantleSecrets = state.secrets
    app_mailer: Mailer | None = state.login_mailer
    burst_limiter: LoginBurstLimiter = state.login_burst_limiter
    slider = SliderService(PostgresAuthStore(database), clock, ids, secrets.token_hmac_key)
    return LoginService(
        PostgresLoginStore(database, PostgresEventLog(database, clock)),
        passwords,
        slider,
        clock,
        ids,
        secrets.token_hmac_key,
        burst_limiter,
        mailer=app_mailer,
    )


LoginDependency = Annotated[LoginService, Depends(login_service)]


@router.post(
    "/login",
    response_model=LoginReply,
    openapi_extra={"x-mantle-public": True, "x-mantle-idempotent": False},
    responses={
        400: {"model": ErrorEnvelope, "description": "Unreadable request or challenge rejected"},
        401: _UNAUTHENTICATED,
        403: {"model": ErrorEnvelope, "description": "Account is not active"},
        422: {"model": ErrorEnvelope, "description": "Invalid request"},
        423: {"model": ErrorEnvelope, "description": "Account is temporarily locked"},
        429: {
            "model": ErrorEnvelope,
            "description": "Login rate limit reached",
            "headers": {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}},
        },
        503: _STORAGE_UNAVAILABLE,
    },
)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    service: LoginDependency,
) -> LoginReply | Response:
    binding = browser_binding(request.cookies.get(BROWSER_COOKIE))
    new_cookie = None
    if binding is None and body.slider is None:
        new_cookie = new_browser_cookie()
        binding = browser_binding(new_cookie)
    slider = body.slider.to_proof() if body.slider is not None else None
    metrics: Metrics = request.app.state.login_metrics
    try:
        result = await service.login(
            LoginInput(body.login, body.password, slider),
            binding,
            request.state.client_ip,
            request.headers.get("User-Agent"),
            previous_token=request.cookies.get(SESSION_COOKIE),
        )
    except LoginRejected as error:
        metrics.logins.labels("failure").inc()
        metrics.lockouts.inc()
        if error.notice is not None:
            background.add_task(service.deliver, error.notice)
        rejected = error_json(
            error.code, error.message, error.status_code, request.state.request_id, error.details
        )
        rejected.headers.update(error.headers)
        rejected.headers["Cache-Control"] = "no-store"
        return rejected
    except MantleError as error:
        metrics.logins.labels("failure").inc()
        error.headers.setdefault("Cache-Control", "no-store")
        raise
    metrics.logins.labels("success").inc()
    if new_cookie is not None:
        set_browser_cookie(response, new_cookie)
    duration = result.session.absolute_expires_at - result.session.created_at
    response.set_cookie(
        SESSION_COOKIE,
        result.session_token,
        max_age=int(duration.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    if result.notice is not None:
        background.add_task(service.deliver, result.notice)
    return LoginReply(mfa_required=result.session.mfa_pending, csrf_token=result.csrf_token)


@router.get("/session", responses={401: _UNAUTHENTICATED, 503: _STORAGE_UNAVAILABLE})
async def session_status(response: Response, authenticated: CookieSession) -> SessionReply:
    if authenticated is None:
        raise authentication_required()
    service, identity = authenticated
    status = await service.refresh_csrf(identity)
    response.headers["Cache-Control"] = "no-store"
    return SessionReply(
        user_id=status.user_id, mfa_pending=status.mfa_pending, csrf_token=status.csrf_token
    )


def install(
    app: FastAPI, *, clock: Clock, ids: IdSource, mailer: Mailer | None, metrics: Metrics
) -> None:
    app.state.login_clock = clock
    app.state.login_ids = ids
    app.state.login_mailer = mailer
    app.state.login_burst_limiter = LoginBurstLimiter()
    app.state.login_metrics = metrics
    app.include_router(router)
