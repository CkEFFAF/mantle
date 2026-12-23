"""Administrator routes for instance settings, invites and account lifecycle."""

from collections.abc import Set
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, SecretStr

from mantle.auth.mail import Mailer
from mantle.auth.management import ManagedReset, ManagementService
from mantle.auth.passwords import PasswordHasher
from mantle.core.errors import ErrorEnvelope
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.admin_protocol import (
    Invite,
    MfaRequirement,
    RegistrationMode,
    RegistrationPolicy,
)
from mantle.substrate.auth import PostgresManagementStore
from mantle.substrate.auth_protocol import ManagedUser, ManagementAction, UserStatus
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import JobHealth
from mantle.substrate.protocol import UnitOfWork

from ..authentication import AdminPrincipal, RecentAdmin, identity_database
from ..idempotency import IdempotentRequest, Operation, WriteResponse

router = APIRouter(prefix="/admin/v1", tags=["administration"])
_READ_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or second factor required"},
    403: {"model": ErrorEnvelope, "description": "Administrator role required"},
    422: {"model": ErrorEnvelope, "description": "Invalid request"},
    503: {"model": ErrorEnvelope, "description": "Administration dependency unavailable"},
}
_WRITE_ERRORS: dict[int | str, dict[str, object]] = {
    **_READ_ERRORS,
    400: {"model": ErrorEnvelope, "description": "Unreadable request body"},
    404: {"model": ErrorEnvelope, "description": "Managed resource unavailable"},
    409: {"model": ErrorEnvelope, "description": "State, version or idempotency conflict"},
}
_WRITE = {"x-mantle-step-up": True, "x-mantle-idempotent": True}
PageLimit = Annotated[int, Query(ge=1, le=100)]


class UpdateSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    if_version: int = Field(gt=0, le=2_147_483_647)
    registration_mode: RegistrationMode | None = None
    mfa_required: MfaRequirement | None = None


class IssueInvite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expires_at: AwareDatetime


class CreateUser(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]+$")
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=4096)


class InviteReply(BaseModel):
    id: UUID
    created_by: UUID
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None
    used_by: UUID | None
    revoked_at: datetime | None
    code: str | None
    secret_shown: bool = False


class InvitePage(BaseModel):
    items: list[Invite]
    next_cursor: UUID | None


class UserPage(BaseModel):
    items: list[ManagedUser]
    next_cursor: UUID | None


class ResetLinkReply(BaseModel):
    expires_at: datetime
    link: str | None
    secret_shown: bool = False


async def management_service(request: Request) -> ManagementService:
    database = await identity_database(request)
    state = request.app.state
    passwords: PasswordHasher = state.password_hasher
    clock: Clock = state.login_clock
    ids: IdSource = state.login_ids
    mailer: Mailer | None = state.recovery_mailer
    public_url: str | None = state.recovery_public_url
    return ManagementService(
        PostgresManagementStore(database, PostgresEventLog(database, clock)),
        passwords,
        clock,
        ids,
        mailer=mailer,
        public_url=public_url,
    )


ManagementDependency = Annotated[ManagementService, Depends(management_service)]


async def _write(
    idem: IdempotentRequest,
    principal: Principal,
    payload: JsonValue,
    operation: Operation,
    *,
    secret_fields: Set[str] = frozenset(),
) -> Response:
    response = await idem.execute(
        principal.tenant(), payload, operation, secret_fields=secret_fields
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/settings", responses=_READ_ERRORS)
async def settings(
    response: Response, principal: AdminPrincipal, service: ManagementDependency
) -> RegistrationPolicy:
    response.headers["Cache-Control"] = "no-store"
    return await service.settings(principal)


@router.get("/jobs/health", responses=_READ_ERRORS)
async def job_health(request: Request, response: Response, principal: AdminPrincipal) -> JobHealth:
    database = await identity_database(request)
    clock: Clock = request.app.state.login_clock
    response.headers["Cache-Control"] = "no-store"
    return await PostgresJobQueue(database).health(clock.now())


@router.patch(
    "/settings", response_model=RegistrationPolicy, responses=_WRITE_ERRORS, openapi_extra=_WRITE
)
async def update_settings(
    body: UpdateSettings,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    changes = body.model_dump(exclude={"if_version"}, exclude_none=True)

    async def update(work: UnitOfWork | None) -> WriteResponse:
        policy = await service.update_settings(principal, body.if_version, changes, work=work)
        return WriteResponse(200, asdict(policy))

    return await _write(idem, principal, body.model_dump(mode="json"), update)


@router.get("/invites", responses=_READ_ERRORS)
async def invites(
    response: Response,
    principal: AdminPrincipal,
    service: ManagementDependency,
    limit: PageLimit = 50,
    cursor: UUID | None = None,
) -> InvitePage:
    rows = await service.list_invites(principal, limit + 1, cursor)
    response.headers["Cache-Control"] = "no-store"
    return InvitePage(
        items=rows[:limit], next_cursor=rows[limit - 1].id if len(rows) > limit else None
    )


@router.post(
    "/invites",
    status_code=201,
    response_model=InviteReply,
    responses=_WRITE_ERRORS,
    openapi_extra=_WRITE,
)
async def issue_invite(
    body: IssueInvite,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    async def issue(work: UnitOfWork | None) -> WriteResponse:
        result = await service.issue_invite(principal, body.expires_at, work=work)
        reply = InviteReply(**asdict(result.invite), code=result.code)
        return WriteResponse(201, reply.model_dump(mode="json"))

    return await _write(
        idem, principal, body.model_dump(mode="json"), issue, secret_fields=frozenset({"code"})
    )


@router.delete(
    "/invites/{invite_id}", status_code=204, responses=_WRITE_ERRORS, openapi_extra=_WRITE
)
async def revoke_invite(
    invite_id: UUID,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    async def revoke(work: UnitOfWork | None) -> WriteResponse:
        await service.revoke_invite(principal, invite_id, work=work)
        return WriteResponse(204, None)

    return await _write(idem, principal, None, revoke)


@router.get("/users", responses=_READ_ERRORS)
async def users(
    response: Response,
    principal: AdminPrincipal,
    service: ManagementDependency,
    limit: PageLimit = 50,
    cursor: UUID | None = None,
    status: UserStatus | None = None,
) -> UserPage:
    rows = await service.list_users(principal, limit + 1, cursor, status)
    response.headers["Cache-Control"] = "no-store"
    return UserPage(
        items=rows[:limit], next_cursor=rows[limit - 1].id if len(rows) > limit else None
    )


@router.post(
    "/users",
    status_code=201,
    response_model=ManagedUser,
    responses=_WRITE_ERRORS,
    openapi_extra=_WRITE,
)
async def create_user(
    body: CreateUser,
    request: Request,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    async def create(work: UnitOfWork | None) -> WriteResponse:
        user = await service.create_user(
            principal, body.username, body.email, body.password, work=work
        )
        return WriteResponse(201, jsonable_encoder(user))

    return await _write(idem, principal, cast(JsonValue, await request.json()), create)


async def _change(
    user_id: UUID,
    action: ManagementAction,
    principal: Principal,
    service: ManagementService,
    idem: IdempotentRequest,
) -> Response:
    async def change(work: UnitOfWork | None) -> WriteResponse:
        await service.change_user(principal, user_id, action, work=work)
        return WriteResponse(204, None)

    return await _write(idem, principal, None, change)


@router.post(
    "/users/{user_id}/approve", status_code=204, responses=_WRITE_ERRORS, openapi_extra=_WRITE
)
async def approve_user(
    user_id: UUID,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    return await _change(user_id, "approve", principal, service, idem)


@router.post(
    "/users/{user_id}/suspend", status_code=204, responses=_WRITE_ERRORS, openapi_extra=_WRITE
)
async def suspend_user(
    user_id: UUID,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    return await _change(user_id, "suspend", principal, service, idem)


@router.post(
    "/users/{user_id}/reactivate", status_code=204, responses=_WRITE_ERRORS, openapi_extra=_WRITE
)
async def reactivate_user(
    user_id: UUID,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    return await _change(user_id, "reactivate", principal, service, idem)


@router.post(
    "/users/{user_id}/reset-mfa", status_code=204, responses=_WRITE_ERRORS, openapi_extra=_WRITE
)
async def reset_mfa(
    user_id: UUID,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    return await _change(user_id, "reset_mfa", principal, service, idem)


@router.post(
    "/users/{user_id}/promote", status_code=204, responses=_WRITE_ERRORS, openapi_extra=_WRITE
)
async def promote_user(
    user_id: UUID,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    return await _change(user_id, "promote", principal, service, idem)


@router.post(
    "/users/{user_id}/demote", status_code=204, responses=_WRITE_ERRORS, openapi_extra=_WRITE
)
async def demote_user(
    user_id: UUID,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    return await _change(user_id, "demote", principal, service, idem)


@router.delete("/users/{user_id}", status_code=204, responses=_WRITE_ERRORS, openapi_extra=_WRITE)
async def delete_user(
    user_id: UUID,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    return await _change(user_id, "delete", principal, service, idem)


@router.post(
    "/users/{user_id}/password-reset",
    status_code=202,
    responses=_WRITE_ERRORS,
    openapi_extra=_WRITE,
)
async def send_reset(
    user_id: UUID,
    background: BackgroundTasks,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    issued: ManagedReset | None = None

    async def prepare(work: UnitOfWork | None) -> WriteResponse:
        nonlocal issued
        issued = await service.issue_reset(principal, user_id, manual=False, work=work)
        return WriteResponse(202, None)

    response = await _write(idem, principal, None, prepare)
    if issued is not None:
        background.add_task(service.deliver_reset, issued)
    return response


@router.post(
    "/users/{user_id}/reset-link",
    status_code=201,
    response_model=ResetLinkReply,
    responses=_WRITE_ERRORS,
    openapi_extra=_WRITE,
)
async def reset_link(
    user_id: UUID,
    principal: RecentAdmin,
    service: ManagementDependency,
    idem: IdempotentRequest,
) -> Response:
    async def issue(work: UnitOfWork | None) -> WriteResponse:
        reset = await service.issue_reset(principal, user_id, manual=True, work=work)
        return WriteResponse(
            201, ResetLinkReply(link=reset.url, expires_at=reset.expires_at).model_dump(mode="json")
        )

    return await _write(idem, principal, None, issue, secret_fields=frozenset({"link"}))


def install(app: FastAPI) -> None:
    app.include_router(router)
