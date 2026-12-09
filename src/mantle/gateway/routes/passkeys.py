"""Options and verification endpoints for browser passkeys."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mantle.auth.login import LoginRejected
from mantle.auth.mail import Mailer
from mantle.auth.passkeys import PasskeyOptions, PasskeyService, RelyingParty
from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE
from mantle.auth.slider import BROWSER_COOKIE, browser_binding, new_browser_cookie
from mantle.core.errors import ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import MantleSecrets
from mantle.substrate.auth import PostgresAuthStore, PostgresMfaStore
from mantle.substrate.events import PostgresEventLog

from ..authentication import AuthenticatedBrowser, identity_database, set_session_cookie
from ..middleware import error_json
from ..telemetry import Metrics
from .login import LoginReply
from .slider import set_browser_cookie

router = APIRouter(prefix="/v1", tags=["auth"])
_PUBLIC_WRITE = {"x-mantle-public": True, "x-mantle-idempotent": False}
_RECENT_WRITE = {"x-mantle-step-up": True, "x-mantle-idempotent": False}
_UNAVAILABLE = {"model": ErrorEnvelope, "description": "Passkey service unavailable"}
_UNAUTHENTICATED = {
    "model": ErrorEnvelope,
    "description": "Authentication or recent confirmation required",
}
_FORBIDDEN = {"model": ErrorEnvelope, "description": "CSRF or account policy denied the request"}
_INVALID: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorEnvelope, "description": "Unreadable request body"},
    422: {"model": ErrorEnvelope, "description": "Invalid WebAuthn response"},
}
_RATE = {
    "model": ErrorEnvelope,
    "description": "Passkey rate limit reached",
    "headers": {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}},
}

type _CredentialId = Annotated[
    str, StringConstraints(min_length=1, max_length=1364, pattern=r"^[A-Za-z0-9_-]+$")
]
type _ClientData = Annotated[
    str, StringConstraints(min_length=1, max_length=4096, pattern=r"^[A-Za-z0-9_-]+$")
]


class _PublicKeyCredential(BaseModel):
    id: _CredentialId
    raw_id: _CredentialId = Field(alias="rawId")
    type: Literal["public-key"]


class _RegistrationResponse(BaseModel):
    client_data: _ClientData = Field(alias="clientDataJSON")
    attestation_object: str = Field(
        alias="attestationObject", min_length=1, max_length=32768, pattern=r"^[A-Za-z0-9_-]+$"
    )


class _AssertionResponse(BaseModel):
    client_data: _ClientData = Field(alias="clientDataJSON")
    authenticator_data: _ClientData = Field(alias="authenticatorData")
    signature: _ClientData
    user_handle: _ClientData | None = Field(default=None, alias="userHandle")


class _RegistrationCredential(_PublicKeyCredential):
    response: _RegistrationResponse


class _AssertionCredential(_PublicKeyCredential):
    response: _AssertionResponse


class EnrollPasskeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: UUID
    credential: _RegistrationCredential
    label: str | None = Field(
        default=None, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    )


class PasskeyLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: UUID
    credential: _AssertionCredential


class EnrolledPasskeyReply(BaseModel):
    id: UUID
    csrf_token: str
    recovery_codes: tuple[str, ...] | None = None


async def passkey_service(request: Request) -> PasskeyService:
    database = await identity_database(request)
    state = request.app.state
    clock: Clock = state.login_clock
    ids: IdSource = state.login_ids
    secrets: MantleSecrets = state.secrets
    relying_party: RelyingParty | None = state.passkey_relying_party
    mailer: Mailer | None = state.login_mailer
    return PasskeyService(
        PostgresAuthStore(database),
        PostgresMfaStore(database, PostgresEventLog(database, clock)),
        relying_party,
        secrets.token_hmac_key,
        clock,
        ids,
        mailer=mailer,
    )


PasskeyDependency = Annotated[PasskeyService, Depends(passkey_service)]


@router.post(
    "/auth/passkey/options",
    openapi_extra=_PUBLIC_WRITE,
    responses={429: _RATE, 503: _UNAVAILABLE},
)
async def login_options(
    request: Request, response: Response, service: PasskeyDependency
) -> PasskeyOptions:
    browser_cookie = None
    binding = browser_binding(request.cookies.get(BROWSER_COOKIE))
    if binding is None:
        browser_cookie = new_browser_cookie()
        binding = browser_binding(browser_cookie)
        assert binding is not None
    result = await service.login_options(binding, request.state.client_ip)
    if browser_cookie is not None:
        set_browser_cookie(response, browser_cookie)
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post(
    "/auth/passkey/login",
    response_model=LoginReply,
    openapi_extra=_PUBLIC_WRITE,
    responses={**_INVALID, 401: _UNAUTHENTICATED, 429: _RATE, 503: _UNAVAILABLE},
)
async def passkey_login(
    body: PasskeyLoginRequest,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    service: PasskeyDependency,
) -> LoginReply | Response:
    metrics: Metrics = request.app.state.login_metrics
    try:
        result = await service.login(
            body.challenge_id,
            body.credential.model_dump(by_alias=True, exclude_none=True),
            browser_binding(request.cookies.get(BROWSER_COOKIE)),
            request.state.client_ip,
            request.headers.get("User-Agent"),
            request.cookies.get(SESSION_COOKIE),
        )
    except LoginRejected as error:
        metrics.logins.labels("failure").inc()
        if error.notice is not None:
            background.add_task(service.deliver, error.notice)
        rejected = error_json(
            error.code, error.message, error.status_code, request.state.request_id, error.details
        )
        rejected.headers["Cache-Control"] = "no-store"
        return rejected
    except MantleError as error:
        metrics.logins.labels("failure").inc()
        error.headers.setdefault("Cache-Control", "no-store")
        raise
    metrics.logins.labels("success").inc()
    set_session_cookie(response, result.session_token, result.session)
    if result.notice is not None:
        background.add_task(service.deliver, result.notice)
    return LoginReply(mfa_required=False, csrf_token=result.csrf_token)


@router.post(
    "/me/passkeys/options",
    openapi_extra=_RECENT_WRITE,
    responses={401: _UNAUTHENTICATED, 403: _FORBIDDEN, 429: _RATE, 503: _UNAVAILABLE},
)
async def enrollment_options(
    request: Request,
    response: Response,
    identity: AuthenticatedBrowser,
    service: PasskeyDependency,
) -> PasskeyOptions:
    options = await service.begin_enrollment(identity.session, request.state.client_ip)
    response.headers["Cache-Control"] = "no-store"
    return options


@router.post(
    "/me/passkeys",
    status_code=201,
    response_model_exclude_none=True,
    openapi_extra=_RECENT_WRITE,
    responses={
        **_INVALID,
        401: _UNAUTHENTICATED,
        403: _FORBIDDEN,
        409: {"model": ErrorEnvelope, "description": "Credential already exists"},
        429: _RATE,
        503: _UNAVAILABLE,
    },
)
async def enroll_passkey(
    body: EnrollPasskeyRequest,
    request: Request,
    response: Response,
    identity: AuthenticatedBrowser,
    service: PasskeyDependency,
) -> EnrolledPasskeyReply:
    result = await service.finish_enrollment(
        identity.session,
        body.challenge_id,
        body.credential.model_dump(by_alias=True),
        body.label,
        request.state.client_ip,
    )
    set_session_cookie(response, result.session.token, result.session.record)
    return EnrolledPasskeyReply(
        id=result.id, csrf_token=result.session.csrf_token, recovery_codes=result.recovery_codes
    )


@router.delete(
    "/me/passkeys/{passkey_id}",
    status_code=204,
    openapi_extra=_RECENT_WRITE,
    responses={
        204: {"headers": {CSRF_HEADER: {"schema": {"type": "string"}}}},
        401: _UNAUTHENTICATED,
        403: _FORBIDDEN,
        404: {"model": ErrorEnvelope, "description": "Passkey unavailable"},
        422: _INVALID[422],
        503: _UNAVAILABLE,
    },
)
async def remove_passkey(
    passkey_id: UUID, identity: AuthenticatedBrowser, service: PasskeyDependency
) -> Response:
    result = await service.remove(identity.session, passkey_id)
    response = Response(status_code=204, headers={CSRF_HEADER: result.csrf_token})
    set_session_cookie(response, result.token, result.record)
    return response


def install(app: FastAPI, *, public_url: str | None) -> None:
    app.state.passkey_relying_party = RelyingParty.from_public_url(public_url)
    app.include_router(router)
