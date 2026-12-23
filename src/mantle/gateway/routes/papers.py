"""Papers over HTTP (m33 §3.2, 0013 §7.2): import, read, mark, ask and hand work to a bot."""

from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, StringConstraints

from mantle.auth.principal import background_tenant
from mantle.auth.throttle import AttemptLimits
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.files.objects import BlobStore, Staging
from mantle.files.service import Library
from mantle.files.spread import library_backend
from mantle.research.formulas import valid_token
from mantle.research.papers import Papers, SourceFile, question_text, select
from mantle.research.service_checks import ServiceState, check_arxiv, check_formulas
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft, ConversationNotFound
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_copies import PostgresLibraryCopies
from mantle.substrate.library_protocol import LibraryError
from mantle.substrate.papers import PostgresPaperStore
from mantle.substrate.papers_protocol import (
    Block,
    Category,
    InvalidPaper,
    Mark,
    MarkKind,
    Paper,
    PaperConflict,
    PaperNotFound,
    PaperRow,
    ReadingState,
    ReadingStatus,
)
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import bot_workspace_domains

from ..authentication import BrowserPrincipal, identity_database
from .daily_tasks import hand_to_bot, wake_task_dispatch

router = APIRouter(prefix="/v1/papers", tags=["papers"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "Changed meanwhile"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_RW = {"x-mantle-idempotent": False}
# In the order to choose from when nobody picked one.
RESPONDERS = ("paper-reader", "research-partner", "reviewer", "writer", "study-coach")
type Anchor = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9.-]{0,79}$")]
type Clean = Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PaperReply(_Body):
    id: UUID
    title: str
    authors: list[str]
    venue: str
    year: int | None
    arxiv_id: str | None
    doi: str | None
    entry_id: UUID | None
    scope_id: str | None
    page_count: int | None
    parse_status: str
    parse_stage: str
    parse_progress: float
    parse_error: str | None
    parse_attempts: list[JsonObject]
    parser: str | None
    structure_version: int
    assist: JsonObject
    reading_status: str
    version: int
    created_at: datetime | None
    updated_at: datetime | None


class PaperRowReply(PaperReply):
    progress: float
    read_at: datetime | None
    keys: int
    proposed: int
    comments: int
    figure: UUID | None


class CreatedReply(_Body):
    paper: PaperReply
    created: bool


class BlockReply(_Body):
    seq: int
    kind: str
    anchor: str
    text: str
    section_no: str
    level: int
    latex: str | None
    page: int | None
    number: str | None
    caption: str
    cells: JsonValue
    media_id: UUID | None
    confidence: float
    translation: str | None = None


class MarkReplyReply(_Body):
    id: UUID
    author: JsonObject
    body: str
    created_at: datetime | None


class MarkReply(_Body):
    id: UUID
    paper_id: UUID
    anchor: str
    kind: str
    start: int | None
    end: int | None
    quote: str
    category: str | None
    summary: str
    body: str
    status: str
    created_by: JsonObject
    orphaned: bool
    version: int
    created_at: datetime | None
    updated_at: datetime | None
    replies: list[MarkReplyReply]


class NoteReply(MarkReply):
    paper_title: str
    section_no: str


class ReadingReply(_Body):
    last_anchor: str
    progress: float
    updated_at: datetime | None


class DetailReply(_Body):
    paper: PaperReply
    headings: list[BlockReply]
    artifacts: list[BlockReply]
    blocks: int
    text_chars: int
    reading: ReadingReply
    translated: int
    translatable: int


class BlocksReply(_Body):
    structure_version: int
    items: list[BlockReply]
    next: int | None


class HitReply(_Body):
    paper_id: UUID
    title: str
    anchor: str
    section_no: str
    excerpt: str


class CreateBody(_Body):
    link: str | None = Field(default=None, max_length=300)
    entry_id: UUID | None = None
    scope_id: str | None = Field(default=None, max_length=1024)


class EditBody(_Body):
    version: int = Field(ge=1, le=2147483647, strict=True)
    title: Clean | None = Field(default=None, min_length=1, max_length=500)
    authors: list[Annotated[Clean, StringConstraints(max_length=200)]] | None = Field(
        default=None, max_length=100
    )
    venue: Clean | None = Field(default=None, max_length=200)
    year: int | None = Field(default=None, ge=1500, le=2200)
    scope_id: str | None = Field(default=None, max_length=1024)
    reading_status: ReadingStatus | None = None


class MarkBody(_Body):
    anchor: Anchor
    kind: MarkKind
    start: int | None = Field(default=None, ge=0, le=20000)
    end: int | None = Field(default=None, ge=0, le=20000)
    quote: Clean = Field(default="", max_length=2000)
    category: Category | None = None
    summary: Clean = Field(default="", max_length=300)
    body: Clean = Field(default="", max_length=8000)


class MarkEditBody(_Body):
    version: int = Field(ge=1, le=2147483647, strict=True)
    category: Category | None = None
    summary: Clean | None = Field(default=None, max_length=300)
    body: Clean | None = Field(default=None, max_length=8000)
    status: Literal["accepted", "rejected"] | None = None


class ReplyBody(_Body):
    body: Clean = Field(min_length=1, max_length=4000)


class ReadingBody(_Body):
    last_anchor: Anchor | Literal[""] = ""
    progress: float = Field(ge=0, le=1)


class FormulaKeyBody(_Body):
    key: SecretStr | None = Field(max_length=200)


class FormulaKeyReply(BaseModel):
    configured: bool


class ServiceCheckReply(BaseModel):
    status: ServiceState


class AskBody(_Body):
    bot_id: UUID
    anchor: Anchor
    start: int | None = Field(default=None, ge=0, le=20000)
    end: int | None = Field(default=None, ge=0, le=20000)
    quote: Clean = Field(default="", max_length=2000)
    question: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]+$"
        ),
    ]


class DelegateBody(_Body):
    bot_id: UUID
    task: Literal["keys", "translate"]
    anchor: Anchor | None = None  # Translate the next part from here.
    whole: bool = False


class ThreadReply(_Body):
    bot_id: UUID
    conversation_id: UUID
    message_id: UUID


def paper_reply(p: Paper) -> PaperReply:
    return PaperReply(
        id=p.id,
        title=p.title,
        authors=list(p.authors),
        venue=p.venue,
        year=p.year,
        arxiv_id=p.arxiv_id,
        doi=p.doi,
        entry_id=p.entry_id,
        scope_id=p.scope_id,
        page_count=p.page_count,
        parse_status=p.parse_status,
        parse_stage=p.parse_stage,
        parse_progress=p.parse_progress,
        parse_error=p.parse_error,
        parse_attempts=list(p.parse_attempts),
        parser=p.parser,
        structure_version=p.structure_version,
        assist=p.assist,
        reading_status=p.reading_status,
        version=p.version,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


def _row(r: PaperRow) -> PaperRowReply:
    return PaperRowReply(
        **paper_reply(r.paper).model_dump(),
        progress=r.progress,
        read_at=r.read_at,
        keys=r.keys,
        proposed=r.proposed,
        comments=r.comments,
        figure=r.figure,
    )


def _block(b: Block, translation: str | None = None) -> BlockReply:
    return BlockReply(
        seq=b.seq,
        kind=b.kind,
        anchor=b.anchor,
        text=b.text,
        section_no=b.section_no,
        level=b.level,
        latex=b.latex,
        page=b.page,
        number=b.number,
        caption=b.caption,
        cells=b.cells,
        media_id=b.media_id,
        confidence=b.confidence,
        translation=translation,
    )


def _mark(m: Mark) -> MarkReply:
    return MarkReply(
        id=m.id,
        paper_id=m.paper_id,
        anchor=m.anchor,
        kind=m.kind,
        start=m.start,
        end=m.end,
        quote=m.quote,
        category=m.category,
        summary=m.summary,
        body=m.body,
        status=m.status,
        created_by=m.created_by,
        orphaned=m.orphaned,
        version=m.version,
        created_at=m.created_at,
        updated_at=m.updated_at,
        replies=[
            MarkReplyReply(id=r.id, author=r.author, body=r.body, created_at=r.created_at)
            for r in m.replies
        ],
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, PaperConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "Changed meanwhile",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidPaper):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (PaperNotFound, PaperConflict, InvalidPaper)


def build_papers(
    database: Database,
    clock: Clock,
    ids: IdSource,
    *,
    objects: BlobStore | None = None,
    staging: Staging | None = None,
    quota: int = 0,
) -> Papers:
    """``objects`` is present when the library (m4) is on; without it only links are imported."""

    async def load(ctx: TenantContext, entry: UUID, content: bool) -> SourceFile:
        assert objects is not None and staging is not None
        library = Library(
            PostgresLibraryStore(database, clock), objects, staging, ctx, clock, ids, quota
        )
        try:
            item, blob = await library.content(entry)
        except LibraryError:
            raise PaperNotFound from None
        data = None
        if content:
            parts = [part async for part in await library.stream(blob, 0, blob.size)]
            data = b"".join(parts)
        return SourceFile(item.name, blob.sha256, blob.size, data)

    return Papers(
        PostgresPaperStore(database, PostgresEventLog(database, clock)),
        ids,
        clock.now,
        load_file=load if objects is not None else None,
    )


async def papers(request: Request, response: Response) -> Papers:
    response.headers["Cache-Control"] = "no-store"
    state = request.app.state
    return build_papers(
        await identity_database(request),
        state.papers_clock,
        state.papers_ids,
        objects=getattr(state, "library_objects", None),
        staging=getattr(state, "library_staging", None),
        quota=getattr(state, "library_quota", 0),
    )


Service = Annotated[Papers, Depends(papers)]


@router.get("", openapi_extra=_RW, responses=_ERRORS)
async def list_papers(
    principal: BrowserPrincipal,
    service: Service,
    scope_id: Annotated[str | None, Query(max_length=1024)] = None,
    status: ReadingStatus | None = None,
    q: Annotated[str, Query(max_length=200)] = "",
) -> list[PaperRowReply]:
    rows = await service.store.papers(
        principal.tenant(), scope_id=scope_id, status=status, query=q.replace("\x00", "")
    )
    return [_row(r) for r in rows]


@router.post("", status_code=201, openapi_extra=_RW, responses=_ERRORS)
async def create_paper(
    body: CreateBody, principal: BrowserPrincipal, service: Service, response: Response
) -> CreatedReply:
    try:
        paper, created = await service.add(
            principal.tenant(), link=body.link, entry_id=body.entry_id, scope_id=body.scope_id
        )
    except _HANDLED as error:
        _fail(error)
    if not created:
        response.status_code = 200
    return CreatedReply(paper=paper_reply(paper), created=created)


@router.get("/formula-key", openapi_extra=_RW, responses=_ERRORS)
async def formula_key(principal: BrowserPrincipal, service: Service) -> FormulaKeyReply:
    """Whether displayed formulas of a PDF are read as LaTeX. The key itself never comes back."""
    return FormulaKeyReply(
        configured=await service.store.formula_key(principal.tenant()) is not None
    )


@router.put("/formula-key", openapi_extra=_RW, responses=_ERRORS)
async def save_formula_key(
    body: FormulaKeyBody, principal: BrowserPrincipal, service: Service
) -> FormulaKeyReply:
    key = body.key.get_secret_value().strip() if body.key else None
    if key is not None and not valid_token(key):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "The key is not valid",
            status_code=422,
            details={"reason": "key"},
        )
    await service.store.save_formula_key(principal.tenant(), key, service.now())
    return FormulaKeyReply(configured=key is not None)


@router.post("/services/{name}/test", openapi_extra=_RW, responses=_ERRORS)
async def check_service(
    name: Literal["formulas", "arxiv"], principal: BrowserPrincipal, service: Service
) -> ServiceCheckReply:
    """Ask an outside service once. It gets a made-up formula, or a public page's address."""
    if name == "arxiv":
        return ServiceCheckReply(status=await check_arxiv())
    key = await service.store.formula_key(principal.tenant())
    return ServiceCheckReply(status=await check_formulas(key, service.recognize))


@router.get("/notes", openapi_extra=_RW, responses=_ERRORS)
async def list_notes(
    principal: BrowserPrincipal,
    service: Service,
    scope_id: Annotated[str | None, Query(max_length=1024)] = None,
) -> list[NoteReply]:
    rows = await service.store.notes(principal.tenant(), scope_id=scope_id)
    return [
        NoteReply(**_mark(n.mark).model_dump(), paper_title=n.title, section_no=n.section_no)
        for n in rows
    ]


@router.get("/search", openapi_extra=_RW, responses=_ERRORS)
async def search_papers(
    principal: BrowserPrincipal,
    service: Service,
    q: Annotated[str, Query(min_length=1, max_length=200)],
) -> list[HitReply]:
    hits = await service.store.search(principal.tenant(), q.replace("\x00", ""))
    return [
        HitReply(
            paper_id=h.paper_id,
            title=h.title,
            anchor=h.anchor,
            section_no=h.section_no,
            excerpt=h.excerpt,
        )
        for h in hits
    ]


@router.get("/{paper_id}", openapi_extra=_RW, responses=_ERRORS)
async def get_paper(paper_id: UUID, principal: BrowserPrincipal, service: Service) -> DetailReply:
    ctx = principal.tenant()
    try:
        paper = await service.store.get(ctx, paper_id)
        outline = await service.store.outline(ctx, paper_id)
        reading = await service.store.reading_state(ctx, paper_id)
        done, total = await service.store.translated(ctx, paper_id, "zh")
    except _HANDLED as error:
        _fail(error)
    return DetailReply(
        paper=paper_reply(paper),
        headings=[_block(b) for b in outline.headings],
        # The list shows a thumbnail and a caption; a big table arrives with its page of blocks.
        artifacts=[_block(replace(b, cells=None, text=b.text[:200])) for b in outline.artifacts],
        blocks=outline.blocks,
        text_chars=outline.text_chars,
        reading=ReadingReply(
            last_anchor=reading.last_anchor,
            progress=reading.progress,
            updated_at=reading.updated_at,
        ),
        translated=done,
        translatable=total,
    )


@router.patch("/{paper_id}", openapi_extra=_RW, responses=_ERRORS)
async def edit_paper(
    paper_id: UUID, body: EditBody, principal: BrowserPrincipal, service: Service
) -> PaperReply:
    ctx = principal.tenant()
    sent = body.model_dump(exclude_unset=True, exclude={"version"})
    if "authors" in sent:
        sent["authors"] = tuple(sent["authors"] or ())
    for name in ("title", "venue", "authors", "reading_status"):
        if name in sent and sent[name] is None:
            _fail(InvalidPaper(name))
    try:
        paper = await service.store.get(ctx, paper_id)
        saved = await service.store.update(
            ctx, replace(paper, **sent), service.now(), expected=body.version
        )
    except _HANDLED as error:
        _fail(error)
    return paper_reply(saved)


@router.delete("/{paper_id}", status_code=204, openapi_extra=_RW, responses=_ERRORS)
async def delete_paper(paper_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    try:
        await service.store.delete(principal.tenant(), paper_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.post("/{paper_id}/reparse", status_code=202, openapi_extra=_RW, responses=_ERRORS)
async def reparse(paper_id: UUID, principal: BrowserPrincipal, service: Service) -> PaperReply:
    try:
        return paper_reply(
            await service.store.requeue(principal.tenant(), paper_id, service.now(), service.ids())
        )
    except _HANDLED as error:
        _fail(error)


@router.get("/{paper_id}/blocks", openapi_extra=_RW, responses=_ERRORS)
async def list_blocks(
    paper_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    start: Annotated[int, Query(ge=0, le=5000)] = 0,
    limit: Annotated[int, Query(ge=1, le=400)] = 200,
    lang: Literal["zh"] = "zh",
) -> BlocksReply:
    ctx = principal.tenant()
    try:
        paper = await service.store.get(ctx, paper_id)
        rows = await service.store.blocks(ctx, paper_id, start=start, limit=limit)
        done = await service.store.translations(ctx, paper_id, lang, tuple(b.anchor for b in rows))
    except _HANDLED as error:
        _fail(error)
    return BlocksReply(
        structure_version=paper.structure_version,
        items=[_block(b, done.get(b.anchor)) for b in rows],
        next=rows[-1].seq + 1 if len(rows) == limit else None,
    )


@router.get(
    "/{paper_id}/media/{media_id}",
    openapi_extra=_RW,
    responses={**_ERRORS, 200: {"content": {"image/webp": {}}}, 304: {"description": "Unchanged"}},
    response_class=Response,
)
async def get_media(
    paper_id: UUID, media_id: UUID, request: Request, principal: BrowserPrincipal, service: Service
) -> Response:
    # A picture never changes under its id. The browser keeps it, but asks here every time, so a
    # signed-out or different account gets nothing from that copy.
    headers = {
        "ETag": f'"{media_id}"',
        "Cache-Control": "private, no-cache",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    try:
        if request.headers.get("if-none-match") == headers["ETag"]:
            await service.store.get(principal.tenant(), paper_id)
            return Response(status_code=304, headers=headers)
        media = await service.store.media(principal.tenant(), paper_id, media_id)
    except _HANDLED as error:
        _fail(error)
    return Response(media.data, media_type=media.media_type, headers=headers)


@router.put("/{paper_id}/reading-state", status_code=204, openapi_extra=_RW, responses=_ERRORS)
async def save_reading(
    paper_id: UUID, body: ReadingBody, principal: BrowserPrincipal, service: Service
) -> Response:
    try:
        await service.store.save_reading_state(
            principal.tenant(),
            paper_id,
            ReadingState(last_anchor=body.last_anchor, progress=body.progress),
            service.now(),
        )
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/{paper_id}/marks", openapi_extra=_RW, responses=_ERRORS)
async def list_marks(
    paper_id: UUID, principal: BrowserPrincipal, service: Service
) -> list[MarkReply]:
    try:
        return [_mark(m) for m in await service.store.marks(principal.tenant(), paper_id)]
    except _HANDLED as error:
        _fail(error)


@router.post("/{paper_id}/marks", status_code=201, openapi_extra=_RW, responses=_ERRORS)
async def add_mark(
    paper_id: UUID, body: MarkBody, principal: BrowserPrincipal, service: Service
) -> MarkReply:
    if body.kind == "comment" and not body.body.strip():
        _fail(InvalidPaper("body"))
    try:
        return _mark(await service.mark(principal.tenant(), paper_id, **body.model_dump()))
    except _HANDLED as error:
        _fail(error)


@router.patch("/{paper_id}/marks/{mark_id}", openapi_extra=_RW, responses=_ERRORS)
async def edit_mark(
    paper_id: UUID,
    mark_id: UUID,
    body: MarkEditBody,
    principal: BrowserPrincipal,
    service: Service,
) -> MarkReply:
    ctx = principal.tenant()
    try:
        mark = await _own(service, ctx, paper_id, mark_id)
        sent = body.model_dump(exclude_unset=True, exclude={"version"})
        if any(v is None for v in sent.values()):
            raise InvalidPaper("value")
        if "category" in sent and mark.kind != "key":
            raise InvalidPaper("category")
        changed = replace(mark, **sent)
        if mark.kind == "key" and not changed.summary.strip():
            raise InvalidPaper("summary")
        if mark.kind == "comment" and not changed.body.strip():
            raise InvalidPaper("body")
        return _mark(
            await service.store.save_mark(ctx, changed, service.now(), expected=body.version)
        )
    except _HANDLED as error:
        _fail(error)


async def _own(service: Papers, ctx: TenantContext, paper_id: UUID, mark_id: UUID) -> Mark:
    mark = await service.store.get_mark(ctx, mark_id)
    if mark.paper_id != paper_id:
        raise PaperNotFound
    return mark


@router.delete("/{paper_id}/marks/{mark_id}", status_code=204, openapi_extra=_RW, responses=_ERRORS)
async def delete_mark(
    paper_id: UUID, mark_id: UUID, principal: BrowserPrincipal, service: Service
) -> Response:
    ctx = principal.tenant()
    try:
        await _own(service, ctx, paper_id, mark_id)
        await service.store.delete_mark(ctx, mark_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.post(
    "/{paper_id}/marks/{mark_id}/replies", status_code=201, openapi_extra=_RW, responses=_ERRORS
)
async def reply(
    paper_id: UUID,
    mark_id: UUID,
    body: ReplyBody,
    principal: BrowserPrincipal,
    service: Service,
) -> MarkReply:
    ctx = principal.tenant()
    try:
        await _own(service, ctx, paper_id, mark_id)
        return _mark(await service.reply(ctx, mark_id, body.body, {"kind": "user"}))
    except _HANDLED as error:
        _fail(error)


async def _responder(request: Request, ctx: TenantContext, bot_id: UUID) -> Bot:
    db = await identity_database(request)
    bot = await PostgresBotStore(db, PostgresEventLog(db, request.app.state.papers_clock)).get(
        ctx, bot_id
    )
    if (
        bot is None
        or bot.slug not in RESPONDERS
        or "research" not in await bot_workspace_domains(PostgresWorkspaceStore(db), ctx, bot)
    ):
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404)
    if bot.status != "active":
        raise MantleError(ErrorCode.STATE_CONFLICT, "The bot is paused", status_code=409)
    return bot


async def _hand(
    request: Request,
    ctx: TenantContext,
    bot: Bot,
    paper: Paper,
    *,
    title: str,
    text: str,
    brief: str,
    source: str,
) -> ThreadReply:
    """0007 §4.2: a quick thread with this bot, hidden from chat lists unless the user keeps it."""
    state, db = request.app.state, await identity_database(request)
    hub = f"user:{ctx.user_id}/domain:research/project:hub"
    scope = (
        paper.scope_id
        if paper.scope_id in bot.projects
        else hub
        if hub in bot.projects
        else f"user:{ctx.user_id}"
    )
    conversations = PostgresConversationStore(db, PostgresEventLog(db, state.papers_clock))
    try:
        async with db.unit_of_work(ctx) as work:
            thread = await conversations.create(
                ctx,
                ConversationDraft(state.papers_ids(), "quick", str(scope), title[:80], (bot.id,)),
                state.papers_clock.now(),
                work=work,
            )
            message_id, _ = await hand_to_bot(
                request,
                ctx,
                bot_id=bot.id,
                conversation_id=thread.id,
                text=text,
                title=title,
                brief=brief,
                source=source,
                work=work,
            )
    except ConversationNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None
    wake_task_dispatch(request)
    return ThreadReply(bot_id=bot.id, conversation_id=thread.id, message_id=message_id)


async def _limit(request: Request, ctx: TenantContext, family: str, limit: int) -> None:
    db = await identity_database(request)
    limits = AttemptLimits(
        PostgresAuthStore(db),
        request.app.state.secrets.token_hmac_key,
        family=family,
        message="Question limit reached",
    )
    await limits.check(
        "user", ctx.user_id.bytes, request.app.state.papers_clock.now(), minutes=1, limit=limit
    )


_LIMITED: dict[int | str, dict[str, object]] = {**_ERRORS, 429: {"model": ErrorEnvelope}}


@router.post("/{paper_id}/ask", openapi_extra=_RW, responses=_LIMITED)
async def ask(
    paper_id: UUID,
    body: AskBody,
    principal: BrowserPrincipal,
    request: Request,
    service: Service,
) -> ThreadReply:
    ctx = principal.tenant()
    await _limit(request, ctx, "paper-ask", 30)
    try:
        chosen = await select(
            service.store, ctx, paper_id, body.anchor, body.start, body.end, body.quote
        )
    except _HANDLED as error:
        _fail(error)
    bot = await _responder(request, ctx, body.bot_id)
    message, brief = question_text(chosen, body.question)
    return await _hand(
        request,
        ctx,
        bot,
        chosen.paper,
        title=("问一句：" + body.question)[:200],
        text=message,
        brief=brief,
        source="paper.ask",
    )


@router.post("/{paper_id}/delegate", status_code=202, openapi_extra=_RW, responses=_LIMITED)
async def delegate(
    paper_id: UUID,
    body: DelegateBody,
    principal: BrowserPrincipal,
    request: Request,
    service: Service,
) -> PaperReply:
    """Ask a bot for the key points or the translation. Progress is in the paper's ``assist``."""
    ctx = principal.tenant()
    await _limit(request, ctx, "paper-delegate", 12)
    bot = await _responder(request, ctx, body.bot_id)
    try:
        return paper_reply(
            await service.begin(
                ctx,
                paper_id,
                body.task,
                {"bot": bot.name[:80], "bot_id": str(bot.id)},
                anchor=body.anchor,
                whole=body.whole,
            )
        )
    except _HANDLED as error:
        _fail(error)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.papers_clock = clock
    app.state.papers_ids = ids
    app.include_router(router)


def worker_papers(database: Database, config: Settings, clock: Clock, ids: IdSource) -> Papers:
    files = "m4" in config.features

    async def copies() -> PostgresLibraryCopies:
        return PostgresLibraryCopies(database)

    return build_papers(
        database,
        clock,
        ids,
        objects=library_backend(config, copies, clock, background_tenant, wait_s=60)
        if files
        else None,
        staging=Staging(config.storage_path) if files else None,
        quota=config.library_quota_bytes,
    )
