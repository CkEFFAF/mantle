"""Session-only selection comments with explicit per-target checks."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import Field

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.principal import PrincipalKind
from mantle.core.protocol import JsonObject
from mantle.files.comment_targets import (
    TARGET,
    CommentTarget,
    DeviceTarget,
    DocumentTarget,
    LibraryTarget,
    Selection,
    Strict,
)
from mantle.files.comments import Action, Comments, Commit, Located
from mantle.files.device import DeviceFileService, FilePath
from mantle.substrate.library_protocol import Comment, CommentStatus, Invalid
from mantle.substrate.protocol import UnitOfWork

from ..authentication import CurrentPrincipal
from ..comment_jobs import available_bot
from ..idempotency import IdempotentRequest, WriteResponse
from . import device_files
from .bots import Found
from .devices import RegistryDependency
from .library import _ERRORS, _READ, _WRITE, Service, Version
from .sharing import ShareStoreDependency

router = APIRouter(prefix="/v1/comments", tags=["comments"], responses=_ERRORS)


class CreateComment(Strict):
    target: CommentTarget
    anchor: Selection | None = None
    thread_root: UUID | None = None
    body: str = Field(min_length=1, max_length=8000)
    replacement: str | None = Field(default=None, max_length=8000)
    bot_id: UUID | None = None


class Revision(Strict):
    version: Version


class Edit(Revision):
    body: str = Field(min_length=1, max_length=8000)
    replacement: str | None = Field(default=None, max_length=8000)


class Accept(Revision):
    revision: str = Field(min_length=1, max_length=160)
    start: int = Field(ge=0, le=1048576)


class Receipt(Revision):
    id: UUID
    status: CommentStatus


class CommentReply(Receipt):
    target: CommentTarget
    anchor: JsonObject
    thread_root: UUID | None
    author_kind: Literal["bot", "user"]
    author_id: UUID
    kind: Literal["comment", "suggestion"]
    body: str
    replacement: str | None
    trust: Literal["untrusted"]
    created_at: datetime
    updated_at: datetime
    start: int | None
    end: int | None
    distance: int | None
    can_accept: bool
    reconcile: bool
    bot_status: Literal["pending", "replied", "cancelled"] | None


class CommentPage(Strict):
    items: list[CommentReply]
    next_cursor: UUID | None
    revision: str


def _reply(found: Located) -> CommentReply:
    c = found.row
    pos = found.location
    return CommentReply(
        id=c.id,
        version=c.version,
        status=c.status,
        target=TARGET.validate_python(c.target),
        anchor={**c.anchor, "page": found.page, "offset": found.offset}
        if found.page is not None
        else c.anchor,
        thread_root=c.thread_root,
        author_kind=c.author_kind,
        author_id=c.author_id,
        body=c.body,
        kind=c.kind,
        replacement=None if not c.suggestion else str(c.suggestion["replacement"]),
        trust=c.trust,
        created_at=c.created_at,
        updated_at=c.updated_at,
        start=int(str(c.suggestion["start"]))
        if found.reconcile and c.suggestion
        else pos.start
        if pos
        else None,
        end=pos.end if pos else None,
        distance=pos.distance if pos else None,
        can_accept=found.can_accept,
        reconcile=found.reconcile,
        bot_status=c.bot_status,
    )


def _receipt(row: Comment, status: int = 200) -> WriteResponse:
    # Replay records never duplicate comments, selection text, or device paths.
    return WriteResponse(
        status, Receipt(id=row.id, version=row.version, status=row.status).model_dump(mode="json")
    )


def _service(
    request: Request,
    principal: CurrentPrincipal,
    lib: Service,
    registry: RegistryDependency,
    shares: ShareStoreDependency,
    confirm: Annotated[str | None, Header(alias="X-Mantle-Confirm")] = None,
) -> Comments:
    if principal.kind is not PrincipalKind.SESSION:
        raise MantleError(ErrorCode.FORBIDDEN, "A browser session is required", status_code=403)

    async def access(device: UUID, path: str, write: bool) -> DeviceFileService:
        return await device_files._service(
            request,
            device,
            principal,
            path,
            registry,
            shares,
            write=write,
            confirmed=confirm == "files.write",
        )

    return Comments(lib, access)


Threads = Annotated[Comments, Depends(_service)]


@router.get("", openapi_extra=_READ)
async def list_comments(
    threads: Threads,
    target: Annotated[str, Query(max_length=48)],
    path: FilePath | None = None,
    version: str | None = Query(None, max_length=160),
    cursor: UUID | None = None,
    limit: int = Query(30, ge=1, le=50),
) -> CommentPage:
    kind, _, value = target.partition(":")
    try:
        key = UUID(value)
        selected: CommentTarget
        if kind == "document" and path is None and version is None:
            selected = DocumentTarget(document_id=key)
        elif kind == "library" and path is None:
            selected = LibraryTarget(library_item=key, version=UUID(version) if version else None)
        elif kind == "device" and path:
            selected = DeviceTarget(device_id=key, path=path, version=version)
        else:
            raise Invalid
    except ValueError:
        raise Invalid from None
    source, rows = await threads.list(selected, cursor, limit + 1)
    return CommentPage(
        items=[_reply(row) for row in rows[:limit]],
        revision=source.revision,
        next_cursor=rows[limit - 1].row.id if len(rows) > limit else None,
    )


@router.post("", status_code=201, response_model=Receipt, openapi_extra=_WRITE)
async def create_comment(
    threads: Threads, body: CreateComment, found: Found, idem: IdempotentRequest
) -> Response:
    if saved := await idem.replay(threads.lib.ctx, body.model_dump(mode="json")):
        return saved
    source = await threads.sources.load(
        body.target,
        text=bool(body.anchor and body.anchor.kind in ("text", "yjs")),
        probe=bool(body.anchor),
    )

    async def save(work: UnitOfWork | None) -> WriteResponse:
        if body.bot_id:
            await available_bot(found.bots, threads, source, body.bot_id, work)
        row = await threads.create(
            body.target,
            body.body,
            body.anchor,
            replacement=body.replacement,
            thread_root=body.thread_root,
            mention=body.bot_id,
            prepared=source,
            work=work,
        )
        return _receipt(row, 201)

    return await idem.execute(threads.lib.ctx, body.model_dump(mode="json"), save)


async def _change(
    threads: Threads, key: UUID, action: Action, body: Revision, idem: IdempotentRequest
) -> Response:
    payload = body.model_dump(mode="json")
    if saved := await idem.replay(threads.lib.ctx, payload, resume=action == "accept"):
        return saved

    async def reserve(operation: Commit) -> Comment:
        return await idem.reserve(threads.lib.ctx, payload, operation)

    commit = await threads.prepare_change(
        key,
        body.version,
        action,
        body=body.body if isinstance(body, Edit) else None,
        replacement=body.replacement if isinstance(body, Edit) else None,
        revision=body.revision if isinstance(body, Accept) else None,
        start=body.start if isinstance(body, Accept) else None,
        reserve=reserve,
    )

    async def save(work: UnitOfWork | None) -> WriteResponse:
        updated = await commit(work)
        return WriteResponse(204, None) if action == "delete" else _receipt(updated)

    return await idem.execute(threads.lib.ctx, payload, save, resume=action == "accept")


@router.patch("/{comment_id}", response_model=Receipt, openapi_extra=_WRITE)
async def edit_comment(
    threads: Threads, comment_id: UUID, body: Edit, idem: IdempotentRequest
) -> Response:
    return await _change(threads, comment_id, "edit", body, idem)


@router.post("/{comment_id}/resolve", response_model=Receipt, openapi_extra=_WRITE)
async def resolve_comment(
    threads: Threads, comment_id: UUID, body: Revision, idem: IdempotentRequest
) -> Response:
    return await _change(threads, comment_id, "resolve", body, idem)


@router.post(
    "/{comment_id}/accept",
    response_model=Receipt,
    openapi_extra={**_WRITE, "x-mantle-confirm-device": "files.write"},
)
async def accept_comment(
    request: Request, threads: Threads, comment_id: UUID, body: Accept, idem: IdempotentRequest
) -> Response:
    async with request.app.state.library_slots:
        return await _change(threads, comment_id, "accept", body, idem)


@router.post("/{comment_id}/reject", response_model=Receipt, openapi_extra=_WRITE)
async def reject_comment(
    threads: Threads, comment_id: UUID, body: Revision, idem: IdempotentRequest
) -> Response:
    return await _change(threads, comment_id, "reject", body, idem)


@router.delete("/{comment_id}", status_code=204, openapi_extra=_WRITE)
async def delete_comment(
    threads: Threads,
    comment_id: UUID,
    version: Annotated[int, Query(ge=1)],
    idem: IdempotentRequest,
) -> Response:
    return await _change(threads, comment_id, "delete", Revision(version=version), idem)
