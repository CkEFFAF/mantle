"""Public issuance routes for browser-bound identity challenges."""

from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from mantle.auth.slider import (
    BROWSER_COOKIE,
    BROWSER_MAX_AGE,
    EmailChallenge,
    EmailProof,
    SliderChallenge,
    SliderCodeMailer,
    SliderService,
    TracePoint,
    VisualProof,
    browser_binding,
    new_browser_cookie,
)
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import MantleSecrets
from mantle.substrate.auth import PostgresAuthStore

from ..readiness import DatabaseProvider

router = APIRouter(prefix="/v1/auth", tags=["auth"])


class PointerSample(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    x: float
    t_ms: float


class VisualAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    challenge_id: UUID
    x: float
    trace: list[PointerSample] = Field(max_length=2048)

    def to_proof(self) -> VisualProof:
        return VisualProof(
            self.challenge_id,
            self.x,
            tuple(TracePoint(point.x, point.t_ms) for point in self.trace),
        )


class EmailAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: UUID
    code: SecretStr = Field(max_length=64)
    proof: SecretStr = Field(max_length=256)

    def to_proof(self) -> EmailProof:
        return EmailProof(self.challenge_id, self.code, self.proof)


def set_browser_cookie(response: Response, cookie: str) -> None:
    response.set_cookie(
        BROWSER_COOKIE,
        cookie,
        max_age=BROWSER_MAX_AGE,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


class EmailFallbackRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


async def slider_service(request: Request) -> SliderService:
    databases: DatabaseProvider = request.app.state.databases
    database = await databases.get()
    if database is None:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE,
            "Challenge storage unavailable",
            status_code=HTTPStatus.SERVICE_UNAVAILABLE,
        )
    clock: Clock = request.app.state.slider_clock
    ids: IdSource = request.app.state.slider_ids
    secrets_: MantleSecrets = request.app.state.secrets
    mailer: SliderCodeMailer | None = request.app.state.slider_mailer
    return SliderService(PostgresAuthStore(database), clock, ids, secrets_.token_hmac_key, mailer)


@router.post("/slider", status_code=201, openapi_extra={"x-mantle-public": True})
async def issue_slider(
    request: Request, response: Response, service: Annotated[SliderService, Depends(slider_service)]
) -> SliderChallenge:
    cookie = request.cookies.get(BROWSER_COOKIE)
    binding = browser_binding(cookie)
    if binding is None:
        cookie = new_browser_cookie()
        binding = browser_binding(cookie)
        assert binding is not None
        set_browser_cookie(response, cookie)
    response.headers["Cache-Control"] = "no-store"
    return await service.issue(binding, request.state.client_ip)


@router.post(
    "/slider/{challenge_id}/email-fallback",
    status_code=202,
    openapi_extra={"x-mantle-public": True},
)
async def issue_email_fallback(
    challenge_id: UUID,
    body: EmailFallbackRequest,
    request: Request,
    response: Response,
    service: Annotated[SliderService, Depends(slider_service)],
) -> EmailChallenge:
    binding = browser_binding(request.cookies.get(BROWSER_COOKIE))
    if binding is None:
        raise MantleError(ErrorCode.SLIDER_FAILED, "Challenge verification failed", status_code=400)
    response.headers["Cache-Control"] = "no-store"
    return await service.issue_email(challenge_id, binding, body.email)


def install(app: FastAPI, *, clock: Clock, ids: IdSource, mailer: SliderCodeMailer | None) -> None:
    app.state.slider_clock = clock
    app.state.slider_ids = ids
    app.state.slider_mailer = mailer
    app.include_router(router)
