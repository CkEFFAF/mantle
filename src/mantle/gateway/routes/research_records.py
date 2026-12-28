"""Experiment records over HTTP (m32 §4.16): table, figures, inheritance, links.

Reads and writes use the same token grants as the rest of research (``experiments.read`` /
``experiments.write``; browser sessions pass), with browser-only, stepped-up
consent for posting a discussion and creating the resulting task.
"""

from typing import Annotated, Any, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource
from mantle.research.archive import Archive
from mantle.research.records import Records, public_config
from mantle.research.story import Story
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_boards_protocol import BoardNotFound, InvalidBoard
from mantle.substrate.research_code import PostgresCodeCardStore
from mantle.substrate.research_lookup import PostgresResearchLookup
from mantle.substrate.research_lookup_protocol import safe_text
from mantle.substrate.research_protocol import (
    STILL_RUNNING,
    InvalidResearch,
    ResearchConflict,
    ResearchNotFound,
    check_scope,
)
from mantle.substrate.research_records import PostgresExpRecordStore
from mantle.substrate.research_records_protocol import ExpRecordConflict, InvalidExpRecord

from ..authentication import CurrentPrincipal, RecentPrincipal, identity_database, require_grant
from .research import authorize_research_project, check_scope_owner, keep_brief
from .research_boards import build_boards


async def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/v1/research", tags=["research"], dependencies=[Depends(_private)])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Forbidden"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The item changed"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_WRITE = {"x-mantle-idempotent": False}
SdkReader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]
SdkWriter = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SpecBody(_Body):
    spec: dict[str, Any]
    version: int | None = Field(default=None, ge=1, strict=True)
    create_only: bool = Field(default=False, strict=True)


class ScoringBody(_Body):
    """Without ``version`` it is the first ranking; it fails when one is there already."""

    score: dict[str, Any]
    version: int | None = Field(default=None, ge=1, strict=True)


class Expected(_Body):
    """What a metric should do, or the bounds it must keep (0025 §2)."""

    dir: Literal["up", "down", "flat", "hold"] | None = None
    role: Literal["main", "target", "locate", "guard"] | None = None
    min: float | None = Field(default=None, allow_inf_nan=False)
    max: float | None = Field(default=None, allow_inf_nan=False)
    against: str | None = Field(default=None, max_length=16)
    why: str | None = Field(default=None, max_length=200)


type Expectation = Literal["up", "down", "flat", "hold"] | Expected


class Decision(_Body):
    do: Literal["keep", "drop", "retest", "combine"]
    why: str = Field(default="", max_length=300)


class DeriveBody(_Body):
    idea_id: UUID
    parent_id: UUID
    slug: str = Field(min_length=1, max_length=48)
    title: str = Field(min_length=1, max_length=120)
    change_summary: str = Field(default="", max_length=2000)
    overrides: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    rationale: str = Field(default="", max_length=2000)
    """Why: usually what an earlier analysis or discussion concluded."""
    decided_from: list[dict[str, Any]] = Field(default_factory=list, max_length=10)
    hypothesis: str = Field(default="", max_length=1000)
    expect: dict[str, Expectation] = Field(default_factory=dict, max_length=20)


class NotesBody(_Body):
    rationale: str | None = Field(default=None, max_length=2000)
    decided_from: list[dict[str, Any]] | None = Field(default=None, max_length=10)
    hypothesis: str | None = Field(default=None, max_length=1000)
    expect: dict[str, Expectation] | None = Field(default=None, max_length=20)
    analysis: str | None = Field(default=None, max_length=4000)
    decision: Decision | None = None
    version: int | None = Field(default=None, ge=1, strict=True)
    create_only: bool = Field(default=False, strict=True)


class DiscussBody(_Body):
    bot_id: UUID
    conversation_id: UUID
    question: str = Field(min_length=1, max_length=2000)
    variant_id: UUID | None = None


class AttachBody(_Body):
    asset_id: UUID


class FreezeBody(_Body):
    kind: Literal["table", "figure"]
    variant_id: UUID | None = None


class BoardBody(_Body):
    name: str | None = Field(default=None, max_length=120)


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, ExpRecordConflict | ResearchConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The item changed",
            status_code=409,
            details={"current_version": getattr(error, "current", 0)},
        ) from None
    if isinstance(error, InvalidExpRecord | InvalidResearch | InvalidBoard):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid experiment record", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (
    ResearchNotFound,
    ResearchConflict,
    InvalidResearch,
    ExpRecordConflict,
    InvalidExpRecord,
    BoardNotFound,
    InvalidBoard,
    LookupError,
)


async def records(request: Request) -> Records:
    db = await identity_database(request)
    ids: IdSource = request.app.state.research_ids
    clock: Clock = request.app.state.research_clock
    events = PostgresEventLog(db, clock)
    return Records(
        PostgresExpRecordStore(db),
        Archive(PostgresResearchStore(db), ids, clock.now),
        build_boards(db, ids, clock),
        clock.now,
        lookup=PostgresResearchLookup(db),
        library=PostgresLibraryStore(db, clock),
        conversations=PostgresConversationStore(db, events),
        bots=PostgresBotStore(db, events),
        cards=PostgresCodeCardStore(db),
    )


Service = Annotated[Records, Depends(records)]


@router.get("/ideas/{idea_id}/record", responses=_ERRORS)
async def get_record(
    request: Request,
    idea_id: UUID,
    principal: CurrentPrincipal,
    service: Service,
    variant_id: UUID | None = None,
) -> dict[str, Any]:
    """The experiment record: lineage, inherited config (changes first), performance table with
    deltas against the parent, curves, pictures, frozen tables, library documents, backlinks."""
    from .research_sync import reconcile_runs

    ctx = principal.tenant()
    try:
        # Never trigger reconciliation for an unavailable or unrelated object.
        idea = await service.archive.store.get_idea(ctx, idea_id)
        await authorize_research_project(
            request, principal, GrantOperation.EXPERIMENTS_READ, idea.scope_id
        )
        await service.store.get(ctx, idea.scope_id, "idea", idea.id)
        if (
            variant_id is not None
            and (await service.archive.store.get_variant(ctx, variant_id)).idea_id != idea.id
        ):
            raise ResearchNotFound
        await reconcile_runs(request, ctx)
        return await service.record(ctx, idea_id, variant_id)
    except _HANDLED as error:
        _fail(error)


@router.get("/variants/{variant_id}/config", responses=_ERRORS)
async def variant_config(
    variant_id: UUID, principal: SdkReader, service: Service
) -> dict[str, Any]:
    """Effective config after inheritance, and where each key was set."""
    ctx = principal.tenant()
    try:
        variant = await service.archive.store.get_variant(ctx, variant_id)
        idea = await service.archive.store.get_idea(ctx, variant.idea_id)
        config, origin = await service.effective_config(ctx, idea.scope_id, variant)
    except _HANDLED as error:
        _fail(error)
    return {"config": public_config(config), "set_in": origin}


@router.post("/variants/derive", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def derive(
    request: Request,
    body: DeriveBody,
    principal: CurrentPrincipal,
    service: Service,
) -> dict[str, Any]:
    """Derive a variant that inherits its parent's config and stores only what changes."""
    keep_brief(principal, body)
    try:
        ctx = principal.tenant()
        idea = await service.archive.store.get_idea(ctx, body.idea_id)
        await authorize_research_project(
            request, principal, GrantOperation.EXPERIMENTS_WRITE, idea.scope_id
        )
        v = await service.derive(
            ctx,
            body.idea_id,
            body.slug,
            body.title,
            parent_id=body.parent_id,
            change_summary=body.change_summary,
            overrides=body.overrides,
            config=body.config,
            notes={
                k: v
                for k, v in body.model_dump(
                    include={"rationale", "decided_from", "hypothesis", "expect"},
                    exclude_none=True,
                ).items()
                if v
            },
        )
    except _HANDLED as error:
        _fail(error)
    return {"id": str(v.id), "slug": v.slug, "overrides": public_config(dict(v.config))}


@router.post("/variants/{variant_id}/inherit", openapi_extra=_WRITE, responses=_ERRORS)
async def make_inheriting(
    variant_id: UUID, principal: SdkWriter, service: Service
) -> dict[str, Any]:
    """Convert an old full-copy variant: keep only its differences from the parent."""
    try:
        v = await service.make_inheriting(principal.tenant(), variant_id)
    except _HANDLED as error:
        _fail(error)
    return {"id": str(v.id), "overrides": public_config(dict(v.config))}


@router.get("/scoring", responses=_ERRORS)
async def get_scoring(principal: SdkReader, service: Service) -> dict[str, Any]:
    """The ranking of metrics that every project follows unless it has its own (0024 §3.2)."""
    said = await service.store.scoring(principal.tenant())
    return {"score": dict(said.score) if said else None, "version": said.version if said else None}


@router.get("/metric-names", responses=_ERRORS)
async def get_metric_names(principal: SdkReader, service: Service) -> list[str]:
    """Every metric the owner's latest experiments logged, to see what a kind is made of."""
    return await service.store.metric_names(principal.tenant())


@router.put("/scoring", openapi_extra=_WRITE, responses=_ERRORS)
async def set_scoring(body: ScoringBody, principal: SdkWriter, service: Service) -> dict[str, Any]:
    try:
        said = await service.store.save_scoring(
            principal.tenant(), body.score, service.now(), expected=body.version
        )
    except _HANDLED as error:
        _fail(error)
    return {"score": dict(said.score), "version": said.version}


@router.get("/record-template", responses=_ERRORS)
async def get_template(
    principal: SdkReader,
    service: Service,
    scope: Annotated[str, Query(min_length=1, max_length=1024)],
) -> dict[str, Any]:
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, scope)
        rec = await service.store.get(ctx, scope, "project", None)
    except _HANDLED as error:
        _fail(error)
    return {"spec": dict(rec.spec) if rec else {}, "version": rec.version if rec else None}


@router.put("/record-template", openapi_extra=_WRITE, responses=_ERRORS)
async def set_template(
    body: SpecBody,
    principal: SdkWriter,
    service: Service,
    scope: Annotated[str, Query(min_length=1, max_length=1024)],
) -> dict[str, Any]:
    """Project metrics, primary metric, baselines, figures and pinned params."""
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, scope)
        rec = await service.set_spec(
            ctx, scope, "project", None, body.spec, body.version, create_only=body.create_only
        )
    except _HANDLED as error:
        _fail(error)
    return {"spec": dict(rec.spec), "version": rec.version}


@router.get("/{kind}/{subject_id}/record-template", responses=_ERRORS)
async def get_subject_template(
    kind: Literal["ideas", "variants"],
    subject_id: UUID,
    principal: SdkReader,
    service: Service,
    scope: Annotated[str, Query(min_length=1, max_length=1024)],
) -> dict[str, Any]:
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, scope)
        rec = await service.subject_template(ctx, scope, kind, subject_id)
    except _HANDLED as error:
        _fail(error)
    return {
        "scope_id": scope,
        "subject_id": str(subject_id),
        "spec": dict(rec.spec) if rec else {},
        "notes": dict(rec.notes) if rec else {},
        "version": rec.version if rec else None,
    }


@router.put("/{kind}/{subject_id}/record-template", openapi_extra=_WRITE, responses=_ERRORS)
async def set_subject_template(
    kind: Literal["ideas", "variants"],
    subject_id: UUID,
    body: SpecBody,
    principal: SdkWriter,
    service: Service,
) -> dict[str, Any]:
    """Adjust the inherited template for one idea or variant (add items, or ``remove`` inherited ones)."""
    ctx = principal.tenant()
    try:
        if kind == "ideas":
            scope = (await service.archive.store.get_idea(ctx, subject_id)).scope_id
            rec = await service.set_spec(
                ctx,
                scope,
                "idea",
                subject_id,
                body.spec,
                body.version,
                create_only=body.create_only,
            )
        else:
            variant = await service.archive.store.get_variant(ctx, subject_id)
            scope = (await service.archive.store.get_idea(ctx, variant.idea_id)).scope_id
            rec = await service.set_spec(
                ctx,
                scope,
                "variant",
                subject_id,
                body.spec,
                body.version,
                create_only=body.create_only,
            )
    except _HANDLED as error:
        _fail(error)
    return {"spec": dict(rec.spec), "version": rec.version}


@router.post(
    "/ideas/{idea_id}/record/board", status_code=201, openapi_extra=_WRITE, responses=_ERRORS
)
async def record_to_board(
    idea_id: UUID, body: BoardBody, principal: SdkWriter, service: Service
) -> dict[str, Any]:
    try:
        board = await service.to_board(principal.tenant(), idea_id, body.name)
    except _HANDLED as error:
        _fail(error)
    return {"id": str(board.id), "name": board.name}


@router.post(
    "/ideas/{idea_id}/record/freeze", status_code=201, openapi_extra=_WRITE, responses=_ERRORS
)
async def freeze(
    idea_id: UUID, body: FreezeBody, principal: SdkWriter, service: Service
) -> dict[str, Any]:
    """Freeze the record's table or curve as T-xx / G-xx for drafts ([[T-03]])."""
    try:
        return await service.freeze(principal.tenant(), idea_id, body.kind, body.variant_id)
    except _HANDLED as error:
        _fail(error)


@router.post(
    "/{kind}/{subject_id}/attachments", status_code=201, openapi_extra=_WRITE, responses=_ERRORS
)
async def attach(
    kind: Literal["ideas", "variants"],
    subject_id: UUID,
    body: AttachBody,
    principal: SdkWriter,
    service: Service,
) -> dict[str, Any]:
    """Attach a picture from the library (uploaded, generated or exported figure)."""
    try:
        return await service.attach(
            principal.tenant(), "idea" if kind == "ideas" else "variant", subject_id, body.asset_id
        )
    except _HANDLED as error:
        _fail(error)


@router.put("/variants/{variant_id}/notes", openapi_extra=_WRITE, responses=_ERRORS)
async def set_notes(
    request: Request,
    variant_id: UUID,
    body: NotesBody,
    principal: CurrentPrincipal,
    service: Service,
) -> dict[str, Any]:
    """Why the variant exists and what came of it (owner and authorized SDK)."""
    notes = body.model_dump(exclude_none=True, exclude={"version", "create_only"})
    try:
        ctx = principal.tenant()
        variant = await service.archive.store.get_variant(ctx, variant_id)
        idea = await service.archive.store.get_idea(ctx, variant.idea_id)
        await authorize_research_project(
            request, principal, GrantOperation.EXPERIMENTS_WRITE, idea.scope_id
        )
        keep_brief(principal, body)
        if (
            "analysis" in notes
            and variant.status == "running"
            and principal.kind is not PrincipalKind.SESSION
        ):
            raise MantleError(ErrorCode.VALIDATION_FAILED, STILL_RUNNING, status_code=422)
        rec = await service.set_notes(
            ctx, variant_id, notes, body.version, create_only=body.create_only
        )
    except _HANDLED as error:
        _fail(error)
    return {"notes": dict(rec.notes), "version": rec.version}


@router.get("/variants/{variant_id}/story", responses=_ERRORS)
async def story(
    request: Request, variant_id: UUID, principal: CurrentPrincipal, service: Service
) -> dict[str, Any]:
    """Expected and found, the probes of the idea, its core code, and what is still missing."""
    ctx = principal.tenant()
    try:
        variant = await service.archive.store.get_variant(ctx, variant_id)
        idea = await service.archive.store.get_idea(ctx, variant.idea_id)
        await authorize_research_project(
            request, principal, GrantOperation.EXPERIMENTS_READ, idea.scope_id
        )
        return await Story(service.boards, service.store).of(ctx, variant_id)
    except _HANDLED as error:
        _fail(error)


@router.post("/ideas/{idea_id}/discuss", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def discuss(
    request: Request, idea_id: UUID, body: DiscussBody, principal: RecentPrincipal, service: Service
) -> dict[str, Any]:
    """Start a discussion with a bot from this record: the question is posted in the chat (so it is
    visible and continues there), the bot gets the record digest as its brief. Ideas, variants and
    findings that come out of it are recorded with the bot's research tools as drafts / proposals."""
    from .daily_tasks import hand_to_bot

    ctx = principal.tenant()
    try:
        idea = await service.archive.store.get_idea(ctx, idea_id)
        await service.check_discussion(ctx, idea, body.bot_id, body.conversation_id)
        digest = await service.digest(ctx, idea_id, body.variant_id)
    except _HANDLED as error:
        _fail(error)
    # The same conservative projection used by the research read tools. Never
    # copy a secret-looking title or user question into chat, a task or events.
    title = safe_text(idea.title)[:160] or "实验记录"
    question = body.question.strip()
    if not safe_text(question):
        _fail(InvalidResearch("question"))
    message_id, task_id = await hand_to_bot(
        request,
        ctx,
        bot_id=body.bot_id,
        conversation_id=body.conversation_id,
        text=f"【{title}】{question}",
        title=f"讨论：{title}"[:200],
        brief=f"{question}\n\n{digest}",
        source=f"research_record:{idea.id}",
    )
    await service.archive.link(
        ctx, "idea", idea.id, "message", "mentions", dst_id=message_id, origin="field"
    )
    return {"message_id": str(message_id), "task_id": str(task_id)}
