"""Saved workspaces are private browser preferences, never PAT resources."""

from datetime import datetime
from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.layouts import PostgresLayoutStore
from mantle.substrate.layouts_protocol import (
    InvalidLayout,
    LayoutConflict,
    LayoutDraft,
    LayoutExists,
    LayoutStore,
    LayoutUnavailable,
)
from mantle.substrate.protocol import UnitOfWork

from ..authentication import BrowserPrincipal, identity_database
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1/layouts", tags=["layouts"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "A browser session is required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Layout or context unavailable"},
    409: {"model": ErrorEnvelope, "description": "Duplicate name or stale version"},
    422: {"model": ErrorEnvelope, "description": "Invalid layout"},
    503: {"model": ErrorEnvelope, "description": "Layout storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": True}
Scope = Annotated[str, StringConstraints(min_length=3, max_length=1024, pattern=r"^[^\x00]+$")]


class CreateLayout(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    scope_id: Scope | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    tree: JsonObject
    is_default: bool = False


class ReplaceLayout(CreateLayout):
    version: int = Field(ge=1)


class LayoutReply(ReplaceLayout):
    id: UUID
    updated_at: datetime


class LayoutPage(BaseModel):
    items: list[LayoutReply]
    next_cursor: UUID | None = None


async def layout_store(request: Request) -> LayoutStore:
    return PostgresLayoutStore(await identity_database(request))


Store = Annotated[LayoutStore, Depends(layout_store)]


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, LayoutConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT, "Layout has changed", status_code=409
        ) from None
    if isinstance(error, LayoutExists):
        raise MantleError(
            ErrorCode.ALREADY_EXISTS, "Layout name already in use", status_code=409
        ) from None
    if isinstance(error, InvalidLayout):
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid layout", status_code=422) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Layout unavailable", status_code=404) from None


@router.get("", responses=_ERRORS, openapi_extra=_READ)
async def list_layouts(
    response: Response,
    principal: BrowserPrincipal,
    store: Store,
    scope_id: Scope | None = None,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> LayoutPage:
    response.headers["Cache-Control"] = "no-store"
    try:
        rows = await store.list_layouts(principal.tenant(), scope_id, after=cursor, limit=limit + 1)
    except LayoutUnavailable as error:
        _fail(error)
    return LayoutPage(
        items=[LayoutReply.model_validate(row) for row in rows[:limit]],
        next_cursor=rows[limit - 1].id if len(rows) > limit else None,
    )


@router.get("/{layout_id}", responses=_ERRORS, openapi_extra=_READ)
async def get_layout(
    layout_id: UUID, response: Response, principal: BrowserPrincipal, store: Store
) -> LayoutReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        return LayoutReply.model_validate(await store.get(principal.tenant(), layout_id))
    except LayoutUnavailable as error:
        _fail(error)


async def _save(
    request: Request,
    ctx: TenantContext,
    store: LayoutStore,
    idem: IdempotentRequest,
    layout_id: UUID,
    body: CreateLayout,
    expected: int | None,
) -> Response:
    clock: Clock = request.app.state.layout_clock
    draft = LayoutDraft(body.scope_id, body.name, body.tree, body.is_default)

    async def save(work: UnitOfWork | None) -> WriteResponse:
        try:
            result = await store.save(
                ctx, layout_id, draft, clock.now(), expected=expected, work=work
            )
        except (LayoutUnavailable, LayoutExists, InvalidLayout, LayoutConflict) as error:
            _fail(error)
        return WriteResponse(
            201 if expected is None else 200,
            LayoutReply.model_validate(result).model_dump(mode="json"),
        )

    return await idem.execute(ctx, body.model_dump(mode="json"), save)


@router.post(
    "", status_code=201, response_model=LayoutReply, responses=_ERRORS, openapi_extra=_WRITE
)
async def create_layout(
    body: CreateLayout,
    request: Request,
    principal: BrowserPrincipal,
    store: Store,
    idem: IdempotentRequest,
) -> Response:
    ids: IdSource = request.app.state.layout_ids
    return await _save(request, principal.tenant(), store, idem, ids(), body, None)


@router.put("/{layout_id}", response_model=LayoutReply, responses=_ERRORS, openapi_extra=_WRITE)
async def replace_layout(
    layout_id: UUID,
    body: ReplaceLayout,
    request: Request,
    principal: BrowserPrincipal,
    store: Store,
    idem: IdempotentRequest,
) -> Response:
    return await _save(request, principal.tenant(), store, idem, layout_id, body, body.version)


@router.delete("/{layout_id}", status_code=204, responses=_ERRORS, openapi_extra=_WRITE)
async def delete_layout(
    layout_id: UUID,
    version: Annotated[int, Query(ge=1)],
    principal: BrowserPrincipal,
    store: Store,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()

    async def delete(work: UnitOfWork | None) -> WriteResponse:
        try:
            await store.delete(ctx, layout_id, version, work=work)
        except (LayoutUnavailable, LayoutConflict) as error:
            _fail(error)
        return WriteResponse(204, None)

    return await idem.execute(ctx, {"version": version}, delete)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.layout_clock = clock
    app.state.layout_ids = ids
    app.include_router(router)
