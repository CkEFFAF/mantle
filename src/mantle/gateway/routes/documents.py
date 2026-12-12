"""Session-only collaboration. Snapshot reads by automation use library grants."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.principal import PrincipalKind
from mantle.files.documents import Documents, Snapshot
from mantle.substrate.library_protocol import Document, DocumentFormat, Item
from mantle.substrate.protocol import UnitOfWork

from ..authentication import CurrentPrincipal
from ..idempotency import IdempotentRequest, WriteResponse
from .library import _ERRORS, _READ, _WRITE, Limit, Name, Scope, Service

router = APIRouter(prefix="/v1/documents", tags=["documents"])


class NewDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_id: Scope
    name: Name
    format: DocumentFormat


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


def _documents(principal: CurrentPrincipal, lib: Service) -> Documents:
    if principal.kind is not PrincipalKind.SESSION:
        raise MantleError(ErrorCode.FORBIDDEN, "A browser session is required", status_code=403)
    return Documents(lib)


ServiceDocs = Annotated[Documents, Depends(_documents)]


async def _publish(
    docs: Documents, plan: Snapshot, idem: IdempotentRequest, body: NewDocument | None = None
) -> Response:
    async def commit(work: UnitOfWork | None) -> WriteResponse:
        reply = _reply(*await docs.publish(plan, work))
        return WriteResponse(201 if body else 200, reply.model_dump(mode="json"))

    return await idem.execute(docs.lib.ctx, body.model_dump(mode="json") if body else {}, commit)


@router.get("", responses=_ERRORS, openapi_extra=_READ)
async def list_documents(
    docs: ServiceDocs, scope_id: Scope, cursor: UUID | None = None, limit: Limit = 100
) -> DocumentPage:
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
    request: Request, docs: ServiceDocs, body: NewDocument, idem: IdempotentRequest
) -> Response:
    async with request.app.state.library_slots:
        plan = await docs.create(body.scope_id, body.name, body.format)
    return await _publish(docs, plan, idem, body)


@router.get("/{document_id}", responses=_ERRORS, openapi_extra=_READ)
async def open_document(document_id: UUID, docs: ServiceDocs) -> DocumentReply:
    return _reply(*await docs.get(document_id))


@router.post(
    "/{document_id}/snapshot", response_model=DocumentReply, responses=_ERRORS, openapi_extra=_WRITE
)
async def snapshot_document(
    request: Request, document_id: UUID, docs: ServiceDocs, idem: IdempotentRequest
) -> Response:
    async with request.app.state.library_slots:
        plan = await docs.prepare(document_id)
    return await _publish(docs, plan, idem)
