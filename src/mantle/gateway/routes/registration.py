"""Public registration routes for opt-in M1 identity features."""

from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr

from mantle.auth.mail import Mailer
from mantle.auth.passwords import PasswordHasher
from mantle.auth.registration import (
    EmailProof,
    RegistrationConfig,
    RegistrationInput,
    RegistrationResult,
    RegistrationService,
    VisualProof,
)
from mantle.auth.slider import BROWSER_COOKIE, SliderService, TracePoint, browser_binding
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import MantleSecrets
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.auth import PostgresAuthStore, PostgresRegistrationStore
from mantle.substrate.auth_protocol import UserStatus
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork

from ..idempotency import IdempotentRequest, WriteResponse
from ..readiness import DatabaseProvider

router = APIRouter(prefix="/v1/auth", tags=["auth"])
_PUBLIC = {"x-mantle-public": True}
_STORAGE_UNAVAILABLE = {"model": ErrorEnvelope, "description": "Registration storage unavailable"}
_INVALID_INPUT = {"model": ErrorEnvelope, "description": "Invalid request"}


class PointerSample(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    x: float
    t_ms: float


class VisualAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    challenge_id: UUID
    x: float
    trace: list[PointerSample] = Field(max_length=2048)


class EmailAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: UUID
    code: SecretStr = Field(max_length=64)
    proof: SecretStr = Field(max_length=256)


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(max_length=32)
    email: str = Field(max_length=254)
    password: SecretStr = Field(max_length=4096)
    invite_code: SecretStr | None = Field(default=None, max_length=512)
    slider: VisualAttempt | EmailAttempt | None = None

    def to_input(self) -> RegistrationInput:
        proof: VisualProof | EmailProof | None = None
        if isinstance(self.slider, VisualAttempt):
            proof = VisualProof(
                self.slider.challenge_id,
                self.slider.x,
                tuple(TracePoint(point.x, point.t_ms) for point in self.slider.trace),
            )
        elif isinstance(self.slider, EmailAttempt):
            proof = EmailProof(self.slider.challenge_id, self.slider.code, self.slider.proof)
        return RegistrationInput(self.username, self.email, self.password, self.invite_code, proof)


class RegisterReply(BaseModel):
    user_id: UUID
    status: UserStatus


class VerifyEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr


async def registration_service(request: Request) -> RegistrationService:
    state = request.app.state
    provider: DatabaseProvider = state.databases
    database = await provider.get()
    if database is None:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "Registration storage unavailable", status_code=503
        )
    clock: Clock = state.registration_clock
    ids: IdSource = state.registration_ids
    passwords: PasswordHasher = state.password_hasher
    mailer: Mailer | None = state.registration_mailer
    public_url: str | None = state.registration_public_url
    secrets: MantleSecrets = state.secrets
    slider = SliderService(PostgresAuthStore(database), clock, ids, secrets.token_hmac_key)
    return RegistrationService(
        PostgresRegistrationStore(database, PostgresEventLog(database, clock)),
        PostgresInstanceAdmin(database),
        passwords,
        slider,
        clock,
        ids,
        mailer=mailer,
        public_url=public_url,
    )


RegistrationDependency = Annotated[RegistrationService, Depends(registration_service)]


@router.get("/config", openapi_extra=_PUBLIC, responses={503: _STORAGE_UNAVAILABLE})
async def registration_config(
    response: Response, service: RegistrationDependency
) -> RegistrationConfig:
    response.headers["Cache-Control"] = "no-store"
    return await service.config()


@router.post(
    "/register",
    status_code=201,
    response_model=RegisterReply,
    openapi_extra={**_PUBLIC, "x-mantle-idempotent": True},
    responses={
        400: {"model": ErrorEnvelope, "description": "Challenge required or failed"},
        403: {"model": ErrorEnvelope, "description": "Registration is forbidden"},
        409: {"model": ErrorEnvelope, "description": "Account or request conflicts"},
        422: _INVALID_INPUT,
        503: _STORAGE_UNAVAILABLE,
    },
)
async def register(
    body: RegisterRequest,
    request: Request,
    service: RegistrationDependency,
    idem: IdempotentRequest,
) -> Response:
    binding = browser_binding(request.cookies.get(BROWSER_COOKIE))
    data = body.to_input()
    completed: RegistrationResult | None = None

    async def prepare(work: UnitOfWork | None) -> None:
        await service.prepare(data, binding, work=work)

    async def write(work: UnitOfWork | None) -> WriteResponse:
        nonlocal completed
        completed = await service.register_prepared(data, work=work)
        result = RegisterReply(user_id=completed.user_id, status=completed.status)
        return WriteResponse(201, result.model_dump(mode="json"))

    # The parsed request is used briefly for the keyed hash; SecretStr's redacted JSON dump
    # would make distinct credentials compare equal. Only the digest goes into the store.
    payload = cast(JsonValue, await request.json())
    response = await idem.execute(None, payload, write, prepare=prepare, browser_binding=binding)
    response.headers["Cache-Control"] = "no-store"
    if completed is not None and response.status_code == 201:
        await service.deliver_verification(completed)
    return response


@router.post(
    "/verify-email",
    status_code=204,
    openapi_extra={**_PUBLIC, "x-mantle-idempotent": False},
    responses={
        400: {"model": ErrorEnvelope, "description": "Unreadable request body"},
        404: {"model": ErrorEnvelope, "description": "Verification token unavailable"},
        422: _INVALID_INPUT,
        503: _STORAGE_UNAVAILABLE,
    },
)
async def verify_email(body: VerifyEmailRequest, service: RegistrationDependency) -> Response:
    await service.verify_email(body.token)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def install(
    app: FastAPI, *, clock: Clock, ids: IdSource, mailer: Mailer | None, public_url: str | None
) -> None:
    app.state.registration_clock = clock
    app.state.registration_ids = ids
    app.state.registration_mailer = mailer
    app.state.registration_public_url = public_url
    app.include_router(router)
