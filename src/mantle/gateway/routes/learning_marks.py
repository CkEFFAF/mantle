"""Annotations, edit suggestions and additions over HTTP (m31 §3.2, §4.7; L-06)."""

from datetime import datetime
from typing import Annotated, Literal, NoReturn, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.marks import MAX_ANSWER, Marks
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_marks import PostgresMarkStore
from mantle.substrate.learning_marks_protocol import Addition, Annotation, Edit
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(prefix="/v1/learning", tags=["learning"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "Already decided, or the text moved on"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_RW = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnnotationReply(_Body):
    id: UUID
    book_id: UUID
    anchor: JsonObject
    kind: str
    color: str
    body: str
    ink: list[JsonObject]
    replies: list[JsonObject]
    section_revision: int
    orphaned: bool
    version: int
    created_at: datetime | None


class AnnotationBody(_Body):
    expected_revision: int = Field(ge=1, le=2147483647, strict=True)
    anchor: JsonObject
    kind: Literal["highlight", "comment", "ink", "pin"]
    color: Literal["yellow", "green", "wavy"] = "yellow"
    body: str = Field(default="", max_length=2000)
    ink: list[JsonObject] = Field(default_factory=list, max_length=50)


class ReplyBody(_Body):
    version: int = Field(ge=1)
    text: str | None = Field(default=None, min_length=1, max_length=1000)
    message_id: UUID | None = None
    """File a bot's finished answer instead: its text and author are read from the message."""

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if (self.text is None) == (self.message_id is None):
            raise ValueError("Send a text or a message_id")
        return self


class CommentBody(_Body):
    version: int = Field(ge=1, le=2147483647, strict=True)
    body: str = Field(min_length=1, max_length=2000)


class EditReply(_Body):
    id: UUID
    section_id: UUID
    section_revision: int | None
    block_idx: int
    original: JsonObject
    edited: str
    source: str
    instruction: str | None
    reason: str
    auto: bool
    state: str
    decided_at: datetime | None


class RevisionBody(_Body):
    expected_revision: int = Field(ge=1, le=2147483647, strict=True)


class EditBody(RevisionBody):
    block_idx: int = Field(ge=0, le=63, strict=True)
    edited: str = Field(min_length=1, max_length=4000)
    reason: str = Field(default="", max_length=300)
    instruction: str | None = Field(default=None, max_length=207)


class DecideBody(RevisionBody):
    action: Literal["keep", "revert", "dismiss"]


class AdditionReply(_Body):
    id: UUID
    section_id: UUID
    section_revision: int | None
    note_id: UUID | None
    after_block_idx: int
    text: str
    state: str
    created_at: datetime | None


class SectionChangesReply(_Body):
    section_id: UUID
    section_revision: int
    edits: list[EditReply]
    additions: list[AdditionReply]


class ChapterChangesReply(_Body):
    sections: list[SectionChangesReply]


class AdditionBody(RevisionBody):
    after_block_idx: int = Field(ge=-1, le=63, strict=True)
    text: str = Field(min_length=1, max_length=2000)


class FileBody(RevisionBody):
    state: Literal["body", "note"]


def _annotation(a: Annotation) -> AnnotationReply:
    return AnnotationReply(
        id=a.id,
        book_id=a.book_id,
        anchor=a.anchor,
        kind=a.kind,
        color=a.color,
        body=a.body,
        ink=list(a.ink),
        replies=list(a.replies),
        section_revision=a.section_revision,
        orphaned=a.orphaned,
        version=a.version,
        created_at=a.created_at,
    )


def _edit(e: Edit) -> EditReply:
    return EditReply(
        id=e.id,
        section_id=e.section_id,
        section_revision=e.section_revision,
        block_idx=e.block_idx,
        original=e.original,
        edited=e.edited,
        source=e.source,
        instruction=e.instruction,
        reason=e.reason,
        auto=e.auto,
        state=e.state,
        decided_at=e.decided_at,
    )


def _addition(a: Addition) -> AdditionReply:
    return AdditionReply(
        id=a.id,
        section_id=a.section_id,
        section_revision=a.section_revision,
        note_id=a.note_id,
        after_block_idx=a.after_block_idx,
        text=a.text,
        state=a.state,
        created_at=a.created_at,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, LearningConflict):
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Already decided, or the text moved on", status_code=409
        ) from None
    if isinstance(error, InvalidLearning):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (LearningNotFound, LearningConflict, InvalidLearning, ValueError)


def build_marks(database: Database, clock: Clock, ids: IdSource) -> Marks:
    return Marks(PostgresMarkStore(database), PostgresContentStore(database), ids, clock.now)


async def marks(request: Request) -> Marks:
    clock: Clock = request.app.state.learning_clock
    return build_marks(await identity_database(request), clock, request.app.state.learning_ids)


Service = Annotated[Marks, Depends(marks)]


@router.get("/books/{book_id}/annotations", openapi_extra=_RW, responses=_ERRORS)
async def list_annotations(
    book_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> list[AnnotationReply]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return [
            _annotation(a) for a in await service.store.annotations(principal.tenant(), book_id)
        ]
    except _HANDLED as error:
        _fail(error)


@router.post("/books/{book_id}/annotations", status_code=201, openapi_extra=_RW, responses=_ERRORS)
async def annotate(
    book_id: UUID, body: AnnotationBody, principal: BrowserPrincipal, service: Service
) -> AnnotationReply:
    try:
        made = await service.annotate(
            principal.tenant(),
            book_id,
            body.anchor,
            body.kind,
            color=body.color,
            body=body.body,
            ink=tuple(body.ink),
            expected_revision=body.expected_revision,
        )
    except _HANDLED as error:
        _fail(error)
    return _annotation(made)


@router.post(
    "/books/{book_id}/annotations/{annotation_id}/replies", openapi_extra=_RW, responses=_ERRORS
)
async def reply(
    book_id: UUID,
    annotation_id: UUID,
    body: ReplyBody,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
) -> AnnotationReply:
    ctx = principal.tenant()
    try:
        text, bot = body.text or "", None
        if body.message_id is not None:
            text, bot = await _answer(request, ctx, body.message_id)
        return _annotation(
            await service.reply(ctx, book_id, annotation_id, text, body.version, bot=bot)
        )
    except _HANDLED as error:
        _fail(error)


async def _answer(
    request: Request, ctx: TenantContext, message_id: UUID
) -> tuple[str, tuple[UUID, str]]:
    db = await identity_database(request)
    events = PostgresEventLog(db, request.app.state.learning_clock)
    message = await PostgresConversationStore(db, events).get_message(ctx, message_id)
    if message is None or message.author_kind != "bot" or message.author_id is None:
        raise LearningNotFound
    if message.status != "complete":
        raise LearningConflict(1)
    bot = await PostgresBotStore(db, events).get(ctx, message.author_id)
    if bot is None:
        raise LearningNotFound
    return message.text[:MAX_ANSWER], (bot.id, bot.name)


@router.patch("/books/{book_id}/annotations/{annotation_id}", openapi_extra=_RW, responses=_ERRORS)
async def rewrite_comment(
    book_id: UUID,
    annotation_id: UUID,
    body: CommentBody,
    principal: BrowserPrincipal,
    service: Service,
) -> AnnotationReply:
    try:
        return _annotation(
            await service.rewrite_comment(
                principal.tenant(), book_id, annotation_id, body.body, body.version
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.delete(
    "/annotations/{annotation_id}", status_code=204, openapi_extra=_RW, responses=_ERRORS
)
async def delete_annotation(
    annotation_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    version: Annotated[int, Query(ge=1, le=2147483647)],
) -> Response:
    try:
        await service.store.delete_annotation(principal.tenant(), annotation_id, expected=version)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/chapters/{chapter_id}/changes", openapi_extra=_RW, responses=_ERRORS)
async def chapter_changes(
    chapter_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> ChapterChangesReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        rows = await service.store.changes(principal.tenant(), chapter_id)
    except _HANDLED as error:
        _fail(error)
    return ChapterChangesReply(
        sections=[
            SectionChangesReply(
                section_id=row.section_id,
                section_revision=row.section_revision,
                edits=[_edit(e) for e in row.edits],
                additions=[_addition(a) for a in row.additions],
            )
            for row in rows
        ]
    )


@router.get("/sections/{section_id}/edits", openapi_extra=_RW, responses=_ERRORS)
async def list_edits(
    section_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> list[EditReply]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return [_edit(e) for e in await service.store.edits(principal.tenant(), section_id)]
    except _HANDLED as error:
        _fail(error)


@router.post("/sections/{section_id}/edits", status_code=201, openapi_extra=_RW, responses=_ERRORS)
async def suggest_edit(
    section_id: UUID, body: EditBody, principal: BrowserPrincipal, service: Service
) -> EditReply:
    try:
        return _edit(
            await service.suggest(
                principal.tenant(),
                section_id,
                body.block_idx,
                body.edited,
                reason=body.reason,
                instruction=body.instruction,
                expected_revision=body.expected_revision,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.post("/edits/{edit_id}/decide", openapi_extra=_RW, responses=_ERRORS)
async def decide_edit(
    edit_id: UUID, body: DecideBody, principal: BrowserPrincipal, service: Service
) -> EditReply:
    try:
        return _edit(
            await service.decide(
                principal.tenant(), edit_id, body.action, expected_revision=body.expected_revision
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.get("/sections/{section_id}/additions", openapi_extra=_RW, responses=_ERRORS)
async def list_additions(
    section_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> list[AdditionReply]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return [_addition(a) for a in await service.store.additions(principal.tenant(), section_id)]
    except _HANDLED as error:
        _fail(error)


@router.post(
    "/sections/{section_id}/additions", status_code=201, openapi_extra=_RW, responses=_ERRORS
)
async def add(
    section_id: UUID, body: AdditionBody, principal: BrowserPrincipal, service: Service
) -> AdditionReply:
    try:
        return _addition(
            await service.add(
                principal.tenant(),
                section_id,
                body.after_block_idx,
                body.text,
                expected_revision=body.expected_revision,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.post(
    "/sections/{section_id}/additions/{addition_id}/file", openapi_extra=_RW, responses=_ERRORS
)
async def file_addition(
    section_id: UUID,
    addition_id: UUID,
    body: FileBody,
    principal: BrowserPrincipal,
    service: Service,
) -> AdditionReply:
    try:
        return _addition(
            await service.file(
                principal.tenant(),
                section_id,
                addition_id,
                body.state,
                expected_revision=body.expected_revision,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.delete("/additions/{addition_id}", status_code=204, openapi_extra=_RW, responses=_ERRORS)
async def delete_addition(
    addition_id: UUID, principal: BrowserPrincipal, service: Service
) -> Response:
    try:
        await service.store.delete_addition(principal.tenant(), addition_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


def edit_suggester(database: Database, clock: Clock, ids: IdSource):  # type: ignore[no-untyped-def]
    """The callable behind ``learning.edit.suggest``: suggestions only, never kept by the bot."""
    service = build_marks(database, clock, ids)

    async def suggest(ctx: TenantContext, args: JsonObject, author: str) -> str:
        try:
            made = await service.suggest(
                ctx,
                UUID(str(args.get("section_id"))),
                int(str(args.get("block_idx", 0))),
                str(args.get("edited", "")),
                source=f"agent:{author}"[:80],
                reason=str(args.get("reason", ""))[:300],
                auto=bool(args.get("auto", False)),
            )
        except ValueError:
            raise InvalidLearning("edit") from None
        return f"已提交修改建议（第 {made.block_idx + 1} 块），等用户决定。"

    return suggest
