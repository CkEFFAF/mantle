"""Require a fresh credential and rotate the authenticated browser session."""

from typing import Annotated, Self

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from mantle.auth.credential_cipher import CredentialCipher
from mantle.auth.passwords import PasswordHasher
from mantle.auth.second_factor import SecondFactors
from mantle.auth.sessions import CSRF_HEADER
from mantle.auth.step_up import StepUpService
from mantle.core.errors import ErrorEnvelope
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import MantleSecrets
from mantle.substrate.auth import PostgresAuthStore, PostgresMfaStore
from mantle.substrate.events import PostgresEventLog

from ..authentication import AuthenticatedBrowser, identity_database, set_session_cookie

router = APIRouter(prefix="/v1/auth", tags=["auth"])


class StepUpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    code: SecretStr | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def exactly_one_proof(self) -> Self:
        if (self.password is None) == (self.code is None):
            raise ValueError("Provide one credential")
        return self


async def step_up_service(request: Request) -> StepUpService:
    database = await identity_database(request)
    state = request.app.state
    clock: Clock = state.login_clock
    ids: IdSource = state.login_ids
    secrets: MantleSecrets = state.secrets
    cipher: CredentialCipher = state.credential_cipher
    passwords: PasswordHasher = state.password_hasher
    auth = PostgresAuthStore(database)
    return StepUpService(
        auth,
        PostgresMfaStore(database, PostgresEventLog(database, clock)),
        passwords,
        SecondFactors(auth, cipher, secrets.token_hmac_key),
        secrets.token_hmac_key,
        clock,
        ids,
    )


StepUpDependency = Annotated[StepUpService, Depends(step_up_service)]


@router.post(
    "/step-up",
    status_code=204,
    openapi_extra={"x-mantle-idempotent": False},
    responses={
        204: {"headers": {CSRF_HEADER: {"schema": {"type": "string"}}}},
        400: {"model": ErrorEnvelope, "description": "Unreadable request body"},
        401: {"model": ErrorEnvelope, "description": "Authentication or second factor required"},
        403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
        422: {"model": ErrorEnvelope, "description": "Invalid request"},
        429: {
            "model": ErrorEnvelope,
            "description": "Confirmation rate limit reached",
            "headers": {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}},
        },
        503: {"model": ErrorEnvelope, "description": "Authentication dependency unavailable"},
    },
)
async def step_up(
    body: StepUpRequest, request: Request, identity: AuthenticatedBrowser, service: StepUpDependency
) -> Response:
    result = await service.confirm(
        identity.session, body.password, body.code, request.state.client_ip
    )
    response = Response(status_code=204, headers={CSRF_HEADER: result.csrf_token})
    set_session_cookie(response, result.token, result.record)
    return response


def install(app: FastAPI) -> None:
    app.include_router(router)
