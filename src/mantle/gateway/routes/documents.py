"""Collaboration. A token needs a documents grant: a library grant reads saved versions only."""

import asyncio
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.grants import GrantOperation
from mantle.files.documents import Documents, Snapshot, document_text
from mantle.substrate.library_protocol import Document, DocumentFormat, Invalid, Item
from mantle.substrate.protocol import UnitOfWork

from ..authentication import CurrentPrincipal, authorize_scope
from ..idempotency import IdempotentRequest, WriteResponse
from .library import _ERRORS, _READ, _WRITE, Limit, Name, Scope, Service

router = APIRouter(prefix="/v1/documents", tags=["documents"])
MAX_TEXT = 200_000


class NewDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_id: Scope
    name: Name
    format: DocumentFormat
    text: str = Field(default="", max_length=MAX_TEXT, description="Markdown to start with")


class DocumentText(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seq: int = Field(ge=0, description="The revision the text was read from")
    text: str = Field(max_length=MAX_TEXT)


class DocumentEntry(BaseModel):
    id: UUID
    name: str
    scope_id: str
    format: DocumentFormat


class DocumentPage(BaseModel):
    items: list[DocumentEntry]
    next_cursor: UUID | None


class DocumentReply(DocumentEntry):
    library_item_id: UUID
    snapshot_version_id: UUID
    snapshot_seq: int
    seq: int
    updated_at: datetime


class DocumentContent(DocumentReply):
    text: str | None = Field(description="The Markdown at ``seq``; null for rich text")


def _lines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\x00", "")


def _reply(item: Item, row: Document) -> DocumentReply:
    return DocumentReply(
        id=row.id,
        name=item.name,
        scope_id=item.scope_id,
        format=row.format,
        library_item_id=item.id,
        snapshot_version_id=row.snapshot_version_id,
        snapshot_seq=row.snapshot_seq,
        seq=row.seq,
        updated_at=row.updated_at,
    )


def _documents(lib: Service) -> Documents:
    return Documents(lib)


async def _authorize(
    request: Request, principal: CurrentPrincipal, scope: str, *, write: bool = False
) -> None:
    operation = GrantOperation.DOCUMENTS_WRITE if write else GrantOperation.DOCUMENTS_READ
    await authorize_scope(request, principal, operation, scope)


async def _open(
    document_id: UUID, request: Request, principal: CurrentPrincipal, lib: Service
) -> tuple[Item, Document]:
    item, row = await Documents(lib).get(document_id)
    await _authorize(request, principal, item.scope_id, write=request.method != "GET")
    return item, row


ServiceDocs = Annotated[Documents, Depends(_documents)]
Opened = Annotated[tuple[Item, Document], Depends(_open)]


async def _publish(
    docs: Documents, plan: Snapshot, idem: IdempotentRequest, body: NewDocument | None = None
) -> Response:
    async def commit(work: UnitOfWork | None) -> WriteResponse:
        reply = _reply(*await docs.publish(plan, work))
        return WriteResponse(201 if body else 200, reply.model_dump(mode="json"))

    return await idem.execute(docs.lib.ctx, body.model_dump(mode="json") if body else {}, commit)


@router.get("", responses=_ERRORS, openapi_extra=_READ)
async def list_documents(
    request: Request,
    principal: CurrentPrincipal,
    docs: ServiceDocs,
    scope_id: Scope,
    cursor: UUID | None = None,
    limit: Limit = 100,
) -> DocumentPage:
    await _authorize(request, principal, scope_id)
    rows = await docs.list(scope_id, cursor, limit + 1)
    return DocumentPage(
        items=[
            DocumentEntry(id=i.id, scope_id=i.scope_id, name=i.name, format=f)
            for i, f in rows[:limit]
        ],
        next_cursor=rows[limit - 1][0].id if len(rows) > limit else None,
    )


@router.post(
    "", status_code=201, response_model=DocumentReply, responses=_ERRORS, openapi_extra=_WRITE
)
async def create_document(
    request: Request,
    principal: CurrentPrincipal,
    docs: ServiceDocs,
    body: NewDocument,
    idem: IdempotentRequest,
) -> Response:
    await _authorize(request, principal, body.scope_id, write=True)
    async with request.app.state.library_slots:
        plan = await docs.create(body.scope_id, body.name, body.format, _lines(body.text))
    return await _publish(docs, plan, idem, body)


@router.get("/{document_id}", responses=_ERRORS, openapi_extra=_READ)
async def open_document(opened: Opened) -> DocumentReply:
    return _reply(*opened)


@router.get("/{document_id}/text", responses=_ERRORS, openapi_extra=_READ)
async def read_document(opened: Opened) -> DocumentContent:
    """The text as it is now, with the revision a later write has to name."""
    _, row = opened
    text = await asyncio.to_thread(document_text, row) if row.format == "markdown" else None
    return DocumentContent(**_reply(*opened).model_dump(), text=text)


@router.put(
    "/{document_id}/text", response_model=DocumentReply, responses=_ERRORS, openapi_extra=_WRITE
)
async def write_document(
    request: Request,
    document_id: UUID,
    docs: ServiceDocs,
    opened: Opened,
    body: DocumentText,
    idem: IdempotentRequest,
) -> Response:
    """Replace the Markdown and publish it, unless someone changed the document since."""
    text = _lines(body.text)
    if opened[1].format != "markdown":
        raise Invalid
    async with request.app.state.library_slots:
        digest = await docs.stage(text.encode())

    async def commit(work: UnitOfWork | None) -> WriteResponse:
        reply = _reply(*await docs.write(document_id, body.seq, text, digest, work))
        return WriteResponse(200, reply.model_dump(mode="json"))

    return await idem.execute(docs.lib.ctx, body.model_dump(mode="json"), commit)


@router.post(
    "/{document_id}/snapshot", response_model=DocumentReply, responses=_ERRORS, openapi_extra=_WRITE
)
async def snapshot_document(
    request: Request,
    document_id: UUID,
    docs: ServiceDocs,
    opened: Opened,
    idem: IdempotentRequest,
) -> Response:
    async with request.app.state.library_slots:
        plan = await docs.prepare(document_id)
    return await _publish(docs, plan, idem)
