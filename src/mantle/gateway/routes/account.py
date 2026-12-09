"""Current account and browser session routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.auth.account import AccountService, AccountSession
from mantle.auth.sessions import SESSION_COOKIE
from mantle.core.errors import ErrorEnvelope
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock
from mantle.substrate.auth import PostgresAccountStore
from mantle.substrate.auth_protocol import AccountProfile, ProfileChanges
from mantle.substrate.events import PostgresEventLog

from ..authentication import BrowserPrincipal, CookieSession, identity_database, require_grant

router = APIRouter(prefix="/v1", tags=["account"])
_WRITE = {"x-mantle-idempotent": False}
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or second factor required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    503: {"model": ErrorEnvelope, "description": "Authentication storage unavailable"},
}
_INVALID = {"model": ErrorEnvelope, "description": "Invalid request"}


class UpdateProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locale: str | None = Field(
        default=None, max_length=63, pattern=r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$"
    )
    time_zone: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_+/-]+$")

    def changes(self) -> ProfileChanges:
        changes: ProfileChanges = {}
        if "locale" in self.model_fields_set:
            changes["locale"] = self.locale
        if "time_zone" in self.model_fields_set:
            changes["time_zone"] = self.time_zone
        return changes


async def account_service(request: Request) -> AccountService:
    database = await identity_database(request)
    clock: Clock = request.app.state.login_clock
    return AccountService(PostgresAccountStore(database, PostgresEventLog(database, clock)), clock)


AccountDependency = Annotated[AccountService, Depends(account_service)]
ProfilePrincipal = Annotated[Principal, Depends(require_grant(GrantOperation.ACCOUNT_READ))]


def _no_content(*, clear_session: bool = False) -> Response:
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    if clear_session:
        response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response


@router.get(
    "/me",
    openapi_extra={"x-mantle-grant": GrantOperation.ACCOUNT_READ.value},
    responses={
        **_ERRORS,
        403: {"model": ErrorEnvelope, "description": "Required grant or approval missing"},
    },
)
async def me(
    response: Response, principal: ProfilePrincipal, service: AccountDependency
) -> AccountProfile:
    response.headers["Cache-Control"] = "no-store"
    return await service.profile(principal)


@router.patch(
    "/me",
    responses={
        **_ERRORS,
        400: {"model": ErrorEnvelope, "description": "Unreadable request body"},
        422: _INVALID,
    },
    openapi_extra=_WRITE,
)
async def patch_me(
    body: UpdateProfile, response: Response, principal: BrowserPrincipal, service: AccountDependency
) -> AccountProfile:
    response.headers["Cache-Control"] = "no-store"
    return await service.update_profile(principal, body.changes())


@router.get("/me/sessions", responses=_ERRORS)
async def list_sessions(
    response: Response, principal: BrowserPrincipal, service: AccountDependency
) -> list[AccountSession]:
    response.headers["Cache-Control"] = "no-store"
    return await service.sessions(principal)


@router.delete(
    "/me/sessions/{session_id}",
    status_code=204,
    openapi_extra=_WRITE,
    responses={
        **_ERRORS,
        404: {"model": ErrorEnvelope, "description": "Session unavailable"},
        422: _INVALID,
    },
)
async def revoke_session(
    session_id: UUID, principal: BrowserPrincipal, service: AccountDependency
) -> Response:
    return _no_content(clear_session=await service.revoke(principal, session_id))


@router.delete(
    "/me/sessions", status_code=204, openapi_extra=_WRITE, responses={**_ERRORS, 422: _INVALID}
)
async def revoke_all(
    principal: BrowserPrincipal, service: AccountDependency, keep_current: bool = False
) -> Response:
    await service.revoke_all(principal, keep_current=keep_current)
    return _no_content(clear_session=not keep_current)


@router.post(
    "/auth/logout",
    status_code=204,
    openapi_extra=_WRITE,
    responses={403: _ERRORS[403], 503: _ERRORS[503]},
)
async def logout(request: Request, authenticated: CookieSession) -> Response:
    if authenticated is not None:
        sessions, identity = authenticated
        service = await account_service(request)
        await service.logout(sessions.principal(identity))
    return _no_content(clear_session=True)


def install(app: FastAPI) -> None:
    app.include_router(router)
