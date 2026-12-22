"""M4 private library. Authorize the owning scope before any replay or content read."""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from io import BytesIO
from typing import Annotated, Literal, NoReturn
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mantle.auth.principal import background_tenant
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import PrincipalKind
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.files.objects import Staging
from mantle.files.service import Library, LibraryOverview, byte_range
from mantle.files.spread import SpreadBlobs, library_backend
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_copies import PostgresLibraryCopies
from mantle.substrate.library_copies_protocol import LibraryCopies
from mantle.substrate.library_protocol import (
    Blob,
    Conflict,
    Duplicate,
    FileFilter,
    FileVersion,
    Invalid,
    Item,
    LibraryError,
    Missing,
    QuotaExceeded,
    Upload,
)
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.workspaces import PostgresWorkspaceStore

from ..authentication import BrowserPrincipal, CurrentPrincipal, authorize_scope, identity_database
from ..idempotency import IdempotentRequest, WriteResponse
from ..shown import shown_policy, shown_type

router = APIRouter(prefix="/v1", tags=["library"])
_ERRORS: dict[int | str, dict[str, object]] = {
    code: {"model": ErrorEnvelope, "description": label}
    for code, label in (
        (401, "Authentication required"),
        (403, "Grant or CSRF check failed"),
        (404, "Resource unavailable"),
        (409, "Version, upload or sibling name conflict"),
        (413, "Part too large or quota exceeded"),
        (422, "Invalid input, part or digest"),
        (503, "Storage unavailable"),
    )
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": True}
Scope = Annotated[str, StringConstraints(min_length=3, max_length=1024, pattern=r"^[^\x00]+$")]
Name = Annotated[str, StringConstraints(min_length=1, max_length=255)]
Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Version = Annotated[int, Field(ge=1, le=2147483647)]
Limit = Annotated[int, Query(ge=1, le=1000)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateLibraryItem(_Body):
    scope_id: Scope
    parent_id: UUID | None = None
    name: Name
    kind: Literal["folder", "link"] = "folder"
    url: str | None = Field(default=None, max_length=2048)
    tags: tuple[str, ...] = Field(default=(), max_length=32)


class ChangeLibraryItem(_Body):
    version: Version
    parent_id: UUID | None = None
    name: Name | None = None
    tags: tuple[str, ...] | None = Field(default=None, max_length=32)


class RestoreFileVersion(_Body):
    version: Version


class BeginUpload(_Body):
    scope_id: Scope
    name: Name
    parent_id: UUID | None = None
    size: int = Field(ge=0, le=5_000_000_000_000)
    expected_sha256: Hash | None = None
    item_id: UUID | None = None
    version: Version | None = None


class CompleteUpload(_Body):
    message: str = Field(default="", max_length=500, pattern=r"^[^\x00]*$")


class UploadPartReply(BaseModel):
    number: int
    sha256: str


class LibraryReply(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    scope_id: str
    name: str
    parent_id: UUID | None
    kind: Literal["file", "folder", "link"]
    url: str | None
    tags: tuple[str, ...]
    current_version_id: UUID | None
    version: int
    trust: Literal["untrusted"]
    provenance: JsonObject
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class LibraryUploadReply(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    scope_id: str
    name: str
    parent_id: UUID | None
    item_id: UUID | None
    size: int
    part_size: int
    received: dict[str, str]
    expected_sha256: str | None
    completed_id: UUID | None
    expires_at: datetime


class LibraryPage(BaseModel):
    items: list[LibraryReply]
    next_cursor: UUID | None = None


class FileVersionPage(BaseModel):
    items: list[FileVersion]
    next_cursor: UUID | None = None


def _fail(error: LibraryError) -> NoReturn:
    if isinstance(error, Missing):
        raise MantleError(
            ErrorCode.NOT_FOUND, "Library resource unavailable", status_code=404
        ) from None
    if isinstance(error, Invalid):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid library item, part or digest", status_code=422
        ) from None
    if isinstance(error, Duplicate):
        raise MantleError(
            ErrorCode.ALREADY_EXISTS, "A sibling has this name", status_code=409
        ) from None
    if isinstance(error, Conflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT, "Version or upload conflict", status_code=409
        ) from None
    if isinstance(error, QuotaExceeded):
        raise MantleError(
            ErrorCode.QUOTA_EXCEEDED, "Library quota exceeded", status_code=413
        ) from None
    raise MantleError(
        ErrorCode.SERVICE_UNAVAILABLE, "Object storage unavailable", status_code=503
    ) from None


async def open_library(request: Request, principal: CurrentPrincipal) -> Library:
    via: Literal["session", "pat"] = "pat" if principal.kind is PrincipalKind.PAT else "session"
    return await library_for(request, principal.tenant(), via)


async def library_for(
    request: Request, ctx: TenantContext, via: Literal["session", "pat"] = "session"
) -> Library:
    state = request.app.state
    db = await identity_database(request)
    return Library(
        PostgresLibraryStore(db, state.library_clock),
        state.library_objects,
        state.library_staging,
        ctx,
        state.library_clock,
        state.library_ids,
        state.library_quota,
        via,
    )


async def library_service(
    request: Request, principal: CurrentPrincipal, response: Response
) -> AsyncIterator[Library]:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        yield await open_library(request, principal)
    except LibraryError as error:
        _fail(error)


Service = Annotated[Library, Depends(library_service)]


async def _authorize(
    request: Request, principal: CurrentPrincipal, scope: str, *, write: bool = False
) -> None:
    await authorize_scope(
        request,
        principal,
        GrantOperation.LIBRARY_WRITE if write else GrantOperation.LIBRARY_READ,
        scope,
    )


async def _item(item_id: str, request: Request, principal: CurrentPrincipal, lib: Service) -> Item:
    try:
        key = UUID(item_id)
    except ValueError:
        raise Missing from None
    if str(key) != item_id:
        raise Missing
    row = await lib.get(key, include_trash=True)
    await _authorize(request, principal, row.scope_id, write=request.method != "GET")
    if row.deleted_at and request.method == "GET":
        raise Missing
    return row


async def _upload(
    upload_id: UUID, request: Request, principal: CurrentPrincipal, lib: Service
) -> Upload:
    upload = await lib.status(upload_id)
    await _authorize(request, principal, upload.scope_id, write=True)
    return upload


Entry = Annotated[Item, Depends(_item)]
Session = Annotated[Upload, Depends(_upload)]


def _reply(row: Item, status: int = 200) -> WriteResponse:
    return WriteResponse(status, LibraryReply.model_validate(row).model_dump(mode="json"))


@router.get("/library", responses=_ERRORS, openapi_extra=_READ)
async def list_library(
    request: Request,
    principal: CurrentPrincipal,
    lib: Service,
    scope_id: Scope,
    parent_id: UUID | None = None,
    trash: bool = False,
    cursor: UUID | None = None,
    limit: Limit = 100,
    search: Annotated[str, Query(max_length=500)] = "",
) -> LibraryPage:
    await _authorize(request, principal, scope_id)
    rows = await lib.list_items(
        scope_id, parent_id, trash=trash, after=cursor, limit=limit + 1, search=search
    )
    return LibraryPage(
        items=[LibraryReply.model_validate(row) for row in rows[:limit]],
        next_cursor=rows[limit - 1].id if len(rows) > limit else None,
    )


@router.post(
    "/library",
    status_code=201,
    response_model=LibraryReply,
    responses=_ERRORS,
    openapi_extra=_WRITE,
)
async def create_item(
    request: Request,
    principal: CurrentPrincipal,
    lib: Service,
    body: CreateLibraryItem,
    idem: IdempotentRequest,
) -> Response:
    await _authorize(request, principal, body.scope_id, write=True)
    if (body.kind == "link") != (body.url is not None):
        raise Invalid

    async def create(work: UnitOfWork | None) -> WriteResponse:
        return _reply(
            await lib.create(
                body.scope_id,
                body.name,
                parent=body.parent_id,
                url=body.url,
                tags=body.tags,
                work=work,
            ),
            201,
        )

    return await idem.execute(lib.ctx, body.model_dump(mode="json"), create)


@router.get("/library/overview", responses=_ERRORS, openapi_extra=_READ)
async def library_overview(
    request: Request,
    principal: BrowserPrincipal,
    lib: Service,
    source: FileFilter = "all",
    workspace_id: UUID | None = None,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    search: Annotated[str, Query(max_length=200)] = "",
) -> LibraryOverview:
    await _authorize(request, principal, f"user:{principal.user_id}")
    return await lib.overview(
        PostgresWorkspaceStore(await identity_database(request)),
        workspace_id,
        source,
        cursor,
        limit,
        search,
    )


@router.get("/library/{item_id}", responses=_ERRORS, openapi_extra=_READ)
async def get_library_item(entry: Entry) -> LibraryReply:
    return LibraryReply.model_validate(entry)


async def _change(
    entry: Item, body: ChangeLibraryItem, lib: Library, idem: IdempotentRequest, restore: bool
) -> Response:
    async def change(work: UnitOfWork | None) -> WriteResponse:
        return _reply(
            await lib.change(
                entry.id,
                body.version,
                action="restore" if restore else "update",
                name=body.name,
                move="parent_id" in body.model_fields_set,
                parent=body.parent_id,
                tags=body.tags,
                work=work,
            )
        )

    return await idem.execute(lib.ctx, body.model_dump(mode="json", exclude_unset=True), change)


@router.patch(
    "/library/{item_id}", response_model=LibraryReply, responses=_ERRORS, openapi_extra=_WRITE
)
async def update_item(
    entry: Entry, lib: Service, body: ChangeLibraryItem, idem: IdempotentRequest
) -> Response:
    return await _change(entry, body, lib, idem, False)


@router.delete("/library/{item_id}", status_code=204, responses=_ERRORS, openapi_extra=_WRITE)
async def trash_item(
    entry: Entry, lib: Service, version: Annotated[int, Query(ge=1)], idem: IdempotentRequest
) -> Response:
    async def trash(work: UnitOfWork | None) -> WriteResponse:
        await lib.change(entry.id, version, action="delete", work=work)
        return WriteResponse(204, None)

    return await idem.execute(lib.ctx, {"version": version}, trash)


@router.post(
    "/library/{item_id}/restore",
    response_model=LibraryReply,
    responses=_ERRORS,
    openapi_extra=_WRITE,
)
async def restore_item(
    entry: Entry, lib: Service, body: ChangeLibraryItem, idem: IdempotentRequest
) -> Response:
    return await _change(entry, body, lib, idem, True)


@router.get("/library/{item_id}/versions", responses=_ERRORS, openapi_extra=_READ)
async def list_file_versions(
    entry: Entry, lib: Service, cursor: UUID | None = None, limit: Limit = 100
) -> FileVersionPage:
    rows = await lib.versions(entry.id, cursor, limit + 1)
    return FileVersionPage(
        items=rows[:limit], next_cursor=rows[limit - 1].id if len(rows) > limit else None
    )


@router.post(
    "/library/{item_id}/versions/{revision}/restore",
    response_model=LibraryReply,
    responses=_ERRORS,
    openapi_extra=_WRITE,
)
async def restore_file_version(
    entry: Entry, lib: Service, revision: UUID, body: RestoreFileVersion, idem: IdempotentRequest
) -> Response:
    async def revert(work: UnitOfWork | None) -> WriteResponse:
        return _reply(await lib.revert(entry.id, revision, body.version, work=work))

    return await idem.execute(lib.ctx, body.model_dump(mode="json"), revert)


_BINARY = {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}


@router.get(
    "/library/{item_id}/content",
    response_class=StreamingResponse,
    responses={
        **_ERRORS,
        200: {"content": _BINARY},
        206: {"content": _BINARY},
        416: {"model": ErrorEnvelope},
    },
    openapi_extra=_READ,
)
async def file_content(
    entry: Entry,
    lib: Service,
    request: Request,
    version: UUID | None = None,
    inline: bool = False,
    byte_request: Annotated[str | None, Header(alias="Range")] = None,
) -> StreamingResponse:
    """The file's bytes. ``inline`` shows images, media and PDF in place."""
    row, blob = await lib.content(entry.id, version)
    reply = await stream_content(lib, request, blob, row.name, byte_request)
    if inline and (shown := shown_type(row.name)):
        reply.headers["Content-Type"] = shown
        reply.headers["Content-Security-Policy"] = shown_policy(shown)
        reply.headers["Content-Disposition"] = "inline" + reply.headers[
            "Content-Disposition"
        ].removeprefix("attachment")
    return reply


class FileCopy(BaseModel):
    """Where a device keeps the current version."""

    device_id: UUID
    path: str
    checked_at: datetime


@router.get("/library/{item_id}/copies", responses=_ERRORS, openapi_extra=_READ)
async def file_copies(entry: Entry, lib: Service, response: Response) -> list[FileCopy]:
    response.headers["Cache-Control"] = "private, no-store"
    _, blob = await lib.content(entry.id, None)
    objects = lib.objects
    store = await objects.copies() if isinstance(objects, SpreadBlobs) else None
    if store is None:
        return []
    return [
        FileCopy(device_id=c.device_id, path=c.path, checked_at=c.checked_at)
        for c in await store.copies(lib.ctx, blob.sha256)
    ]


async def stream_content(
    lib: Library, request: Request, blob: Blob, name: str, byte_request: str | None
) -> StreamingResponse:
    try:
        if len(request.headers.getlist("Range")) > 1:
            raise Invalid
        start, length = byte_range(byte_request, blob.size)
    except Invalid:
        raise MantleError(
            ErrorCode.RANGE_NOT_SATISFIABLE,
            "Invalid byte range",
            status_code=416,
            headers={"Content-Range": f"bytes */{blob.size}"},
        ) from None
    headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe=""),
        "Content-Length": str(length),
        "Accept-Ranges": "bytes",
    }
    if byte_request:
        headers["Content-Range"] = f"bytes {start}-{start + length - 1}/{blob.size}"
    source = await lib.stream(blob, start, length)
    return StreamingResponse(
        source,
        status_code=206 if byte_request else 200,
        media_type=blob.media_type,
        headers=headers,
    )


@router.post(
    "/uploads",
    status_code=201,
    response_model=LibraryUploadReply,
    responses=_ERRORS,
    openapi_extra=_WRITE,
)
async def begin_upload(
    request: Request,
    principal: CurrentPrincipal,
    lib: Service,
    body: BeginUpload,
    idem: IdempotentRequest,
) -> Response:
    await _authorize(request, principal, body.scope_id, write=True)

    async def begin(work: UnitOfWork | None) -> WriteResponse:
        row = await lib.begin(
            body.scope_id,
            body.name,
            body.size,
            parent=body.parent_id,
            item=body.item_id,
            expected=body.version,
            sha=body.expected_sha256,
            work=work,
        )
        return WriteResponse(201, LibraryUploadReply.model_validate(row).model_dump(mode="json"))

    return await idem.execute(lib.ctx, body.model_dump(mode="json"), begin)


@router.get("/uploads/{upload_id}", responses=_ERRORS, openapi_extra=_READ)
async def upload_status(session: Session) -> LibraryUploadReply:
    return LibraryUploadReply.model_validate(session)


@router.delete("/uploads/{upload_id}", status_code=204, responses=_ERRORS, openapi_extra=_READ)
async def cancel_upload(session: Session, lib: Service) -> Response:
    await lib.cancel(session.id)
    return Response(status_code=204)


@router.put(
    "/uploads/{upload_id}/parts/{number}",
    responses=_ERRORS,
    openapi_extra={**_READ, "requestBody": {"content": _BINARY, "required": True}},
)
async def put_part(
    request: Request,
    session: Session,
    lib: Service,
    number: int,
    expected: Annotated[str | None, Header(alias="X-Part-SHA256")] = None,
) -> UploadPartReply:
    size = session.length(number)
    # Retain ordinary ASGI chunks directly. Coalesce the tail for highly fragmented bodies
    # so a slow sender cannot grow a list of millions of one-byte objects.
    chunks: list[bytes] = []
    length = 0
    with BytesIO() as tail:
        async for piece in request.stream():
            length += len(piece)
            if length > size:
                raise MantleError(ErrorCode.VALIDATION_FAILED, "Part too large", status_code=413)
            if len(chunks) < 256:
                chunks.append(bytes(piece))
            else:
                tail.write(piece)
        if tail.tell():
            chunks.append(tail.getvalue())
    return UploadPartReply(
        number=number, sha256=await lib.part(session.id, number, tuple(chunks), expected)
    )


@router.post(
    "/uploads/{upload_id}/complete",
    response_model=LibraryReply,
    responses=_ERRORS,
    openapi_extra=_WRITE,
)
async def complete_upload(
    request: Request,
    session: Session,
    lib: Service,
    idem: IdempotentRequest,
    body: CompleteUpload | None = None,
) -> Response:
    # Keep disk and remote object I/O outside the database idempotency transaction.
    async with request.app.state.library_slots:
        sha = await lib.prepare(session.id)

    async def commit(work: UnitOfWork | None) -> WriteResponse:
        return _reply(await lib.publish(session.id, sha, body.message if body else "", work=work))

    response = await idem.execute(lib.ctx, body.model_dump(mode="json") if body else {}, commit)
    if 200 <= response.status_code < 300:
        await lib.discard_parts(session.id)
        if spreader := getattr(request.app.state, "library_spreader", None):
            spreader.nudge(lib.user)
    return response


def install(app: FastAPI, settings: Settings, clock: Clock, ids: IdSource) -> None:
    app.state.library_clock = clock
    app.state.library_ids = ids
    app.state.library_quota = settings.library_quota_bytes

    async def copies() -> LibraryCopies | None:
        database = await app.state.databases.get()
        return None if database is None else PostgresLibraryCopies(database)

    app.state.library_copies = copies
    app.state.library_objects = library_backend(settings, copies, clock, background_tenant)
    app.state.library_staging = Staging(settings.storage_path)
    app.state.library_slots = asyncio.Semaphore(2)
    app.include_router(router)
