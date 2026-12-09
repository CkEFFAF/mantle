"""Second-factor enrollment and authentication endpoints."""

from typing import Annotated, Self

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from mantle.auth.credential_cipher import CredentialCipher
from mantle.auth.mfa import MfaService, PasskeySummary
from mantle.auth.sessions import CSRF_HEADER
from mantle.core.errors import ErrorEnvelope
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import MantleSecrets
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.admin_protocol import requires_mfa
from mantle.substrate.auth import PostgresAuthStore, PostgresMfaStore
from mantle.substrate.events import PostgresEventLog

from ..authentication import AuthenticatedBrowser, identity_database, set_session_cookie

router = APIRouter(prefix="/v1", tags=["auth"])
_WRITE = {"x-mantle-idempotent": False}
_RECENT = {**_WRITE, "x-mantle-step-up": True}
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorEnvelope, "description": "Unreadable request body"},
    401: {"model": ErrorEnvelope, "description": "Authentication or recent confirmation required"},
    403: {
        "model": ErrorEnvelope,
        "description": "Verification or account policy denied the request",
    },
    422: {"model": ErrorEnvelope, "description": "Invalid request"},
    503: {"model": ErrorEnvelope, "description": "Authentication storage unavailable"},
}
_RATE = {
    "model": ErrorEnvelope,
    "description": "Verification rate limit reached",
    "headers": {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}},
}
_NOT_FOUND = {"model": ErrorEnvelope, "description": "TOTP enrollment unavailable"}


class LoginFactorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: SecretStr | None = Field(default=None, min_length=1, max_length=64)
    recovery_code: SecretStr | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def exactly_one_code(self) -> Self:
        if (self.code is None) == (self.recovery_code is None):
            raise ValueError("Provide one verification code")
        return self

    def value(self) -> str:
        selected = self.code if self.code is not None else self.recovery_code
        assert selected is not None
        return selected.get_secret_value()


class TotpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: SecretStr = Field(min_length=6, max_length=6)


class FactorLoginReply(BaseModel):
    csrf_token: str


class TotpEnrollmentReply(BaseModel):
    secret: str
    otpauth_uri: str


class RecoveryCodesReply(BaseModel):
    recovery_codes: tuple[str, ...]


class TotpConfirmationReply(RecoveryCodesReply):
    csrf_token: str


class MfaMethodsReply(BaseModel):
    setup_required: bool
    totp_enabled: bool
    passkeys: tuple[PasskeySummary, ...]


async def mfa_service(request: Request) -> MfaService:
    database = await identity_database(request)
    state = request.app.state
    clock: Clock = state.mfa_clock
    ids: IdSource = state.mfa_ids
    secrets: MantleSecrets = state.secrets
    cipher: CredentialCipher = state.credential_cipher
    return MfaService(
        PostgresAuthStore(database),
        PostgresMfaStore(database, PostgresEventLog(database, clock)),
        cipher,
        secrets.token_hmac_key,
        clock,
        ids,
    )


MfaDependency = Annotated[MfaService, Depends(mfa_service)]


@router.get("/me/mfa", responses={401: _ERRORS[401], 503: _ERRORS[503]})
async def mfa_methods(
    request: Request, response: Response, identity: AuthenticatedBrowser, service: MfaDependency
) -> MfaMethodsReply:
    setup_required = False
    if not identity.mfa_enabled:
        admin = PostgresInstanceAdmin(await identity_database(request))
        policy = await admin.registration_policy()
        setup_required = requires_mfa(policy.mfa_required, is_admin=identity.is_admin)
    totp, passkeys = await service.methods(identity.session)
    response.headers["Cache-Control"] = "no-store"
    return MfaMethodsReply(setup_required=setup_required, totp_enabled=totp, passkeys=passkeys)


@router.post("/auth/mfa", openapi_extra=_WRITE, responses={**_ERRORS, 429: _RATE})
async def confirm_login_factor(
    body: LoginFactorRequest,
    request: Request,
    response: Response,
    identity: AuthenticatedBrowser,
    service: MfaDependency,
) -> FactorLoginReply:
    result = await service.complete_login(identity.session, body.value(), request.state.client_ip)
    set_session_cookie(response, result.token, result.record)
    return FactorLoginReply(csrf_token=result.csrf_token)


@router.post(
    "/me/totp",
    openapi_extra=_RECENT,
    responses={
        **_ERRORS,
        409: {"model": ErrorEnvelope, "description": "TOTP is already configured"},
    },
)
async def begin_totp(
    response: Response, identity: AuthenticatedBrowser, service: MfaDependency
) -> TotpEnrollmentReply:
    result = await service.begin_totp(identity.session)
    response.headers["Cache-Control"] = "no-store"
    return TotpEnrollmentReply(secret=result.secret, otpauth_uri=result.otpauth_uri)


@router.post(
    "/me/totp/confirm",
    openapi_extra=_RECENT,
    responses={**_ERRORS, 404: _NOT_FOUND, 429: _RATE},
)
async def confirm_totp(
    body: TotpRequest,
    request: Request,
    response: Response,
    identity: AuthenticatedBrowser,
    service: MfaDependency,
) -> TotpConfirmationReply:
    result = await service.confirm_totp(
        identity.session, body.code.get_secret_value(), request.state.client_ip
    )
    session = result.session
    set_session_cookie(response, session.token, session.record)
    return TotpConfirmationReply(
        recovery_codes=result.recovery_codes, csrf_token=session.csrf_token
    )


@router.delete(
    "/me/totp",
    status_code=204,
    openapi_extra=_RECENT,
    responses={
        **_ERRORS,
        404: _NOT_FOUND,
        204: {"headers": {CSRF_HEADER: {"schema": {"type": "string"}}}},
    },
)
async def disable_totp(identity: AuthenticatedBrowser, service: MfaDependency) -> Response:
    result = await service.disable_totp(identity.session)
    response = Response(status_code=204, headers={CSRF_HEADER: result.csrf_token})
    set_session_cookie(response, result.token, result.record)
    return response


@router.post("/me/recovery-codes", openapi_extra=_RECENT, responses=_ERRORS)
async def regenerate_recovery_codes(
    response: Response, identity: AuthenticatedBrowser, service: MfaDependency
) -> RecoveryCodesReply:
    codes = await service.regenerate_recovery_codes(identity.session)
    response.headers["Cache-Control"] = "no-store"
    return RecoveryCodesReply(recovery_codes=codes)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.mfa_clock = clock
    app.state.mfa_ids = ids
    app.include_router(router)
