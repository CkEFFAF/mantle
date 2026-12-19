"""Explicit, browser-only handling of protected personal memory."""

from datetime import datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, Query, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from mantle.core import context
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import MantleSecrets
from mantle.substrate import sealed_json
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory_audit import SensitiveCategory
from mantle.substrate.protected_memory import (
    MAX_CONTENT,
    PageCursor,
    PostgresProtectedMemory,
    ProtectedMemory,
    validate_content,
)
from mantle.substrate.protocol import UnitOfWork

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database, require_step_up
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1/memory/protected", tags=["memory"])
_NO_STORE: Final = {"Cache-Control": "private, no-store"}
_METADATA = TypeAdapter(ProtectedMemory)
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Browser session or recent step-up required"},
    403: {"model": ErrorEnvelope, "description": "Browser origin and CSRF required"},
    404: {"model": ErrorEnvelope, "description": "Protected memory unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid protected memory request"},
    503: {"model": ErrorEnvelope, "description": "Protected memory storage unavailable"},
}
_MEDIATED = {"x-mantle-idempotent": False, "x-mantle-step-up": "sensitive"}
type Content = Annotated[
    str, StringConstraints(min_length=1, max_length=MAX_CONTENT), AfterValidator(validate_content)
]


class ProtectedCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    category: SensitiveCategory
    content: Content = Field(repr=False)


class ProtectedDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]


class ProtectedContents(BaseModel):
    id: UUID
    category: SensitiveCategory
    created_at: datetime
    content: Content = Field(repr=False)


class ProtectedMemoryPage(BaseModel):
    items: list[ProtectedMemory]
    next_cursor: str | None


def _request_id() -> UUID | None:
    value = context.request_id.get()
    return UUID(value) if value else None


def _missing() -> MantleError:
    return MantleError(
        ErrorCode.NOT_FOUND, "Protected memory unavailable", status_code=404, headers=_NO_STORE
    )


def _unavailable() -> MantleError:
    return MantleError(
        ErrorCode.SERVICE_UNAVAILABLE,
        "Protected memory storage unavailable",
        status_code=503,
        headers=_NO_STORE,
    )


def _cursor(value: str | None) -> PageCursor | None:
    if value is None:
        return None
    try:
        timestamp, _, item_id = value.partition("|")
        at = datetime.fromisoformat(timestamp)
        if at.utcoffset() is not None:
            return at, UUID(item_id)
    except (ValueError, OverflowError):
        pass
    raise MantleError(
        ErrorCode.VALIDATION_FAILED,
        "Invalid protected memory cursor",
        status_code=422,
        headers=_NO_STORE,
    )


async def _store(request: Request) -> PostgresProtectedMemory:
    database = await identity_database(request)
    clock: Clock = request.app.state.protected_memory_clock
    secrets: MantleSecrets = request.app.state.secrets
    return PostgresProtectedMemory(database, PostgresEventLog(database, clock), secrets.data_key)


@router.get("", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def list_protected(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    cursor: Annotated[str | None, Query(max_length=92)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> ProtectedMemoryPage:
    before = _cursor(cursor)
    rows = await (await _store(request)).list(principal.tenant(), before, limit + 1)
    response.headers.update(_NO_STORE)
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = f"{last.created_at.isoformat()}|{last.id}"
    return ProtectedMemoryPage(items=rows[:limit], next_cursor=next_cursor)


@router.post(
    "",
    status_code=201,
    response_model=ProtectedMemory,
    openapi_extra={"x-mantle-idempotent": True, "x-mantle-step-up": True},
    responses=_ERRORS,
)
async def create_protected(
    body: ProtectedCreate, request: Request, principal: RecentPrincipal, idem: IdempotentRequest
) -> Response:
    store = await _store(request)
    tenant = principal.tenant()
    clock: Clock = request.app.state.protected_memory_clock
    ids: IdSource = request.app.state.protected_memory_ids

    async def create(work: UnitOfWork | None) -> WriteResponse:
        try:
            item = await store.create(
                tenant, ids(), body.category, body.content, clock.now(), _request_id(), work=work
            )
        except sealed_json.Unavailable:
            raise _unavailable() from None
        return WriteResponse(201, _METADATA.dump_python(item, mode="json"))

    # Request idempotency stores a keyed digest rather than the secret input.
    response = await idem.execute(tenant, body.model_dump(mode="json"), create)
    response.headers.update(_NO_STORE)
    return response


@router.post(
    "/{memory_id}/access",
    response_model=ProtectedContents,
    openapi_extra=_MEDIATED,
    responses={**_ERRORS, 204: {"description": "Read declined"}},
)
async def decide_access(
    memory_id: UUID,
    body: ProtectedDecision,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
) -> ProtectedContents | Response:
    store = await _store(request)
    tenant = principal.tenant()
    request_id = _request_id()
    if body.decision == "reject":
        if await store.access(tenant, memory_id, "rejected", request_id) is None:
            raise _missing()
        return Response(status_code=204, headers=_NO_STORE)

    try:
        await require_step_up(request, principal)
    except MantleError as error:
        if await store.access(tenant, memory_id, "approval_required", request_id) is None:
            raise _missing() from None
        error.headers = {**(error.headers or {}), **_NO_STORE}
        raise

    try:
        access = await store.access(tenant, memory_id, "approved", request_id)
    except sealed_json.Unavailable:
        raise _unavailable() from None
    if access is None:
        raise _missing()
    if access.content is None:
        raise _unavailable()
    response.headers.update(_NO_STORE)
    return ProtectedContents(
        id=access.memory.id,
        category=access.memory.category,
        created_at=access.memory.created_at,
        content=access.content,
    )


@router.delete(
    "/{memory_id}",
    status_code=204,
    openapi_extra={"x-mantle-idempotent": False, "x-mantle-step-up": True},
    responses=_ERRORS,
)
async def forget_protected(
    memory_id: UUID, request: Request, principal: RecentPrincipal
) -> Response:
    if not await (await _store(request)).forget(principal.tenant(), memory_id, _request_id()):
        raise _missing()
    return Response(status_code=204, headers=_NO_STORE)


def configure(app: FastAPI, clock: Clock, ids: IdSource) -> None:
    app.state.protected_memory_clock = clock
    app.state.protected_memory_ids = ids
    app.include_router(router)
