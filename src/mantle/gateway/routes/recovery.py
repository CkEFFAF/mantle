"""Public password reset and recent-session credential changes."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from mantle.auth.credential_cipher import CredentialCipher
from mantle.auth.mail import Mailer
from mantle.auth.passwords import PasswordHasher
from mantle.auth.recovery import RecoveryService
from mantle.auth.second_factor import SecondFactors
from mantle.auth.slider import BROWSER_COOKIE, SliderService, browser_binding
from mantle.core.errors import ErrorEnvelope
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import MantleSecrets
from mantle.substrate.auth import PostgresAuthStore, PostgresRecoveryStore
from mantle.substrate.events import PostgresEventLog

from ..authentication import CurrentPrincipal, identity_database
from .slider import EmailAttempt, VisualAttempt

router = APIRouter(prefix="/v1", tags=["auth"])
_PUBLIC = {"x-mantle-public": True, "x-mantle-idempotent": False}
_RECENT = {"x-mantle-step-up": True, "x-mantle-idempotent": False}
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorEnvelope, "description": "Unreadable request body or challenge rejected"},
    422: {"model": ErrorEnvelope, "description": "Invalid request"},
    503: {"model": ErrorEnvelope, "description": "Recovery dependency unavailable"},
}
_RATE_LIMITED = {
    "model": ErrorEnvelope,
    "description": "Recovery rate limit reached",
    "headers": {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}},
}
_STEP_UP = {"model": ErrorEnvelope, "description": "Authentication or recent confirmation required"}
_CSRF = {"model": ErrorEnvelope, "description": "CSRF verification failed"}


class RequestReset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    slider: VisualAttempt | EmailAttempt | None = None


class ConfirmReset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr
    password: SecretStr = Field(max_length=4096)
    code: SecretStr | None = Field(default=None, max_length=64)


class ChangePassword(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current: SecretStr = Field(max_length=4096)
    new: SecretStr = Field(max_length=4096)


class ChangeEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)


async def recovery_service(request: Request) -> RecoveryService:
    database = await identity_database(request)
    state = request.app.state
    clock: Clock = state.recovery_clock
    ids: IdSource = state.recovery_ids
    passwords: PasswordHasher = state.password_hasher
    mailer: Mailer | None = state.recovery_mailer
    public_url: str | None = state.recovery_public_url
    cipher: CredentialCipher = state.credential_cipher
    secrets: MantleSecrets = state.secrets
    auth = PostgresAuthStore(database)
    return RecoveryService(
        auth,
        PostgresRecoveryStore(database, PostgresEventLog(database, clock)),
        passwords,
        SecondFactors(auth, cipher, secrets.token_hmac_key),
        SliderService(auth, clock, ids, secrets.token_hmac_key),
        clock,
        ids,
        secrets.token_hmac_key,
        mailer=mailer,
        public_url=public_url,
    )


RecoveryDependency = Annotated[RecoveryService, Depends(recovery_service)]


@router.post(
    "/auth/password-reset",
    status_code=202,
    response_class=Response,
    openapi_extra=_PUBLIC,
    responses={**_ERRORS, 429: _RATE_LIMITED},
)
async def request_reset(
    body: RequestReset, request: Request, background: BackgroundTasks, service: RecoveryDependency
) -> Response:
    proof = body.slider.to_proof() if body.slider is not None else None
    email = await service.prepare_reset(
        body.email,
        proof,
        browser_binding(request.cookies.get(BROWSER_COOKIE)),
        request.state.client_ip,
    )
    background.add_task(service.deliver_reset, email)
    return Response(status_code=202, headers={"Cache-Control": "no-store"})


@router.post(
    "/auth/password-reset/confirm",
    status_code=204,
    openapi_extra=_PUBLIC,
    responses={
        **_ERRORS,
        401: {"model": ErrorEnvelope, "description": "Second factor required"},
        404: {"model": ErrorEnvelope, "description": "Recovery token unavailable"},
        429: _RATE_LIMITED,
    },
)
async def confirm_reset(
    body: ConfirmReset, request: Request, service: RecoveryDependency
) -> Response:
    await service.reset_password(body.token, body.password, body.code, request.state.client_ip)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post(
    "/me/password",
    status_code=204,
    openapi_extra=_RECENT,
    responses={**_ERRORS, 401: _STEP_UP, 403: _CSRF},
)
async def change_password(
    body: ChangePassword, principal: CurrentPrincipal, service: RecoveryDependency
) -> Response:
    await service.change_password(principal, body.current, body.new)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post(
    "/me/email",
    status_code=202,
    response_class=Response,
    openapi_extra=_RECENT,
    responses={
        **_ERRORS,
        401: _STEP_UP,
        403: _CSRF,
        409: {"model": ErrorEnvelope, "description": "Email address is already registered"},
    },
)
async def change_email(
    body: ChangeEmail,
    principal: CurrentPrincipal,
    background: BackgroundTasks,
    service: RecoveryDependency,
) -> Response:
    notice = await service.begin_email_change(principal, body.email)
    background.add_task(service.deliver, notice)
    return Response(status_code=202, headers={"Cache-Control": "no-store"})


def install(
    app: FastAPI, *, clock: Clock, ids: IdSource, mailer: Mailer | None, public_url: str | None
) -> None:
    app.state.recovery_clock = clock
    app.state.recovery_ids = ids
    app.state.recovery_mailer = mailer
    app.state.recovery_public_url = public_url
    app.include_router(router)
