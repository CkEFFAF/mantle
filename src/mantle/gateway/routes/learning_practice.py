"""Learning practice over HTTP (m31 §3.2, §4.11; L-10): reviews, Feynman, interviews, mastery."""

from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, JsonObject
from mantle.learning.practice import (
    Practice,
    WeekActivity,
    interview_recap,
    next_angle,
    retrievability,
)
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_practice import PostgresPracticeStore
from mantle.substrate.learning_practice_protocol import Feynman, Interview
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound

from ..authentication import BrowserPrincipal, identity_database
from .duties import coach_task

router = APIRouter(prefix="/v1/learning", tags=["learning"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "Already finished or changed"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DueReply(_Body):
    node_id: UUID
    label: str
    gist: str
    angles: list[str]
    add_next: str | None
    """Which kind of link to add this time (对立 → 类比 → 举例 → 因果 → 前置 → 组成)."""
    reps: int
    due_at: datetime | None
    retrievability: float | None


class RateBody(_Body):
    rating: Literal[1, 2, 3, 4]
    expected_reps: int | None = Field(default=None, ge=0, le=2147483647, strict=True)


class EnqueueReply(_Body):
    node_id: UUID
    due_at: datetime
    reps: int


class ReviewReply(_Body):
    node_id: UUID
    reps: int
    lapses: int
    due_at: datetime | None
    stability: float


class FeynmanReply(_Body):
    id: UUID
    node_id: UUID
    question: str
    chain: list[JsonObject]
    attempts: int
    version: int
    note: str = "关键词初判：讲到了概念不等于讲对了；学习教练会逐环检查。"
    # The learning coach's ring-by-ring check of the latest attempt, once it has run.
    last_check: JsonObject | None = None


class VersionedBody(_Body):
    expected_version: int | None = Field(default=None, ge=1, le=2147483647, strict=True)


class ExplainBody(VersionedBody):
    text: str = Field(min_length=1, max_length=4000)


class ExplainReply(_Body):
    feynman: FeynmanReply
    covered: list[int]
    complete: bool
    # The learning coach's ring-by-ring check, when one runs (shown on the attempt as "checked").
    review_task_id: UUID | None = None


class InterviewReply(_Body):
    id: UUID
    node_id: UUID
    question: str
    turns: list[JsonObject]
    covered: list[int]
    rings: int
    summary: str
    gaps: list[UUID]
    passed: bool | None
    finished: bool
    version: int
    # Set while the learning coach is preparing the follow-up for the latest answer.
    coach_task_id: UUID | None = None


class StartBody(_Body):
    node_id: UUID


class AnswerBody(VersionedBody):
    text: str = Field(default="", max_length=4000)
    hint: bool = False


class MasteryReply(_Body):
    node_id: UUID
    level: int
    confirmed_links: int
    angles: int
    checks: list[JsonObject]


def _feynman(f: Feynman) -> FeynmanReply:
    return FeynmanReply(
        id=f.id,
        node_id=f.node_id,
        question=f.question,
        chain=list(f.chain),
        attempts=len(f.attempts),
        version=f.version,
        last_check=_check(f.attempts[-1]) if f.attempts else None,
    )


def _check(attempt: JsonObject) -> JsonObject | None:
    checked = attempt.get("checked")
    return checked if isinstance(checked, dict) else None


def _interview(i: Interview, *, coach_task: UUID | None = None) -> InterviewReply:
    summary, gaps = interview_recap(i)
    return InterviewReply(
        summary=summary,
        gaps=gaps,
        id=i.id,
        node_id=i.node_id,
        question=i.question,
        turns=list(i.turns),
        covered=list(i.covered),
        rings=len(i.chain),
        passed=i.passed,
        finished=i.finished_at is not None,
        version=i.version,
        coach_task_id=coach_task,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, LearningConflict):
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Already finished or changed", status_code=409
        ) from None
    if isinstance(error, InvalidLearning):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (LearningNotFound, LearningConflict, InvalidLearning)


async def practice(request: Request) -> Practice:
    database = await identity_database(request)
    clock: Clock = request.app.state.learning_clock
    return Practice(
        PostgresPracticeStore(database),
        PostgresLearningStore(database),
        request.app.state.learning_ids,
        clock.now,
    )


Service = Annotated[Practice, Depends(practice)]


@router.get("/review/due", openapi_extra=_READ, responses=_ERRORS)
async def review_due(
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    space: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[DueReply]:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    if space is not None and not any(s.id == space for s in await service.web.spaces(ctx)):
        _fail(LearningNotFound())
    now = service.now()
    names = {
        "pre": "前置",
        "cause": "因果",
        "part": "组成",
        "ana": "类比",
        "con": "对立",
        "ex": "举例",
    }
    return [
        DueReply(
            node_id=node.id,
            label=node.label,
            gist=node.gist,
            angles=sorted(names[a] for a in angles),
            add_next=next_angle(angles),
            reps=state.reps if state else 0,
            due_at=state.due_at if state else None,
            retrievability=round(retrievability(state, now), 3) if state and state.reps else None,
        )
        for node, state, angles in await service.due(ctx, space, limit)
    ]


@router.post("/review/{node_id}/enqueue", openapi_extra=_WRITE, responses=_ERRORS)
async def enqueue_review(
    node_id: UUID, principal: BrowserPrincipal, service: Service
) -> EnqueueReply:
    try:
        saved = await service.enqueue(principal.tenant(), node_id)
    except _HANDLED as error:
        _fail(error)
    assert saved.due_at is not None
    return EnqueueReply(node_id=saved.node_id, due_at=saved.due_at, reps=saved.reps)


@router.post("/review/{node_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def review_node(
    node_id: UUID, body: RateBody, principal: BrowserPrincipal, service: Service
) -> ReviewReply:
    try:
        saved = await service.review(
            principal.tenant(), node_id, body.rating, expected_reps=body.expected_reps
        )
    except _HANDLED as error:
        _fail(error)
    return ReviewReply(
        node_id=saved.node_id,
        reps=saved.reps,
        lapses=saved.lapses,
        due_at=saved.due_at,
        stability=saved.stability,
    )


@router.get("/feynman", openapi_extra=_READ, responses=_ERRORS)
async def get_feynman(
    response: Response, principal: BrowserPrincipal, service: Service, node: UUID
) -> FeynmanReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        return _feynman(await service.feynman(principal.tenant(), node))
    except _HANDLED as error:
        _fail(error)


@router.post("/feynman/{feynman_id}/attempts", openapi_extra=_WRITE, responses=_ERRORS)
async def explain(
    feynman_id: UUID,
    body: ExplainBody,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
) -> ExplainReply:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    try:
        saved, hit = await service.explain(
            ctx, feynman_id, body.text, expected_version=body.expected_version
        )
    except _HANDLED as error:
        _fail(error)
    # 0009 LS-5-8: the keyword pass answers at once; the learning coach checks each ring.
    task = await coach_task(request, ctx, "learning.feynman.check", feynman_id)
    return ExplainReply(
        feynman=_feynman(saved),
        covered=hit,
        complete=bool(saved.chain) and len(hit) == len(saved.chain),
        review_task_id=task,
    )


@router.post("/interviews", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def start_interview(
    body: StartBody, principal: BrowserPrincipal, service: Service
) -> InterviewReply:
    try:
        return _interview(await service.start_interview(principal.tenant(), body.node_id))
    except _HANDLED as error:
        _fail(error)


@router.get("/interviews/{interview_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_interview(
    interview_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> InterviewReply:
    """Re-read an interview while the learning coach prepares the follow-up."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return _interview(await service.store.get_interview(principal.tenant(), interview_id))
    except _HANDLED as error:
        _fail(error)


@router.post("/interviews/{interview_id}/answers", openapi_extra=_WRITE, responses=_ERRORS)
async def answer(
    interview_id: UUID,
    body: AnswerBody,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
) -> InterviewReply:
    ctx = principal.tenant()
    try:
        saved = await service.answer(
            ctx,
            interview_id,
            body.text,
            hint=body.hint,
            expected_version=body.expected_version,
            coach=not body.hint,
        )
        if body.hint or saved.finished_at is not None or "a" not in saved.turns[-1]:
            return _interview(saved)
        # 0009 LS-5-9: the learning coach asks the follow-up; without one, the keyword rule.
        task = await coach_task(request, ctx, "learning.interview", interview_id)
        if task is None:
            return _interview(await service.keyword_turn(ctx, interview_id))
        return _interview(saved, coach_task=task)
    except _HANDLED as error:
        _fail(error)


@router.get("/mastery", openapi_extra=_READ, responses=_ERRORS)
async def mastery(
    response: Response, principal: BrowserPrincipal, service: Service, space: UUID | None = None
) -> list[MasteryReply]:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    if space is not None and not any(s.id == space for s in await service.web.spaces(ctx)):
        _fail(LearningNotFound())
    return [
        MasteryReply(
            node_id=m.node_id,
            level=m.level,
            confirmed_links=m.confirmed_links,
            angles=m.angles,
            checks=[{"level": lv, "label": label, "ok": ok} for lv, label, ok in m.checks],
        )
        for m in await service.mastery(ctx, space)
    ]


class BookProgress(_Body):
    book_id: UUID
    title: str
    chapters: int
    final: int
    sections: int
    read: int
    points: int
    joined: int
    levels: list[int]


class OverviewReply(_Body):
    week: WeekActivity
    spaces: int
    points: int
    levels: list[int]
    """How many points sit at L0, L1, L2, L3 and L4."""
    due_reviews: int
    books: list[BookProgress]
    last_exam: JsonObject | None


@router.get("/overview", openapi_extra=_READ, responses=_ERRORS)
async def overview(
    request: Request, response: Response, principal: BrowserPrincipal, service: Service
) -> OverviewReply:
    """The learning overview (m31 §4.15): mastery spread, reviews due, book progress, last exam."""
    from mantle.substrate.learning_content import PostgresContentStore
    from mantle.substrate.learning_exam import PostgresExamStore

    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    database = await identity_database(request)
    content, exams = PostgresContentStore(database), PostgresExamStore(database)
    levels = [0, 0, 0, 0, 0]
    snapshot, week = await service.snapshot(ctx, None)
    mastery_by_id = {m.node_id: m.level for m in snapshot}
    for m in snapshot:
        levels[m.level] += 1
    books = []
    active = [b for b in await content.books(ctx) if b.status != "archived"]
    members: dict[UUID, dict[UUID, bool]] = {}
    for book in active[:20]:
        chapters = await content.chapters(ctx, book.id)
        if book.space_id not in members:
            members[book.space_id] = {
                member.node_id: member.state == "joined"
                for member in await service.web.memberships(ctx, book.space_id)
            }
        membership = members[book.space_id]
        ids = {
            nid
            for c in chapters
            for nid in c.node_ids
            if nid in membership and nid in mastery_by_id
        }
        distribution = [0] * 5
        for nid in ids:
            distribution[mastery_by_id[nid]] += 1
        sections = [s for c in chapters for s in await content.sections(ctx, c.id)]
        books.append(
            BookProgress(
                book_id=book.id,
                title=book.title,
                points=len(ids),
                joined=sum(membership[nid] for nid in ids),
                levels=distribution,
                chapters=len(chapters),
                final=sum(1 for c in chapters if c.status == "final"),
                sections=len(sections),
                read=sum(1 for s in sections if s.read_at is not None),
            )
        )
    visible = {b.id for b in active}
    last = next((s for s in await exams.sessions(ctx) if s.book_id in visible), None)
    return OverviewReply(
        week=week,
        spaces=len(await service.web.spaces(ctx)),
        points=sum(levels),
        levels=levels,
        due_reviews=len(await service.due(ctx, None, 50)),
        books=books,
        last_exam={
            "id": str(last.id),
            "book_id": str(last.book_id),
            "kind": last.kind,
            "score": last.score,
            "state": last.state,
            "finished_at": last.finished_at.isoformat() if last.finished_at else None,
        }
        if last
        else None,
    )
