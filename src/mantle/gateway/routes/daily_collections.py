"""Daily collections over HTTP: templates, collections, fields, rows, reveal, history (m34 §3.2)."""

from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mantle.core import context
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, JsonObject
from mantle.daily.collections import Vault
from mantle.daily.docs import DOC_TEMPLATES, build_brief
from mantle.daily.templates import TEMPLATES
from mantle.substrate.collections_protocol import (
    Collection,
    CollectionConflict,
    CollectionNotFound,
    FieldType,
    InvalidCollection,
    ReaderMode,
    Readers,
    Row,
    RowVersion,
    SecretsUnavailable,
)
from mantle.substrate.collections_protocol import Field as Column
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import MessageDraft
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft, TaskNotFound

from ..authentication import BrowserPrincipal, identity_database, require_step_up
from .daily import _keys, collection_store

router = APIRouter(prefix="/v1/daily", tags=["daily"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF or recent verification required"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The item changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
    503: {"model": ErrorEnvelope, "description": "Private values are unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}
_NO_STORE = {"Cache-Control": "no-store"}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FieldBody(_Body):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    label: str = Field(min_length=1, max_length=40)
    type: FieldType = "text"
    options: JsonObject = Field(default_factory=dict)
    private: bool = False
    expiry: bool = False
    required: bool = False


class ReadersBody(_Body):
    mode: ReaderMode = "none"
    bot_ids: list[UUID] = Field(default_factory=list, max_length=50)


class CollectionReply(_Body):
    id: UUID
    key: str
    name: str
    icon: str
    description: str
    template_key: str | None
    readers: ReadersBody
    fields: list[FieldBody]
    docs: list[str]
    archived: bool
    row_count: int
    version: int


class TemplateReply(_Body):
    key: str
    name: str
    icon: str
    description: str
    fields: list[FieldBody]
    docs: list[str]


class FromTemplateBody(_Body):
    template_key: str = Field(min_length=1, max_length=40)


class CollectionBody(_Body):
    name: str = Field(min_length=1, max_length=40)
    icon: str = Field(default="table", max_length=24)
    description: str = Field(default="", max_length=300)
    fields: list[FieldBody] = Field(min_length=1, max_length=40)


class CollectionPatch(_Body):
    version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=40)
    icon: str | None = Field(default=None, max_length=24)
    description: str | None = Field(default=None, max_length=300)
    readers: ReadersBody | None = None
    archived: bool | None = None


class FieldsBody(_Body):
    version: int = Field(ge=1)
    fields: list[FieldBody] = Field(max_length=40)


class RowSourceReply(_Body):
    kind: Literal["user", "capture", "routine", "import"]
    ref: str | None
    label: str | None


class RowReply(_Body):
    id: UUID
    collection_id: UUID
    values: JsonObject
    private: list[str]
    """Private fields that hold a value. Their values come only from ``reveal``."""
    source: RowSourceReply
    confirmed: bool
    version: int
    created_at: datetime | None
    updated_at: datetime | None


class RowBody(_Body):
    values: dict[str, JsonValue] = Field(max_length=40)


class RowPatch(_Body):
    version: int = Field(ge=1)
    values: dict[str, JsonValue] = Field(max_length=40)


class VersionBody(_Body):
    version: int = Field(ge=1)


class RevealReply(_Body):
    values: dict[str, JsonValue]


class HistoryItem(_Body):
    version: int
    values: JsonObject
    private: list[str]
    actor: str
    created_at: datetime


def _docs(template_key: str | None) -> list[str]:
    return next((list(t.docs) for t in TEMPLATES if t.key == template_key), [])


def _field(f: Column) -> FieldBody:
    return FieldBody(
        key=f.key,
        label=f.label,
        type=f.type,
        options=f.options,
        private=f.private,
        expiry=f.expiry,
        required=f.required,
    )


def _column(f: FieldBody) -> Column:
    return Column(f.key, f.label, f.type, f.options, f.private, f.expiry, f.required)


def _collection(c: Collection) -> CollectionReply:
    return CollectionReply(
        id=c.id,
        key=c.key,
        name=c.name,
        icon=c.icon,
        description=c.description,
        template_key=c.template_key,
        readers=ReadersBody(mode=c.readers.mode, bot_ids=list(c.readers.bot_ids)),
        fields=[_field(f) for f in c.fields],
        docs=_docs(c.template_key),
        archived=c.archived,
        row_count=c.row_count,
        version=c.version,
    )


def _row(r: Row) -> RowReply:
    return RowReply(
        id=r.id,
        collection_id=r.collection_id,
        values=r.values,
        private=list(r.secret_keys),
        source=RowSourceReply(kind=r.source.kind, ref=r.source.ref, label=r.source.label),
        confirmed=r.confirmed,
        version=r.version,
        created_at=r.created_at,
        updated_at=r.updated_at,
    )


def _version(v: RowVersion) -> HistoryItem:
    return HistoryItem(
        version=v.version,
        values=v.values,
        private=list(v.secret_keys),
        actor=v.actor,
        created_at=v.created_at,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, CollectionConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The item changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidCollection):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    if isinstance(error, SecretsUnavailable):
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "Private values are unavailable", status_code=503
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (CollectionNotFound, CollectionConflict, InvalidCollection, SecretsUnavailable)


async def vault(request: Request) -> Vault:
    database = await identity_database(request)
    clock: Clock = request.app.state.daily_clock
    return Vault(
        collection_store(database, clock, _keys(request)), request.app.state.daily_ids, clock.now
    )


Service = Annotated[Vault, Depends(vault)]


@router.get("/collection-templates", openapi_extra=_READ, responses=_ERRORS)
async def list_templates(principal: BrowserPrincipal) -> list[TemplateReply]:
    return [
        TemplateReply(
            key=t.key,
            name=t.name,
            icon=t.icon,
            description=t.description,
            fields=[_field(f) for f in t.fields],
            docs=list(t.docs),
        )
        for t in TEMPLATES
    ]


@router.get("/collections", openapi_extra=_READ, responses=_ERRORS)
async def list_collections(
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    archived: Annotated[bool, Query()] = False,
) -> list[CollectionReply]:
    response.headers["Cache-Control"] = "no-store"
    found = await service.store.collections(principal.tenant(), archived=archived)
    return [_collection(c) for c in found]


@router.post("/collections", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_collection(
    body: CollectionBody, principal: BrowserPrincipal, service: Service
) -> CollectionReply:
    try:
        made = await service.create(
            principal.tenant(),
            body.name,
            tuple(_column(f) for f in body.fields),
            icon=body.icon,
            description=body.description,
        )
    except _HANDLED as error:
        _fail(error)
    return _collection(made)


@router.post("/collections/from-template", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_from_template(
    body: FromTemplateBody, principal: BrowserPrincipal, service: Service
) -> CollectionReply:
    try:
        made = await service.from_template(principal.tenant(), body.template_key)
    except _HANDLED as error:
        _fail(error)
    return _collection(made)


@router.get("/collections/{collection_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_collection(
    collection_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> CollectionReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        return _collection(await service.store.get_collection(principal.tenant(), collection_id))
    except _HANDLED as error:
        _fail(error)


@router.patch("/collections/{collection_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_collection(
    collection_id: UUID, body: CollectionPatch, principal: BrowserPrincipal, service: Service
) -> CollectionReply:
    ctx = principal.tenant()
    try:
        current = await service.store.get_collection(ctx, collection_id)
        changed = replace(
            current,
            name=body.name if body.name is not None else current.name,
            icon=body.icon if body.icon is not None else current.icon,
            description=body.description if body.description is not None else current.description,
            readers=Readers(body.readers.mode, tuple(body.readers.bot_ids))
            if body.readers is not None
            else current.readers,
            archived=body.archived if body.archived is not None else current.archived,
        )
        saved = await service.store.update_collection(
            ctx, changed, service.now(), expected=body.version
        )
    except _HANDLED as error:
        _fail(error)
    return _collection(saved)


@router.delete(
    "/collections/{collection_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS
)
async def archive_collection(
    collection_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    version: Annotated[int, Query(ge=1)],
) -> Response:
    """Deleting archives: the collection leaves the list but its rows stay recoverable."""
    ctx = principal.tenant()
    try:
        current = await service.store.get_collection(ctx, collection_id)
        await service.store.update_collection(
            ctx, replace(current, archived=True), service.now(), expected=version
        )
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.put("/collections/{collection_id}/fields", openapi_extra=_WRITE, responses=_ERRORS)
async def set_fields(
    collection_id: UUID, body: FieldsBody, principal: BrowserPrincipal, service: Service
) -> CollectionReply:
    try:
        saved = await service.store.set_fields(
            principal.tenant(),
            collection_id,
            tuple(_column(f) for f in body.fields),
            service.now(),
            expected=body.version,
        )
    except _HANDLED as error:
        _fail(error)
    return _collection(saved)


@router.get("/collections/{collection_id}/rows", openapi_extra=_READ, responses=_ERRORS)
async def list_rows(
    collection_id: UUID,
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[RowReply]:
    response.headers["Cache-Control"] = "no-store"
    try:
        found = await service.store.rows(principal.tenant(), collection_id, text=q, limit=limit)
    except _HANDLED as error:
        _fail(error)
    return [_row(r) for r in found]


@router.post(
    "/collections/{collection_id}/rows", status_code=201, openapi_extra=_WRITE, responses=_ERRORS
)
async def add_row(
    collection_id: UUID, body: RowBody, principal: BrowserPrincipal, service: Service
) -> RowReply:
    try:
        made = await service.add_row(principal.tenant(), collection_id, body.values)
    except _HANDLED as error:
        _fail(error)
    return _row(made)


@router.patch("/rows/{row_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_row(
    row_id: UUID, body: RowPatch, principal: BrowserPrincipal, service: Service
) -> RowReply:
    try:
        saved = await service.update_row(principal.tenant(), row_id, body.values, body.version)
    except _HANDLED as error:
        _fail(error)
    return _row(saved)


@router.delete("/rows/{row_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_row(row_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    try:
        await service.store.delete_row(principal.tenant(), row_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.post("/rows/{row_id}/confirm", openapi_extra=_WRITE, responses=_ERRORS)
async def confirm_row(
    row_id: UUID, body: VersionBody, principal: BrowserPrincipal, service: Service
) -> RowReply:
    try:
        saved = await service.confirm(principal.tenant(), row_id, body.version)
    except _HANDLED as error:
        _fail(error)
    return _row(saved)


@router.post("/rows/{row_id}/reveal", openapi_extra=_WRITE, responses=_ERRORS)
async def reveal_row(
    row_id: UUID, request: Request, principal: BrowserPrincipal, service: Service
) -> Response:
    """Private values need a password check within the last few minutes (m34 §4.2.3)."""
    ctx = principal.tenant()
    try:
        await service.store.get_row(ctx, row_id)
    except _HANDLED as error:
        _fail(error)
    await require_step_up(request, principal)
    value = context.request_id.get()
    try:
        opened = await service.store.reveal(ctx, row_id, UUID(value) if value else None)
    except _HANDLED as error:
        _fail(error)
    reply = RevealReply(values=opened)
    return Response(reply.model_dump_json(), media_type="application/json", headers=_NO_STORE)


@router.get("/rows/{row_id}/history", openapi_extra=_READ, responses=_ERRORS)
async def row_history(
    row_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> list[HistoryItem]:
    response.headers["Cache-Control"] = "no-store"
    try:
        found = await service.store.history(principal.tenant(), row_id)
    except _HANDLED as error:
        _fail(error)
    return [_version(v) for v in found]


class DocJobBody(_Body):
    template: str = Field(min_length=1, max_length=40)
    instructions: str = Field(default="", max_length=1000)
    collection_ids: list[UUID] = Field(min_length=1, max_length=8)
    row_ids: list[UUID] | None = Field(default=None, max_length=500)
    """Only these rows (the rest of the chosen collections is left out)."""
    bot_id: UUID
    conversation_id: UUID


class DocJobReply(_Body):
    task_id: UUID
    message_id: UUID
    used_rows: int
    truncated: bool


class DocTemplateReply(_Body):
    name: str
    outline: str


@router.get("/doc-templates", openapi_extra=_READ, responses=_ERRORS)
async def doc_templates(principal: BrowserPrincipal) -> list[DocTemplateReply]:
    return [DocTemplateReply(name=n, outline=o) for n, o in DOC_TEMPLATES.items()]


@router.post("/doc-jobs", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_doc_job(
    body: DocJobBody, request: Request, principal: BrowserPrincipal, service: Service
) -> DocJobReply:
    """Hand the chosen rows to a dedicated bot as a task in its chat (m34 §4.2.4).

    Only confirmed rows and non-private fields leave the store; the user's request appears in
    the chat and the bot's document streams back there.
    """
    ctx = principal.tenant()
    wanted = set(body.row_ids) if body.row_ids is not None else None
    data = []
    try:
        for collection_id in dict.fromkeys(body.collection_ids):
            collection = await service.store.get_collection(ctx, collection_id)
            rows = await service.store.rows_for_bots(ctx, collection_id, limit=200)
            data.append((collection, [r for r in rows if wanted is None or r.id in wanted]))
    except _HANDLED as error:
        _fail(error)
    brief = build_brief(body.template, body.instructions, data)
    if brief.used_rows == 0:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "No confirmed rows to write from", status_code=422
        )
    database = await identity_database(request)
    clock: Clock = request.app.state.daily_clock
    events = PostgresEventLog(database, clock)
    conversations = PostgresConversationStore(database, events)
    conversation = await conversations.get(ctx, body.conversation_id)
    if conversation is None or body.bot_id not in conversation.bot_ids:
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404)
    tasks = PostgresTaskStore(database, events)
    ids = request.app.state.daily_ids
    message_id, task_id = ids(), ids()
    names = "、".join(c.name for c, _ in data)
    text = f"用「{names}」里的 {brief.used_rows} 条数据生成「{body.template}」" + (
        f"。要求：{body.instructions.strip()}" if body.instructions.strip() else ""
    )
    now = clock.now()
    try:
        async with database.unit_of_work(ctx) as work:
            await conversations.post(
                ctx,
                MessageDraft(
                    message_id, conversation.id, "user", ctx.user_id, "user", [], text[:4000]
                ),
                now,
                work=work,
            )
            await tasks.create(
                ctx,
                TaskDraft(
                    task_id,
                    body.bot_id,
                    brief.title,
                    {
                        "kind": "user",
                        "id": str(ctx.user_id),
                        "message_id": str(message_id),
                        "source": "daily.doc",
                        "trust": "internal",
                    },
                    brief.description,
                    scope_id=conversation.scope_id if conversation.kind == "project" else None,
                    conversation_id=conversation.id,
                ),
                now,
                work=work,
            )
            await conversations.assign_task(ctx, message_id, task_id, work=work)
    except TaskNotFound:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "The bot is not available", status_code=422
        ) from None
    wake = getattr(request.app.state, "supervision_run_wake", None)
    if wake is not None:
        wake.set()
    return DocJobReply(
        task_id=task_id, message_id=message_id, used_rows=brief.used_rows, truncated=brief.truncated
    )
