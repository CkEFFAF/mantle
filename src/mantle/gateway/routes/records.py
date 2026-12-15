"""Typed records, their history and links (M2-03)."""

import base64
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.trust import content_trust, recorded_origin
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.records_protocol import (
    PROJECT_TYPE,
    InvalidRecord,
    Predicate,
    Record,
    RecordConflict,
    RecordDraft,
    RecordForbidden,
    RecordLink,
    RecordNotFound,
    RecordQuery,
)

from ..authentication import BrowserPrincipal, CurrentPrincipal, authorize_scope, identity_database
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1", tags=["records"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Not allowed to change this record"},
    404: {"model": ErrorEnvelope, "description": "Record or scope unavailable"},
    409: {"model": ErrorEnvelope, "description": "The record changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid record, link or query"},
    503: {"model": ErrorEnvelope, "description": "Record storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_PAT_READ = {**_READ, "x-mantle-grant": GrantOperation.RECORDS_READ.value}
_WRITE = {"x-mantle-idempotent": False}
ScopeId = Annotated[str, StringConstraints(min_length=3, max_length=1024)]
RecordType = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.]{0,63}$")]
Rel = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_]{0,31}$")]


class QueryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ScopeId
    descendants: bool = False
    types: list[RecordType] = Field(default_factory=list, max_length=16)
    where: list[Predicate] = Field(default_factory=list, max_length=16)
    cursor: Annotated[str, StringConstraints(max_length=128)] | None = None
    limit: int = Field(default=50, ge=1, le=200)
    text: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ScopeId
    type: RecordType
    body: dict[str, JsonValue]


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: dict[str, JsonValue]
    version: int = Field(ge=1)


class RecordReply(BaseModel):
    id: UUID
    owner_kind: Literal["user", "group", "global"]
    owner_id: UUID
    scope_id: str
    type: str
    schema_version: int
    title: str
    body: dict[str, JsonValue]
    trust: Literal["trusted", "internal", "untrusted"]
    provenance: JsonObject
    version: int
    created_by: dict[str, JsonValue]
    updated_by: dict[str, JsonValue]
    created_at: datetime
    updated_at: datetime


class RecordPage(BaseModel):
    items: list[RecordReply]
    next_cursor: str | None = None


class VersionReply(BaseModel):
    version: int
    title: str
    body: dict[str, JsonValue]
    actor: dict[str, JsonValue]
    created_at: datetime
    trust: Literal["trusted", "internal", "untrusted"] = "untrusted"
    provenance: JsonObject = Field(default_factory=dict)


class LinkReply(BaseModel):
    src_id: UUID
    rel: str
    dst_id: UUID
    created_at: datetime


def _reply(record: Record, reader: UUID) -> RecordReply:
    return RecordReply(
        id=record.id,
        owner_kind=record.owner.kind,
        owner_id=record.owner.id,
        scope_id=record.scope_id,
        type=record.type,
        schema_version=record.schema_version,
        title=record.title,
        body=record.body,
        trust=content_trust(record.trust, record.provenance, reader=reader),
        provenance=recorded_origin(record.provenance, f"record:{record.id}"),
        version=record.version,
        created_by=record.created_by,
        updated_by=record.updated_by,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _link(link: RecordLink) -> LinkReply:
    return LinkReply(
        src_id=link.src_id, rel=link.rel, dst_id=link.dst_id, created_at=link.created_at
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, RecordForbidden):
        raise MantleError(
            ErrorCode.FORBIDDEN, "Not allowed to change this record", status_code=403
        ) from None
    if isinstance(error, RecordConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The record changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidRecord):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid record, link or query", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Record unavailable", status_code=404) from None


def _encode_cursor(record: Record) -> str:
    raw = f"{record.updated_at.isoformat()}|{record.id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        at, _, record_id = raw.partition("|")
        moment = datetime.fromisoformat(at)
        if moment.utcoffset() is None:
            raise ValueError
        return moment, UUID(record_id)
    except ValueError:
        _fail(InvalidRecord())


async def record_store(request: Request) -> PostgresRecordStore:
    database = await identity_database(request)
    clock: Clock = request.app.state.record_clock
    return PostgresRecordStore(database, PostgresEventLog(database, clock))


StoreDependency = Annotated[PostgresRecordStore, Depends(record_store)]


def _now(request: Request) -> datetime:
    clock: Clock = request.app.state.record_clock
    return clock.now()


async def _readable(
    request: Request, principal: Principal, store: PostgresRecordStore, record_id: UUID
) -> Record:
    record = await store.get(principal.tenant(), record_id)
    if record is None:
        _fail(RecordNotFound())
    await authorize_scope(request, principal, GrantOperation.RECORDS_READ, record.scope_id)
    return record


async def _changeable(
    request: Request, principal: Principal, store: PostgresRecordStore, record_id: UUID
) -> Record:
    record = await store.get(principal.tenant(), record_id)
    if record is None:
        _fail(RecordNotFound())
    await authorize_scope(
        request, principal, GrantOperation.RECORDS_WRITE, record.scope_id, qualifier=record.type
    )
    return record


@router.get("/record-schemas", openapi_extra=_READ, responses=_ERRORS)
async def record_schemas(
    principal: BrowserPrincipal, response: Response, store: StoreDependency
) -> dict[str, JsonObject]:
    response.headers["Cache-Control"] = "no-store"
    return await store.schemas()


@router.post("/records/query", openapi_extra=_PAT_READ, responses=_ERRORS)
async def query_records(
    body: QueryBody,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> RecordPage:
    response.headers["Cache-Control"] = "no-store"
    await authorize_scope(
        request,
        principal,
        GrantOperation.RECORDS_READ,
        body.scope,
        include_descendants=body.descendants,
    )
    query = RecordQuery(
        body.scope,
        descendants=body.descendants,
        types=tuple(body.types),
        where=tuple(body.where),
        before=None if body.cursor is None else _decode_cursor(body.cursor),
        limit=body.limit + 1,
        text=body.text,
    )
    try:
        rows = await store.query(principal.tenant(), query)
    except (RecordNotFound, InvalidRecord) as error:
        _fail(error)
    return RecordPage(
        items=[_reply(record, principal.user_id) for record in rows[: body.limit]],
        next_cursor=_encode_cursor(rows[body.limit - 1]) if len(rows) > body.limit else None,
    )


@router.post(
    "/records",
    status_code=201,
    response_model=RecordReply,
    openapi_extra={
        **_WRITE,
        "x-mantle-idempotent": True,
        "x-mantle-grant": GrantOperation.RECORDS_WRITE.value,
    },
    responses=_ERRORS,
)
async def create_record(
    body: CreateBody,
    request: Request,
    principal: CurrentPrincipal,
    store: StoreDependency,
    idem: IdempotentRequest,
) -> Response:
    await authorize_scope(
        request, principal, GrantOperation.RECORDS_WRITE, body.scope, qualifier=body.type
    )
    if body.type == PROJECT_TYPE:
        _fail(RecordForbidden())
    tenant = principal.tenant()
    ids: IdSource = request.app.state.record_ids
    now = _now(request)

    async def create(work: UnitOfWork | None) -> WriteResponse:
        trust, provenance = principal.content_source()
        draft = RecordDraft(
            ids(),
            body.scope,
            body.type,
            body.body,
            trust=trust,
            provenance=provenance,
        )
        try:
            record = await store.create(tenant, draft, now, work=work)
        except (RecordNotFound, RecordForbidden, InvalidRecord) as error:
            _fail(error)
        return WriteResponse(201, _reply(record, principal.user_id).model_dump(mode="json"))

    response = await idem.execute(tenant, body.model_dump(mode="json"), create)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/records/{record_id}", openapi_extra=_PAT_READ, responses=_ERRORS)
async def get_record(
    record_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> RecordReply:
    response.headers["Cache-Control"] = "no-store"
    return _reply(await _readable(request, principal, store, record_id), principal.user_id)


@router.patch("/records/{record_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_record(
    record_id: UUID,
    body: UpdateBody,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> RecordReply:
    current = await _changeable(request, principal, store, record_id)
    if current.type == PROJECT_TYPE:
        _fail(RecordForbidden())
    try:
        trust, provenance = principal.content_source()
        record = await store.update(
            principal.tenant(),
            record_id,
            body.body,
            body.version,
            _now(request),
            trust=trust,
            provenance=provenance,
        )
    except (RecordNotFound, RecordForbidden, RecordConflict, InvalidRecord) as error:
        _fail(error)
    response.headers["Cache-Control"] = "no-store"
    return _reply(record, principal.user_id)


@router.delete("/records/{record_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_record(
    record_id: UUID, request: Request, principal: CurrentPrincipal, store: StoreDependency
) -> Response:
    await _changeable(request, principal, store, record_id)
    try:
        await store.delete(principal.tenant(), record_id)
    except (RecordNotFound, RecordForbidden) as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/records/{record_id}/history", openapi_extra=_PAT_READ, responses=_ERRORS)
async def record_history(
    record_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> list[VersionReply]:
    await _readable(request, principal, store, record_id)
    try:
        versions = await store.history(principal.tenant(), record_id)
    except RecordNotFound as error:
        _fail(error)
    response.headers["Cache-Control"] = "no-store"
    return [
        VersionReply(
            version=v.version,
            title=v.title,
            body=v.body,
            actor=v.actor,
            created_at=v.created_at,
            trust=content_trust(v.trust, v.provenance, reader=principal.user_id),
            provenance=recorded_origin(v.provenance, f"record:{record_id}#{v.version}"),
        )
        for v in versions
    ]


@router.get("/records/{record_id}/links", openapi_extra=_READ, responses=_ERRORS)
async def record_links(
    record_id: UUID,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: StoreDependency,
) -> list[LinkReply]:
    await _readable(request, principal, store, record_id)
    try:
        links = await store.links(principal.tenant(), record_id)
    except RecordNotFound as error:
        _fail(error)
    response.headers["Cache-Control"] = "no-store"
    return [_link(link) for link in links]


@router.put("/records/{record_id}/links/{rel}/{dst_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def link_records(
    record_id: UUID,
    rel: Rel,
    dst_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> LinkReply:
    await _changeable(request, principal, store, record_id)
    await _readable(request, principal, store, dst_id)
    try:
        link = await store.link(principal.tenant(), record_id, rel, dst_id, _now(request))
    except (RecordNotFound, RecordForbidden, InvalidRecord) as error:
        _fail(error)
    return _link(link)


@router.delete(
    "/records/{record_id}/links/{rel}/{dst_id}",
    status_code=204,
    openapi_extra=_WRITE,
    responses=_ERRORS,
)
async def unlink_records(
    record_id: UUID,
    rel: Rel,
    dst_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    store: StoreDependency,
) -> Response:
    await _changeable(request, principal, store, record_id)
    await _readable(request, principal, store, dst_id)
    try:
        await store.unlink(principal.tenant(), record_id, rel, dst_id)
    except (RecordNotFound, RecordForbidden, InvalidRecord) as error:
        _fail(error)
    return Response(status_code=204)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.record_clock = clock
    app.state.record_ids = ids
    app.include_router(router)
