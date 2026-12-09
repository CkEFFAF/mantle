"""Groups and their members (M2-01)."""

from datetime import datetime
from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mantle.auth.memberships import MembershipResolver
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.groups_protocol import (
    Group,
    GroupLimitReached,
    GroupMember,
    GroupNotFound,
    GroupRole,
    GroupUserNotFound,
    LastGroupOwner,
    MemberChange,
)
from mantle.substrate.protocol import UnitOfWork

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database, require_grant
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1/groups", tags=["groups"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or recent confirmation required"},
    403: {"model": ErrorEnvelope, "description": "Browser permission or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Group or user unavailable"},
    409: {"model": ErrorEnvelope, "description": "The group must keep an owner or is full"},
    422: {"model": ErrorEnvelope, "description": "Invalid group request"},
    503: {"model": ErrorEnvelope, "description": "Group storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}
_RECENT = {**_WRITE, "x-mantle-step-up": True}

GroupReader = Annotated[Principal, Depends(require_grant(GrantOperation.GROUPS_READ))]
GroupName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Username = Annotated[
    str, Path(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")
]


class GroupBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: GroupName


class MemberBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: GroupRole


class GroupReply(BaseModel):
    id: UUID
    name: str
    role: GroupRole
    scope_id: str
    created_by: UUID
    created_at: datetime
    updated_at: datetime


class GroupList(BaseModel):
    items: list[GroupReply] = Field(max_length=200)


class MemberReply(BaseModel):
    user_id: UUID
    username: str
    role: GroupRole
    added_by: UUID
    created_at: datetime
    updated_at: datetime


class MemberChangeReply(BaseModel):
    user_id: UUID
    role: GroupRole
    changed: bool


def _reply(group: Group) -> GroupReply:
    return GroupReply(
        id=group.id,
        name=group.name,
        role=group.role,
        scope_id=f"group:{group.id}",
        created_by=group.created_by,
        created_at=group.created_at,
        updated_at=group.updated_at,
    )


def _member(member: GroupMember) -> MemberReply:
    return MemberReply(
        user_id=member.user_id,
        username=member.username,
        role=member.role,
        added_by=member.added_by,
        created_at=member.created_at,
        updated_at=member.updated_at,
    )


def _change(change: MemberChange) -> MemberChangeReply:
    return MemberChangeReply(user_id=change.user_id, role=change.role, changed=change.changed)


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, LastGroupOwner):
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "A group must keep at least one owner",
            status_code=409,
            details={"reason": "last_owner"},
        ) from None
    if isinstance(error, GroupLimitReached):
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "The group or account has reached its membership limit",
            status_code=409,
            details={"reason": "limit"},
        ) from None
    if isinstance(error, GroupUserNotFound):
        raise MantleError(ErrorCode.NOT_FOUND, "User unavailable", status_code=404) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Group unavailable", status_code=404) from None


async def group_store(request: Request) -> PostgresGroupStore:
    database = await identity_database(request)
    clock: Clock = request.app.state.group_clock
    return PostgresGroupStore(database, PostgresEventLog(database, clock))


StoreDependency = Annotated[PostgresGroupStore, Depends(group_store)]


def _clock(request: Request) -> Clock:
    clock: Clock = request.app.state.group_clock
    return clock


def _forget(request: Request, *users: UUID) -> None:
    resolver: MembershipResolver = request.app.state.memberships
    resolver.invalidate(*users)


@router.get("", openapi_extra=_READ, responses=_ERRORS)
async def list_groups(
    response: Response, principal: GroupReader, store: StoreDependency
) -> GroupList:
    response.headers["Cache-Control"] = "no-store"
    return GroupList(items=[_reply(group) for group in await store.list_groups(principal.tenant())])


@router.post(
    "",
    status_code=201,
    response_model=GroupReply,
    openapi_extra={**_WRITE, "x-mantle-idempotent": True},
    responses=_ERRORS,
)
async def create_group(
    body: GroupBody,
    request: Request,
    principal: BrowserPrincipal,
    store: StoreDependency,
    idem: IdempotentRequest,
) -> Response:
    tenant = principal.tenant()
    ids: IdSource = request.app.state.group_ids
    clock = _clock(request)

    async def create(work: UnitOfWork | None) -> WriteResponse:
        try:
            group = await store.create(tenant, ids(), body.name, clock.now(), work=work)
        except (GroupNotFound, GroupLimitReached) as error:
            _fail(error)
        return WriteResponse(201, _reply(group).model_dump(mode="json"))

    response = await idem.execute(tenant, body.model_dump(mode="json"), create)
    _forget(request, principal.user_id)
    return response


@router.get("/{group_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_group(
    group_id: UUID, response: Response, principal: GroupReader, store: StoreDependency
) -> GroupReply:
    response.headers["Cache-Control"] = "no-store"
    group = await store.get(principal.tenant(), group_id)
    if group is None:
        _fail(GroupNotFound())
    return _reply(group)


@router.patch("/{group_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def rename_group(
    group_id: UUID,
    body: GroupBody,
    request: Request,
    principal: BrowserPrincipal,
    store: StoreDependency,
) -> GroupReply:
    try:
        group = await store.rename(principal.tenant(), group_id, body.name, _clock(request).now())
    except GroupNotFound as error:
        _fail(error)
    return _reply(group)


@router.get("/{group_id}/members", openapi_extra=_READ, responses=_ERRORS)
async def list_members(
    group_id: UUID, response: Response, principal: GroupReader, store: StoreDependency
) -> list[MemberReply]:
    response.headers["Cache-Control"] = "no-store"
    try:
        members = await store.list_members(principal.tenant(), group_id)
    except GroupNotFound as error:
        _fail(error)
    return [_member(member) for member in members]


@router.put("/{group_id}/members/{username}", openapi_extra=_RECENT, responses=_ERRORS)
async def set_member(
    group_id: UUID,
    username: Username,
    body: MemberBody,
    request: Request,
    principal: RecentPrincipal,
    store: StoreDependency,
) -> MemberChangeReply:
    try:
        change = await store.set_member(
            principal.tenant(), group_id, username, body.role, _clock(request).now()
        )
    except (GroupNotFound, GroupUserNotFound, LastGroupOwner, GroupLimitReached) as error:
        _fail(error)
    _forget(request, change.user_id)
    return _change(change)


@router.delete("/{group_id}/members/{user_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def remove_member(
    group_id: UUID,
    user_id: UUID,
    request: Request,
    principal: BrowserPrincipal,
    store: StoreDependency,
) -> MemberChangeReply:
    try:
        change = await store.remove_member(
            principal.tenant(), group_id, user_id, _clock(request).now()
        )
    except (GroupNotFound, LastGroupOwner) as error:
        _fail(error)
    _forget(request, user_id)
    return _change(change)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.group_clock = clock
    app.state.group_ids = ids
    app.state.memberships = MembershipResolver(clock)
    app.include_router(router)
