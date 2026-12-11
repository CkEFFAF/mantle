"""The scope tree: roots, children, projects and tasks (M2-02)."""

from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_protocol import (
    ChildKind,
    InvalidScope,
    Scope,
    ScopeChanges,
    ScopeExists,
    ScopeForbidden,
    ScopeNotFound,
    ScopeStatus,
)

from ..authentication import CurrentPrincipal, authorize_scope, identity_database
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1/scopes", tags=["scopes"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Not allowed to change this scope"},
    404: {"model": ErrorEnvelope, "description": "Scope unavailable"},
    409: {"model": ErrorEnvelope, "description": "A sibling scope already uses this slug"},
    422: {"model": ErrorEnvelope, "description": "Invalid scope request"},
    503: {"model": ErrorEnvelope, "description": "Scope storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}
ScopeId = Annotated[str, StringConstraints(min_length=3, max_length=1024)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class CreateScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent: ScopeId
    kind: ChildKind
    slug: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    title: Title | None = None


class UpdateScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    status: ScopeStatus | None = None
    settings: dict[str, JsonValue] | None = None


class ScopeReply(BaseModel):
    id: str
    owner_kind: Literal["user", "group", "global"]
    owner_id: UUID
    kind: str
    parent_id: str | None
    title: str | None
    status: ScopeStatus
    settings: dict[str, JsonValue]
    created_at: datetime
    updated_at: datetime


class ScopePage(BaseModel):
    items: list[ScopeReply] = Field(max_length=201)
    next_cursor: str | None = None


def _reply(scope: Scope) -> ScopeReply:
    return ScopeReply(
        id=scope.id,
        owner_kind=scope.owner.kind,
        owner_id=scope.owner.id,
        kind=scope.kind,
        parent_id=scope.parent_id,
        title=scope.title,
        status=scope.status,
        settings=scope.settings,
        created_at=scope.created_at,
        updated_at=scope.updated_at,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, ScopeForbidden):
        raise MantleError(
            ErrorCode.FORBIDDEN, "Not allowed to change this scope", status_code=403
        ) from None
    if isinstance(error, ScopeExists):
        raise MantleError(
            ErrorCode.ALREADY_EXISTS, "A sibling scope already uses this slug", status_code=409
        ) from None
    if isinstance(error, InvalidScope):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "This kind, slug, depth or setting is not allowed here",
            status_code=422,
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Scope unavailable", status_code=404) from None


async def scope_store(request: Request) -> PostgresScopeStore:
    database = await identity_database(request)
    clock: Clock = request.app.state.scope_clock
    ids: IdSource = request.app.state.scope_ids
    return PostgresScopeStore(database, PostgresEventLog(database, clock), ids)


StoreDependency = Annotated[PostgresScopeStore, Depends(scope_store)]


def _now(request: Request) -> datetime:
    clock: Clock = request.app.state.scope_clock
    return clock.now()


@router.get("", openapi_extra=_READ, responses=_ERRORS)
async def list_scopes(
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: StoreDependency,
    parent: Annotated[str | None, Query(min_length=3, max_length=1024)] = None,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ScopePage:
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    if parent is None:
        await authorize_scope(
            request, principal, GrantOperation.SCOPES_READ, f"user:{principal.user_id}"
        )
        return ScopePage(items=[_reply(s) for s in await store.roots(tenant, _now(request))])
    await authorize_scope(request, principal, GrantOperation.SCOPES_READ, parent)
    try:
        rows = await store.children(tenant, parent, after=cursor, limit=limit + 1)
    except ScopeNotFound as error:
        _fail(error)
    return ScopePage(
        items=[_reply(scope) for scope in rows[:limit]],
        next_cursor=rows[limit - 1].id if len(rows) > limit else None,
    )


@router.post(
    "",
    status_code=201,
    response_model=ScopeReply,
    openapi_extra={**_WRITE, "x-mantle-idempotent": True},
    responses=_ERRORS,
)
async def create_scope(
    body: CreateScope,
    request: Request,
    principal: CurrentPrincipal,
    store: StoreDependency,
    idem: IdempotentRequest,
) -> Response:
    await authorize_scope(request, principal, GrantOperation.SCOPES_WRITE, body.parent)
    tenant = principal.tenant()
    now = _now(request)

    async def create(work: UnitOfWork | None) -> WriteResponse:
        try:
            scope = await store.create(
                tenant,
                body.parent,
                body.kind,
                body.slug,
                body.title,
                now,
                work=work,
                source=principal.content_source(),
            )
        except (ScopeNotFound, ScopeForbidden, ScopeExists, InvalidScope) as error:
            _fail(error)
        return WriteResponse(201, _reply(scope).model_dump(mode="json"))

    return await idem.execute(tenant, body.model_dump(mode="json"), create)


@router.get("/{scope_id:path}", openapi_extra=_READ, responses=_ERRORS)
async def get_scope(
    scope_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> ScopeReply:
    response.headers["Cache-Control"] = "no-store"
    await authorize_scope(request, principal, GrantOperation.SCOPES_READ, scope_id)
    scope = await store.get(principal.tenant(), scope_id)
    if scope is None:
        _fail(ScopeNotFound())
    return _reply(scope)


@router.patch("/{scope_id:path}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_scope(
    scope_id: str,
    body: UpdateScope,
    request: Request,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> ScopeReply:
    await authorize_scope(request, principal, GrantOperation.SCOPES_WRITE, scope_id)
    changes = ScopeChanges(body.title, body.status, body.settings)
    try:
        scope = await store.update(
            principal.tenant(), scope_id, changes, _now(request), source=principal.content_source()
        )
    except (ScopeNotFound, ScopeForbidden, InvalidScope) as error:
        _fail(error)
    return _reply(scope)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.scope_clock = clock
    app.state.scope_ids = ids
    app.include_router(router)
