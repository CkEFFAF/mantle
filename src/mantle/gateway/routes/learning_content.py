"""Learning content over HTTP (m31 §3.2; L-03): shelf, books, chapters, sections, review, notes."""

from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.content import Library
from mantle.runtime.learning_tools import ChapterText, WriteSection
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_content_protocol import (
    Book,
    BookStatus,
    Chapter,
    ChapterStatus,
    Depth,
    Goal,
    Note,
    NoteFrom,
    Review,
    Section,
)
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound
from mantle.substrate.learning_sites import PostgresSiteStore

from ..authentication import BrowserPrincipal, identity_database
from ..learning_pipeline import Pipeline
from .duties import preflight, services, submit_learning

router = APIRouter(prefix="/v1/learning", tags=["learning"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The item changed or is not in that state"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BookReply(_Body):
    id: UUID
    space_id: UUID
    title: str
    goal: Goal
    depth: Depth
    desc: str
    status: BookStatus
    version: int
    created_at: datetime | None


class ChapterReply(_Body):
    id: UUID
    book_id: UUID
    idx: int
    title: str
    node_ids: list[UUID]
    status: ChapterStatus
    outline: JsonObject
    read_minutes: int
    finalized_snapshot: JsonObject | None
    version: int


class SectionReply(_Body):
    id: UUID
    chapter_id: UUID
    idx: int
    title: str
    blocks: list[JsonObject]
    authors: list[JsonObject]
    review: Review
    feedback: str
    rewrites: int
    revision: int
    read_at: datetime | None
    version: int


class BookDetail(_Body):
    book: BookReply
    chapters: list[ChapterReply]


class ChapterDetail(_Body):
    chapter: ChapterReply
    sections: list[SectionReply]


class BookBody(_Body):
    space_id: UUID
    title: str = Field(min_length=1, max_length=80)
    goal: Goal = "hobby"
    depth: Depth = "system"
    desc: str = Field(default="", max_length=400)


class BookPatch(_Body):
    version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=80)
    archived: bool | None = None


class ApproveBody(_Body):
    version: int = Field(ge=1)
    writer: UUID | None = None
    """Run writing privately. A legacy chat ID only verifies membership."""
    chat: UUID | None = None


class ReopenBody(_Body):
    version: int = Field(ge=1)


class ApproveReply(_Body):
    chapter: ChapterReply
    task_id: UUID | None


class ReviewBody(_Body):
    version: int = Field(ge=1)
    state: Literal["ok", "wrong"]
    feedback: str = Field(default="", max_length=500)


class RewriteBody(_Body):
    writer: UUID
    chat: UUID | None = None


class FinalizeBody(_Body):
    version: int = Field(ge=1)
    confirm: bool = False
    section_versions: dict[UUID, Annotated[int, Field(strict=True, ge=1)]] = Field(
        default_factory=dict, max_length=20
    )


class RevisionReply(_Body):
    revision: int
    source: str
    created_at: datetime
    blocks: list[JsonObject]


class NoteReply(_Body):
    id: UUID
    space_id: UUID
    title: str
    body: str
    origin: NoteFrom
    public: bool
    version: int
    created_at: datetime | None


class NoteBody(_Body):
    space_id: UUID
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(default="", max_length=20000)
    origin: NoteFrom = "manual"


class NotePatch(_Body):
    version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    body: str | None = Field(default=None, max_length=20000)
    public: bool | None = None
    """May appear on a site of the same space, once its owner publishes with notes."""


class TaskReply(_Body):
    task_id: UUID


def _book(b: Book) -> BookReply:
    return BookReply(
        id=b.id,
        space_id=b.space_id,
        title=b.title,
        goal=b.goal,
        depth=b.depth,
        desc=b.desc,
        status=b.status,
        version=b.version,
        created_at=b.created_at,
    )


def _chapter(c: Chapter) -> ChapterReply:
    return ChapterReply(
        id=c.id,
        book_id=c.book_id,
        idx=c.idx,
        title=c.title,
        node_ids=list(c.node_ids),
        status=c.status,
        outline=c.outline,
        read_minutes=c.read_minutes,
        finalized_snapshot=c.finalized_snapshot,
        version=c.version,
    )


def _section(s: Section) -> SectionReply:
    return SectionReply(
        id=s.id,
        chapter_id=s.chapter_id,
        idx=s.idx,
        title=s.title,
        blocks=list(s.blocks),
        authors=list(s.authors),
        review=s.review,
        feedback=s.feedback,
        rewrites=s.rewrites,
        revision=s.revision,
        read_at=s.read_at,
        version=s.version,
    )


def _note(n: Note) -> NoteReply:
    return NoteReply(
        id=n.id,
        space_id=n.space_id,
        title=n.title,
        body=n.body,
        origin=n.origin,
        public=n.public,
        version=n.version,
        created_at=n.created_at,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, LearningConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The item changed or is not in that state",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidLearning):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (LearningNotFound, LearningConflict, InvalidLearning)


async def library(request: Request) -> Library:
    database = await identity_database(request)
    clock: Clock = request.app.state.learning_clock
    return Library(
        PostgresContentStore(database),
        PostgresLearningStore(database),
        request.app.state.learning_ids,
        clock.now,
    )


Service = Annotated[Library, Depends(library)]


@router.get("/shelf", openapi_extra=_READ, responses=_ERRORS)
async def shelf(
    response: Response, principal: BrowserPrincipal, service: Service, space: UUID | None = None
) -> list[BookReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_book(b) for b in await service.content.books(principal.tenant(), space)]


@router.post("/books", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_book(body: BookBody, principal: BrowserPrincipal, service: Service) -> BookDetail:
    try:
        book, chapters = await service.create_book(
            principal.tenant(),
            body.space_id,
            body.title,
            goal=body.goal,
            depth=body.depth,
            desc=body.desc,
        )
    except _HANDLED as error:
        _fail(error)
    return BookDetail(book=_book(book), chapters=[_chapter(c) for c in chapters])


@router.get("/books/{book_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_book(
    book_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> BookDetail:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    try:
        book = await service.content.get_book(ctx, book_id)
        chapters = await service.content.chapters(ctx, book_id)
    except _HANDLED as error:
        _fail(error)
    return BookDetail(book=_book(book), chapters=[_chapter(c) for c in chapters])


@router.patch("/books/{book_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_book(
    book_id: UUID,
    body: BookPatch,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
) -> BookReply:
    """Rename, put away or bring back. Putting a book away stops its work and its public page."""
    ctx = principal.tenant()
    try:
        current = await service.content.get_book(ctx, book_id)
        # Unarchiving recomputes actual progress under the book lock in the store.
        status: BookStatus = current.status
        if body.archived is not None:
            status = "archived" if body.archived else "awaiting_approval"
        changed = replace(current, title=body.title or current.title, status=status)
        saved = await service.content.save_book(ctx, changed, service.now(), expected=body.version)
        if body.archived:
            await Pipeline(await services(request)).pause(ctx, book_id)
            await PostgresSiteStore(await identity_database(request)).revoke(
                ctx, book_id, service.now()
            )
        return _book(saved)
    except _HANDLED as error:
        _fail(error)


@router.delete("/books/{book_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_book(book_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    """For good, with its chapters, marks and exams. Only a book that was put away first."""
    try:
        await service.content.delete_book(principal.tenant(), book_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/chapters/{chapter_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_chapter(
    chapter_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> ChapterDetail:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    try:
        chapter = await service.content.get_chapter(ctx, chapter_id)
        sections = await service.content.sections(ctx, chapter_id)
    except _HANDLED as error:
        _fail(error)
    return ChapterDetail(chapter=_chapter(chapter), sections=[_section(s) for s in sections])


@router.post("/chapters/{chapter_id}/outline/approve", openapi_extra=_WRITE, responses=_ERRORS)
async def approve_outline(
    chapter_id: UUID,
    body: ApproveBody,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
) -> ApproveReply:
    ctx = principal.tenant()
    bot = (
        await preflight(request, ctx, "learning.write", body.writer, body.chat)
        if body.writer
        else None
    )
    try:
        chapter = await service.approve_outline(ctx, chapter_id, body.version)
    except _HANDLED as error:
        _fail(error)
    task_id = (
        await submit_learning(request, ctx, "learning.write", chapter_id, bot) if bot else None
    )
    return ApproveReply(chapter=_chapter(chapter), task_id=task_id)


@router.post("/chapters/{chapter_id}/reopen", openapi_extra=_WRITE, responses=_ERRORS)
async def reopen_chapter(
    chapter_id: UUID, body: ReopenBody, principal: BrowserPrincipal, service: Service
) -> ChapterReply:
    """Take back an approval so the chapter, or an outline not written yet, can be sent back."""
    try:
        return _chapter(await service.reopen(principal.tenant(), chapter_id, body.version))
    except _HANDLED as error:
        _fail(error)


@router.post("/sections/{section_id}/review", openapi_extra=_WRITE, responses=_ERRORS)
async def review_section(
    section_id: UUID, body: ReviewBody, principal: BrowserPrincipal, service: Service
) -> SectionReply:
    try:
        return _section(
            await service.review(
                principal.tenant(), section_id, body.state, body.feedback, body.version
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.post(
    "/sections/{section_id}/rewrite",
    status_code=201,
    openapi_extra=_WRITE,
    responses={**_ERRORS, 429: {"model": ErrorEnvelope, "description": "Rewrite limit reached"}},
)
async def rewrite_section(
    section_id: UUID,
    body: RewriteBody,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
) -> TaskReply:
    """Ask the writer to rewrite one section by the user's feedback."""
    ctx = principal.tenant()
    bot = await preflight(request, ctx, "learning.rewrite", body.writer, body.chat)
    task_id = await submit_learning(request, ctx, "learning.rewrite", section_id, bot)
    return TaskReply(task_id=task_id)


@router.post("/chapters/{chapter_id}/finalize", openapi_extra=_WRITE, responses=_ERRORS)
async def finalize_chapter(
    chapter_id: UUID, body: FinalizeBody, principal: BrowserPrincipal, service: Service
) -> ChapterReply:
    try:
        return _chapter(
            await service.finalize(
                principal.tenant(),
                chapter_id,
                body.version,
                confirm=body.confirm,
                section_versions=body.section_versions,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.post("/sections/{section_id}/read", openapi_extra=_WRITE, responses=_ERRORS)
async def read_section(
    section_id: UUID, principal: BrowserPrincipal, service: Service
) -> SectionReply:
    try:
        return _section(await service.mark_read(principal.tenant(), section_id))
    except _HANDLED as error:
        _fail(error)


@router.get("/sections/{section_id}/revisions", openapi_extra=_READ, responses=_ERRORS)
async def section_revisions(
    section_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> list[RevisionReply]:
    response.headers["Cache-Control"] = "no-store"
    try:
        found = await service.content.revisions(principal.tenant(), section_id)
    except _HANDLED as error:
        _fail(error)
    return [
        RevisionReply(
            revision=r.revision, source=r.source, created_at=r.created_at, blocks=list(r.blocks)
        )
        for r in found
    ]


@router.get("/notes", openapi_extra=_READ, responses=_ERRORS)
async def list_notes(
    response: Response, principal: BrowserPrincipal, service: Service, space: UUID | None = None
) -> list[NoteReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_note(n) for n in await service.content.notes(principal.tenant(), space)]


@router.post("/notes", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_note(body: NoteBody, principal: BrowserPrincipal, service: Service) -> NoteReply:
    note = Note(service.new_id(), body.space_id, body.title.strip(), body.body, body.origin)
    try:
        return _note(await service.content.save_note(principal.tenant(), note, service.now()))
    except _HANDLED as error:
        _fail(error)


@router.patch("/notes/{note_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_note(
    note_id: UUID, body: NotePatch, principal: BrowserPrincipal, service: Service
) -> NoteReply:
    ctx = principal.tenant()
    try:
        current = await service.content.get_note(ctx, note_id)
        changed = replace(
            current,
            title=body.title.strip() if body.title is not None else current.title,
            body=body.body if body.body is not None else current.body,
            public=body.public if body.public is not None else current.public,
        )
        return _note(
            await service.content.save_note(ctx, changed, service.now(), expected=body.version)
        )
    except _HANDLED as error:
        _fail(error)


@router.delete("/notes/{note_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_note(
    note_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    version: Annotated[int, Query(ge=1, le=2147483647)],
) -> Response:
    try:
        await service.content.delete_note(principal.tenant(), note_id, expected=version)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


def content_callables(
    database: Database, clock: Clock, ids: IdSource
) -> tuple[ChapterText, WriteSection]:
    """The chapter-brief and section-write callables for the learning bot tools."""
    service = Library(
        PostgresContentStore(database), PostgresLearningStore(database), ids, clock.now
    )

    async def chapter_text(ctx: TenantContext, chapter_id: UUID) -> str:
        return await service.writing_brief(ctx, await service.content.get_chapter(ctx, chapter_id))

    async def write_section(
        ctx: TenantContext, chapter_id: UUID, idx: int, title: str, blocks: JsonValue, author: str
    ) -> str:
        saved = await service.write_section(ctx, chapter_id, idx, title, blocks, author)
        return (
            f"已写入第 {saved.idx + 1} 节「{saved.title}」（第 {saved.revision} 版），等用户审核。"
        )

    return chapter_text, write_section
