"""Personal daily planner over HTTP: calendar, events, to-dos, goals, day marks, quick add, and
the inbox of bot captures with its routing rules (m34 §3.2)."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, NoReturn
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.secrets import KeyRing, MantleSecrets
from mantle.core.tenancy import TenantContext
from mantle.daily.collections import Vault
from mantle.daily.inbox import Inbox
from mantle.daily.service import Planner, day_bounds, goal_progress, goal_risk
from mantle.substrate.auth import PostgresAccountStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.captures import PostgresCaptureStore
from mantle.substrate.captures_protocol import (
    Capture,
    CaptureConflict,
    CaptureKind,
    CaptureNotFound,
    CaptureState,
    InvalidCapture,
    RouteRule,
    RuleAction,
    RuleMatch,
    SourceKind,
)
from mantle.substrate.collections import PostgresCollectionStore
from mantle.substrate.daily import PostgresPlannerStore
from mantle.substrate.daily_protocol import (
    DayMark,
    DueKind,
    Event,
    EventKind,
    Goal,
    GoalState,
    InvalidPlannerValue,
    KeyResult,
    Milestone,
    MilestoneState,
    PlannerConflict,
    PlannerNotFound,
    ProgressMode,
    Source,
    Todo,
    TodoState,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import MemoryStore
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import bot_workspace_domains

from ..authentication import BrowserPrincipal, identity_database
from .daily_tasks import hand_to_bot

router = APIRouter(prefix="/v1/daily", tags=["daily"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The item changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceReply(_Body):
    kind: str
    bot_id: UUID | None = None
    note: str | None = None


class EventReply(_Body):
    id: UUID
    title: str
    starts_at: datetime
    ends_at: datetime | None
    all_day: bool
    kind: EventKind
    location: str | None
    remind_minutes: list[int]
    source: SourceReply
    version: int


class TodoReply(_Body):
    id: UUID
    title: str
    due_at: datetime | None
    due_kind: DueKind
    priority: int
    goal_id: UUID | None
    state: TodoState
    done_at: datetime | None
    source: SourceReply
    version: int


class MilestoneReply(_Body):
    id: UUID
    goal_id: UUID
    title: str
    due: date | None
    state: MilestoneState
    progress: float
    progress_mode: ProgressMode
    idx: int
    version: int


class KeyResultReply(_Body):
    id: UUID
    goal_id: UUID
    label: str
    current: Decimal
    target: Decimal
    unit: str
    version: int


class GoalReply(_Body):
    id: UUID
    title: str
    why: str
    due: date | None
    color: str
    state: GoalState
    idx: int
    version: int
    progress: float
    milestones: list[MilestoneReply]
    key_results: list[KeyResultReply]
    days_left: int | None = None
    expected_progress: float | None = None
    """Where the goal should be by now if work were spread evenly (only with ``tz``)."""
    late_days: int | None = None
    """Days past the deadline at the current pace (negative: early)."""


class DayMarkReply(_Body):
    day: date
    labels: list[str]


class CalendarReply(_Body):
    events: list[EventReply]
    todos: list[TodoReply]
    marks: list[DayMarkReply]


class OverviewReply(_Body):
    day: date
    events_today: int
    todos_today: int
    overdue: int
    open_todos: int
    next_event: EventReply | None
    inbox_pending: int = 0


class EventBody(_Body):
    title: str = Field(min_length=1, max_length=200)
    starts_at: datetime
    ends_at: datetime | None = None
    all_day: bool = False
    kind: EventKind = "meet"
    location: str | None = Field(default=None, max_length=200)
    remind_minutes: list[int] = Field(default_factory=list, max_length=4)


class EventPatch(_Body):
    version: int
    title: str | None = Field(default=None, min_length=1, max_length=200)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    all_day: bool | None = None
    kind: EventKind | None = None
    location: str | None = Field(default=None, max_length=200)
    remind_minutes: list[int] | None = Field(default=None, max_length=4)


class TodoBody(_Body):
    title: str = Field(min_length=1, max_length=200)
    due_at: datetime | None = None
    due_kind: DueKind = "none"
    priority: int = Field(default=2, ge=1, le=3)
    goal_id: UUID | None = None


class TodoPatch(_Body):
    version: int
    title: str | None = Field(default=None, min_length=1, max_length=200)
    due_at: datetime | None = None
    due_kind: DueKind | None = None
    priority: int | None = Field(default=None, ge=1, le=3)
    goal_id: UUID | None = None
    clear_goal: bool = False
    state: TodoState | None = None


class GoalBody(_Body):
    title: str = Field(min_length=1, max_length=120)
    why: str = Field(default="", max_length=300)
    due: date | None = None
    color: str = Field(default="#3b5bdb", pattern=r"^#[0-9a-fA-F]{6}$")
    idx: int = 0


class GoalPatch(_Body):
    version: int
    title: str | None = Field(default=None, min_length=1, max_length=120)
    why: str | None = Field(default=None, max_length=300)
    due: date | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    state: GoalState | None = None
    idx: int | None = None


class MilestoneBody(_Body):
    title: str = Field(min_length=1, max_length=120)
    due: date | None = None
    state: MilestoneState = "todo"
    progress: float = Field(default=0.0, ge=0, le=1)
    idx: int = 0


class MilestonePatch(_Body):
    version: int
    title: str | None = Field(default=None, min_length=1, max_length=120)
    due: date | None = None
    state: MilestoneState | None = None
    progress: float | None = Field(default=None, ge=0, le=1)
    idx: int | None = None


class KeyResultBody(_Body):
    label: str = Field(min_length=1, max_length=80)
    current: Decimal = Field(default=Decimal(0), ge=0)
    target: Decimal = Field(gt=0)
    unit: str = Field(default="", max_length=16)


class KeyResultPatch(_Body):
    version: int
    label: str | None = Field(default=None, min_length=1, max_length=80)
    current: Decimal | None = Field(default=None, ge=0)
    target: Decimal | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=16)


class CompleteBody(_Body):
    done: bool
    version: int


class MarksBody(_Body):
    labels: list[str] = Field(max_length=4)


class QuickAddBody(_Body):
    text: str = Field(min_length=1, max_length=300)
    tz: str = Field(default="UTC", max_length=64)


class QuickAddReply(_Body):
    kind: Literal["event", "todo"]
    event: EventReply | None = None
    todo: TodoReply | None = None


def _source(source: Source) -> SourceReply:
    return SourceReply(kind=source.kind, bot_id=source.bot_id, note=source.note)


def _event(e: Event) -> EventReply:
    return EventReply(
        id=e.id,
        title=e.title,
        starts_at=e.starts_at,
        ends_at=e.ends_at,
        all_day=e.all_day,
        kind=e.kind,
        location=e.location,
        remind_minutes=list(e.remind_minutes),
        source=_source(e.source),
        version=e.version,
    )


def _todo(t: Todo) -> TodoReply:
    return TodoReply(
        id=t.id,
        title=t.title,
        due_at=t.due_at,
        due_kind=t.due_kind,
        priority=t.priority,
        goal_id=t.goal_id,
        state=t.state,
        done_at=t.done_at,
        source=_source(t.source),
        version=t.version,
    )


def _milestone(m: Milestone) -> MilestoneReply:
    return MilestoneReply(
        id=m.id,
        goal_id=m.goal_id,
        title=m.title,
        due=m.due,
        state=m.state,
        progress=m.progress,
        progress_mode=m.progress_mode,
        idx=m.idx,
        version=m.version,
    )


def _result(r: KeyResult) -> KeyResultReply:
    return KeyResultReply(
        id=r.id,
        goal_id=r.goal_id,
        label=r.label,
        current=r.current,
        target=r.target,
        unit=r.unit,
        version=r.version,
    )


def _goal(g: Goal, today: date | None = None) -> GoalReply:
    risk = goal_risk(g, today) if today is not None else None
    return GoalReply(
        id=g.id,
        title=g.title,
        why=g.why,
        due=g.due,
        color=g.color,
        state=g.state,
        idx=g.idx,
        version=g.version,
        progress=goal_progress(g),
        milestones=[_milestone(m) for m in g.milestones],
        key_results=[_result(r) for r in g.key_results],
        days_left=risk.days_left if risk else None,
        expected_progress=risk.expected if risk else None,
        late_days=risk.late_days if risk else None,
    )


def _mark(m: DayMark) -> DayMarkReply:
    return DayMarkReply(day=m.day, labels=list(m.labels))


def _zone(tz: str) -> str:
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Unknown time zone", status_code=422
        ) from None
    return tz


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, PlannerConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The item changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidPlannerValue):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_ERRORS_HANDLED = (PlannerNotFound, PlannerConflict, InvalidPlannerValue)


async def planner(request: Request) -> Planner:
    database = await identity_database(request)
    clock: Clock = request.app.state.daily_clock
    ids: IdSource = request.app.state.daily_ids
    return Planner(PostgresPlannerStore(database), ids, clock.now)


Service = Annotated[Planner, Depends(planner)]
Tz = Annotated[str, Query(max_length=64)]


@router.get("/overview", openapi_extra=_READ, responses=_ERRORS)
async def overview(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    tz: Tz = "UTC",
) -> OverviewReply:
    response.headers["Cache-Control"] = "no-store"
    view = await service.overview(principal.tenant(), _zone(tz))
    pending = await PostgresCaptureStore(await identity_database(request)).pending_count(
        principal.tenant(), service.now()
    )
    return OverviewReply(
        day=view.day,
        events_today=view.events_today,
        todos_today=view.todos_today,
        overdue=view.overdue,
        open_todos=view.open_todos,
        next_event=_event(view.next_event) if view.next_event else None,
        inbox_pending=pending,
    )


@router.get("/calendar", openapi_extra=_READ, responses=_ERRORS)
async def calendar(
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    start: Annotated[date, Query(alias="from")],
    end: Annotated[date, Query(alias="to")],
    tz: Tz = "UTC",
) -> CalendarReply:
    response.headers["Cache-Control"] = "no-store"
    zone = _zone(tz)
    if end < start or end - start > timedelta(days=62):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "The range must be 0–62 days", status_code=422
        )
    ctx = principal.tenant()
    first, _ = day_bounds(start, zone)
    _, last = day_bounds(end, zone)
    events = await service.store.events_between(ctx, first, last)
    todos = [
        t
        for t in await service.store.todos(ctx, states=("open", "done"), due_before=last, limit=500)
        if t.due_at is not None and t.due_at >= first
    ]
    marks = await service.store.marks_between(ctx, start, end)
    return CalendarReply(
        events=[_event(e) for e in events],
        todos=[_todo(t) for t in todos],
        marks=[_mark(m) for m in marks],
    )


@router.post("/events", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_event(
    body: EventBody, principal: BrowserPrincipal, service: Service
) -> EventReply:
    event = Event(
        service.new_id(),
        body.title,
        body.starts_at,
        body.ends_at,
        body.all_day,
        body.kind,
        body.location,
        tuple(body.remind_minutes),
    )
    try:
        return _event(await service.store.save_event(principal.tenant(), event, service.now()))
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.patch("/events/{event_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_event(
    event_id: UUID, body: EventPatch, principal: BrowserPrincipal, service: Service
) -> EventReply:
    ctx = principal.tenant()
    try:
        current = await service.store.get_event(ctx, event_id)
        fields = body.model_dump(exclude_unset=True, exclude={"version"})
        if "remind_minutes" in fields:
            fields["remind_minutes"] = tuple(fields["remind_minutes"] or ())
        changed = replace(current, **fields)
        return _event(
            await service.store.save_event(ctx, changed, service.now(), expected=body.version)
        )
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.delete("/events/{event_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_event(event_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    try:
        await service.store.delete_event(principal.tenant(), event_id)
    except _ERRORS_HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/todos", openapi_extra=_READ, responses=_ERRORS)
async def list_todos(
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    state: Annotated[Literal["open", "done", "all"], Query()] = "open",
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[TodoReply]:
    response.headers["Cache-Control"] = "no-store"
    states: tuple[TodoState, ...] = ("open", "done", "dropped") if state == "all" else (state,)
    return [
        _todo(t) for t in await service.store.todos(principal.tenant(), states=states, limit=limit)
    ]


@router.post("/todos", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_todo(body: TodoBody, principal: BrowserPrincipal, service: Service) -> TodoReply:
    todo = Todo(
        service.new_id(), body.title, body.due_at, body.due_kind, body.priority, body.goal_id
    )
    try:
        return _todo(await service.store.save_todo(principal.tenant(), todo, service.now()))
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.patch("/todos/{todo_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_todo(
    todo_id: UUID, body: TodoPatch, principal: BrowserPrincipal, service: Service
) -> TodoReply:
    ctx = principal.tenant()
    try:
        current = await service.store.get_todo(ctx, todo_id)
        fields = body.model_dump(exclude_unset=True, exclude={"version", "clear_goal"})
        if body.clear_goal:
            fields["goal_id"] = None
        if "state" in fields:
            fields["done_at"] = service.now() if fields["state"] == "done" else None
        changed = replace(current, **fields)
        return _todo(
            await service.store.save_todo(ctx, changed, service.now(), expected=body.version)
        )
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.post("/todos/{todo_id}/complete", openapi_extra=_WRITE, responses=_ERRORS)
async def complete_todo(
    todo_id: UUID, body: CompleteBody, principal: BrowserPrincipal, service: Service
) -> TodoReply:
    try:
        return _todo(await service.complete(principal.tenant(), todo_id, body.done, body.version))
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.delete("/todos/{todo_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_todo(todo_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    try:
        await service.store.delete_todo(principal.tenant(), todo_id)
    except _ERRORS_HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/goals", openapi_extra=_READ, responses=_ERRORS)
async def list_goals(
    response: Response, principal: BrowserPrincipal, service: Service, tz: Tz = "UTC"
) -> list[GoalReply]:
    response.headers["Cache-Control"] = "no-store"
    today = service.now().astimezone(ZoneInfo(_zone(tz))).date()
    return [_goal(g, today) for g in await service.store.goals(principal.tenant())]


@router.post("/goals", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_goal(body: GoalBody, principal: BrowserPrincipal, service: Service) -> GoalReply:
    goal = Goal(service.new_id(), body.title, body.why, body.due, body.color, "active", body.idx)
    try:
        return _goal(await service.store.save_goal(principal.tenant(), goal, service.now()))
    except _ERRORS_HANDLED as error:
        _fail(error)


async def _find_goal(service: Planner, principal: BrowserPrincipal, goal_id: UUID) -> Goal:
    for goal in await service.store.goals(principal.tenant()):
        if goal.id == goal_id:
            return goal
    raise PlannerNotFound


@router.patch("/goals/{goal_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_goal(
    goal_id: UUID, body: GoalPatch, principal: BrowserPrincipal, service: Service
) -> GoalReply:
    try:
        current = await _find_goal(service, principal, goal_id)
        fields = body.model_dump(exclude_unset=True, exclude={"version"})
        base = {
            k: getattr(current, k) for k in ("id", "title", "why", "due", "color", "state", "idx")
        }
        saved = await service.store.save_goal(
            principal.tenant(), Goal(**{**base, **fields}), service.now(), expected=body.version
        )
        return _goal(await _find_goal(service, principal, saved.id))
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.delete("/goals/{goal_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_goal(goal_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    try:
        await service.store.delete_goal(principal.tenant(), goal_id)
    except _ERRORS_HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.post(
    "/goals/{goal_id}/milestones", status_code=201, openapi_extra=_WRITE, responses=_ERRORS
)
async def create_milestone(
    goal_id: UUID, body: MilestoneBody, principal: BrowserPrincipal, service: Service
) -> MilestoneReply:
    stone = Milestone(
        service.new_id(),
        goal_id,
        body.title,
        body.due,
        body.state,
        body.progress,
        "manual",
        body.idx,
    )
    try:
        return _milestone(await service.store.save_milestone(principal.tenant(), stone))
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.patch("/milestones/{milestone_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_milestone(
    milestone_id: UUID, body: MilestonePatch, principal: BrowserPrincipal, service: Service
) -> MilestoneReply:
    try:
        current = next(
            (
                m
                for g in await service.store.goals(principal.tenant())
                for m in g.milestones
                if m.id == milestone_id
            ),
            None,
        )
        if current is None:
            raise PlannerNotFound
        fields = body.model_dump(exclude_unset=True, exclude={"version"})
        changed = replace(current, **fields)
        return _milestone(
            await service.store.save_milestone(principal.tenant(), changed, expected=body.version)
        )
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.delete(
    "/milestones/{milestone_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS
)
async def delete_milestone(
    milestone_id: UUID, principal: BrowserPrincipal, service: Service
) -> Response:
    try:
        await service.store.delete_milestone(principal.tenant(), milestone_id)
    except _ERRORS_HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.post(
    "/goals/{goal_id}/key-results", status_code=201, openapi_extra=_WRITE, responses=_ERRORS
)
async def create_key_result(
    goal_id: UUID, body: KeyResultBody, principal: BrowserPrincipal, service: Service
) -> KeyResultReply:
    result = KeyResult(service.new_id(), goal_id, body.label, body.current, body.target, body.unit)
    try:
        return _result(await service.store.save_key_result(principal.tenant(), result))
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.patch("/key-results/{result_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_key_result(
    result_id: UUID, body: KeyResultPatch, principal: BrowserPrincipal, service: Service
) -> KeyResultReply:
    try:
        current = next(
            (
                r
                for g in await service.store.goals(principal.tenant())
                for r in g.key_results
                if r.id == result_id
            ),
            None,
        )
        if current is None:
            raise PlannerNotFound
        fields = body.model_dump(exclude_unset=True, exclude={"version"})
        changed = replace(current, **fields)
        return _result(
            await service.store.save_key_result(principal.tenant(), changed, expected=body.version)
        )
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.delete("/key-results/{result_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_key_result(
    result_id: UUID, principal: BrowserPrincipal, service: Service
) -> Response:
    try:
        await service.store.delete_key_result(principal.tenant(), result_id)
    except _ERRORS_HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.put("/day-marks/{day}", openapi_extra=_WRITE, responses=_ERRORS)
async def set_day_marks(
    day: date, body: MarksBody, principal: BrowserPrincipal, service: Service
) -> DayMarkReply:
    try:
        return _mark(await service.store.set_marks(principal.tenant(), day, tuple(body.labels)))
    except _ERRORS_HANDLED as error:
        _fail(error)


@router.post("/quick-add", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def quick_add(
    body: QuickAddBody, principal: BrowserPrincipal, service: Service
) -> QuickAddReply:
    try:
        made = await service.quick_add(principal.tenant(), body.text, _zone(body.tz))
    except _ERRORS_HANDLED as error:
        _fail(error)
    if isinstance(made, Event):
        return QuickAddReply(kind="event", event=_event(made))
    return QuickAddReply(kind="todo", todo=_todo(made))


# ---------- Inbox: bot captures and routing rules (0054, D-02) ----------


class CaptureSourceReply(_Body):
    kind: SourceKind
    ref: str | None
    label: str | None


class CaptureReply(_Body):
    id: UUID
    kind: CaptureKind
    text: str
    proposal: JsonObject
    quote: str | None
    source: CaptureSourceReply
    bot_id: UUID | None
    trust: Literal["internal", "untrusted"]
    explicit: bool
    state: CaptureState
    result: JsonObject | None
    decided_by: Literal["user", "rule"] | None
    expires_at: datetime | None
    decided_at: datetime | None
    created_at: datetime | None
    version: int


class AcceptReply(_Body):
    capture: CaptureReply
    suggest_rule: bool


class AcceptBody(_Body):
    version: int = Field(ge=1)
    proposal: JsonObject | None = None
    tz: str = Field(default="UTC", max_length=64)


class BatchItem(_Body):
    id: UUID
    version: int = Field(ge=1)


class AcceptBatchBody(_Body):
    items: list[BatchItem] = Field(min_length=1, max_length=50)
    tz: str = Field(default="UTC", max_length=64)


class BatchResult(_Body):
    id: UUID
    ok: bool
    capture: CaptureReply | None = None
    error: str | None = None


class DismissBody(_Body):
    version: int = Field(ge=1)
    ignore_similar: bool = False


class VersionBody(_Body):
    version: int = Field(ge=1)


class RuleMatchBody(_Body):
    kind: CaptureKind | None = None
    bot_id: UUID | None = None
    source_kind: SourceKind | None = None


class RuleReply(_Body):
    id: UUID
    match: RuleMatchBody
    action: RuleAction
    target: JsonObject | None
    builtin: str | None
    enabled: bool
    hits: int
    last_hit_at: datetime | None
    version: int


class RuleBody(_Body):
    match: RuleMatchBody
    action: RuleAction
    target: JsonObject | None = None
    enabled: bool = True


class RulePatch(_Body):
    version: int = Field(ge=1)
    match: RuleMatchBody | None = None
    action: RuleAction | None = None
    target: JsonObject | None = None
    enabled: bool | None = None


def _capture(c: Capture) -> CaptureReply:
    return CaptureReply(
        id=c.id,
        kind=c.kind,
        text=c.text,
        proposal=c.proposal,
        quote=c.quote,
        source=CaptureSourceReply(kind=c.source.kind, ref=c.source.ref, label=c.source.label),
        bot_id=c.bot_id,
        trust=c.trust,
        explicit=c.explicit,
        state=c.state,
        result=c.result,
        decided_by=c.decided_by,
        expires_at=c.expires_at,
        decided_at=c.decided_at,
        created_at=c.created_at,
        version=c.version,
    )


def _rule(r: RouteRule) -> RuleReply:
    return RuleReply(
        id=r.id,
        match=RuleMatchBody(
            kind=r.match.kind, bot_id=r.match.bot_id, source_kind=r.match.source_kind
        ),
        action=r.action,
        target=r.target,
        builtin=r.builtin,
        enabled=r.enabled,
        hits=r.hits,
        last_hit_at=r.last_hit_at,
        version=r.version,
    )


def _inbox_fail(error: Exception) -> NoReturn:
    if isinstance(error, CaptureConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The capture changed since it was read",
            status_code=409,
            details={"current_version": error.current, "state": error.state},
        ) from None
    if isinstance(error, InvalidCapture):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    if isinstance(error, (PlannerConflict, InvalidPlannerValue)):
        _fail(error)
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_INBOX_ERRORS = (
    CaptureNotFound,
    CaptureConflict,
    InvalidCapture,
    PlannerNotFound,
    PlannerConflict,
    InvalidPlannerValue,
    LookupError,
)


def collection_store(
    database: Database, clock: Clock, keys: KeyRing | None
) -> PostgresCollectionStore:
    return PostgresCollectionStore(database, PostgresEventLog(database, clock), keys)


def build_inbox(
    database: Database,
    clock: Clock,
    ids: IdSource,
    memory: MemoryStore | None,
    keys: KeyRing | None = None,
) -> Inbox:
    """Compose the inbox service; the gateway's bot tools use the same composition."""
    events = PostgresEventLog(database, clock)
    accounts = PostgresAccountStore(database, events)
    bots = PostgresBotStore(database, events)
    spaces = PostgresWorkspaceStore(database)

    async def daily_member(ctx: TenantContext, bot_id: UUID) -> bool:
        bot = await bots.get(ctx, bot_id)
        return bot is not None and "daily" in await bot_workspace_domains(spaces, ctx, bot)

    async def zone_of(ctx: TenantContext) -> str:
        profile = await accounts.profile(ctx.user_id)
        zone = (profile.time_zone if profile is not None else None) or "UTC"
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            return "UTC"
        return zone

    return Inbox(
        PostgresCaptureStore(database),
        PostgresPlannerStore(database),
        memory,
        ids,
        clock.now,
        zone_of,
        Vault(collection_store(database, clock, keys), ids, clock.now),
        daily_member=daily_member,
    )


def _keys(request: Request) -> KeyRing | None:
    secrets: MantleSecrets | None = getattr(request.app.state, "secrets", None)
    return secrets.data_key if secrets is not None else None


async def inbox(request: Request) -> Inbox:
    database = await identity_database(request)
    clock: Clock = request.app.state.daily_clock
    memory = PostgresMemoryStore(
        database,
        PostgresEventLog(database, clock),
        embedding_model=getattr(request.app.state, "embedding_model", None),
    )
    return build_inbox(database, clock, request.app.state.daily_ids, memory, _keys(request))


InboxService = Annotated[Inbox, Depends(inbox)]


@router.get("/captures", openapi_extra=_READ, responses=_ERRORS)
async def list_captures(
    response: Response,
    principal: BrowserPrincipal,
    service: InboxService,
    state: Annotated[list[CaptureState] | None, Query()] = None,
    kind: Annotated[list[CaptureKind] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[CaptureReply]:
    response.headers["Cache-Control"] = "no-store"
    found = await service.captures.captures(
        principal.tenant(),
        service.now(),
        states=tuple(state or ("pending",)),
        kinds=tuple(kind or ()),
        limit=limit,
    )
    return [_capture(c) for c in found]


@router.post("/captures/{capture_id}/accept", openapi_extra=_WRITE, responses=_ERRORS)
async def accept_capture(
    capture_id: UUID, body: AcceptBody, principal: BrowserPrincipal, service: InboxService
) -> AcceptReply:
    try:
        done = await service.accept(
            principal.tenant(),
            capture_id,
            body.version,
            proposal=body.proposal,
            zone=_zone(body.tz),
        )
    except _INBOX_ERRORS as error:
        _inbox_fail(error)
    return AcceptReply(capture=_capture(done.capture), suggest_rule=done.suggest_rule)


@router.post("/captures/accept-batch", openapi_extra=_WRITE, responses=_ERRORS)
async def accept_batch(
    body: AcceptBatchBody, principal: BrowserPrincipal, service: InboxService
) -> list[BatchResult]:
    zone = _zone(body.tz)
    results: list[BatchResult] = []
    for item in body.items:
        try:
            done = await service.accept(principal.tenant(), item.id, item.version, zone=zone)
        except CaptureConflict:
            results.append(BatchResult(id=item.id, ok=False, error="version_conflict"))
        except InvalidCapture:
            results.append(BatchResult(id=item.id, ok=False, error="validation_failed"))
        except (PlannerConflict, InvalidPlannerValue):
            results.append(BatchResult(id=item.id, ok=False, error="target_rejected"))
        except LookupError:
            results.append(BatchResult(id=item.id, ok=False, error="not_found"))
        else:
            results.append(BatchResult(id=item.id, ok=True, capture=_capture(done.capture)))
    return results


@router.post("/captures/{capture_id}/dismiss", openapi_extra=_WRITE, responses=_ERRORS)
async def dismiss_capture(
    capture_id: UUID, body: DismissBody, principal: BrowserPrincipal, service: InboxService
) -> CaptureReply:
    try:
        done = await service.dismiss(
            principal.tenant(), capture_id, body.version, ignore_similar=body.ignore_similar
        )
    except _INBOX_ERRORS as error:
        _inbox_fail(error)
    return _capture(done)


@router.post("/captures/{capture_id}/undo", openapi_extra=_WRITE, responses=_ERRORS)
async def undo_capture(
    capture_id: UUID, body: VersionBody, principal: BrowserPrincipal, service: InboxService
) -> CaptureReply:
    try:
        done = await service.undo(principal.tenant(), capture_id, body.version)
    except _INBOX_ERRORS as error:
        _inbox_fail(error)
    return _capture(done)


@router.get("/route-rules", openapi_extra=_READ, responses=_ERRORS)
async def list_rules(
    response: Response, principal: BrowserPrincipal, service: InboxService
) -> list[RuleReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_rule(r) for r in await service.rules(principal.tenant())]


def _match(body: RuleMatchBody) -> RuleMatch:
    return RuleMatch(body.kind, body.bot_id, body.source_kind)


@router.post("/route-rules", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_rule(
    body: RuleBody, principal: BrowserPrincipal, service: InboxService
) -> RuleReply:
    rule = RouteRule(
        service.new_id(), _match(body.match), body.action, body.target, enabled=body.enabled
    )
    try:
        made = await service.save_rule(principal.tenant(), rule)
    except _INBOX_ERRORS as error:
        _inbox_fail(error)
    return _rule(made)


@router.patch("/route-rules/{rule_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_rule(
    rule_id: UUID, body: RulePatch, principal: BrowserPrincipal, service: InboxService
) -> RuleReply:
    ctx = principal.tenant()
    current = next((r for r in await service.rules(ctx) if r.id == rule_id), None)
    if current is None:
        _inbox_fail(CaptureNotFound())
    if current.builtin is not None and body.model_fields_set - {"version", "enabled"}:
        # Built-in rules can only be switched on or off (0010 DS-4-4).
        _inbox_fail(InvalidCapture("builtin"))
    changed = replace(
        current,
        match=_match(body.match) if body.match is not None else current.match,
        action=body.action or current.action,
        target=body.target if "target" in body.model_fields_set else current.target,
        enabled=current.enabled if body.enabled is None else body.enabled,
    )
    try:
        saved = await service.save_rule(
            ctx,
            changed,
            expected=body.version,
            disable_only=body.enabled is False and body.model_fields_set == {"version", "enabled"},
        )
    except _INBOX_ERRORS as error:
        _inbox_fail(error)
    return _rule(saved)


@router.delete("/route-rules/{rule_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_rule(
    rule_id: UUID,
    principal: BrowserPrincipal,
    service: InboxService,
    version: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
) -> Response:
    try:
        await service.captures.delete_rule(principal.tenant(), rule_id, expected=version)
    except _INBOX_ERRORS as error:
        _inbox_fail(error)
    return Response(status_code=204)


class CheckinReply(_Body):
    week: date
    text: str
    updated_at: datetime | None


class CheckinBody(_Body):
    text: str = Field(min_length=1, max_length=1000)


@router.get("/checkins", openapi_extra=_READ, responses=_ERRORS)
async def list_checkins(
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=52)] = 12,
) -> list[CheckinReply]:
    response.headers["Cache-Control"] = "no-store"
    found = await service.store.checkins(principal.tenant(), limit=limit)
    return [CheckinReply(week=c.week, text=c.text, updated_at=c.updated_at) for c in found]


@router.put("/checkins/{week}", openapi_extra=_WRITE, responses=_ERRORS)
async def save_checkin(
    week: date, body: CheckinBody, principal: BrowserPrincipal, service: Service
) -> CheckinReply:
    try:
        saved = await service.store.save_checkin(principal.tenant(), week, body.text, service.now())
    except _ERRORS_HANDLED as error:
        _fail(error)
    return CheckinReply(week=saved.week, text=saved.text, updated_at=saved.updated_at)


class GoalAskBody(_Body):
    kind: Literal["split", "plan", "weekly"]
    milestone_id: UUID | None = None
    bot_id: UUID
    conversation_id: UUID
    tz: str = Field(default="UTC", max_length=64)


class GoalAskReply(_Body):
    task_id: UUID
    message_id: UUID


def _goal_brief(
    goal: Goal, today: date, kind: str, milestone: Milestone | None
) -> tuple[str, str, str]:
    risk = goal_risk(goal, today)
    stones = "\n".join(
        f"- {m.title}（截止 {m.due or '—'}，进度 {round(m.progress * 100)}%，{m.state}）"
        for m in goal.milestones
    )
    results = "\n".join(f"- {r.label}：{r.current}/{r.target} {r.unit}" for r in goal.key_results)
    facts = (
        f"目标：{goal.title}（截止 {goal.due or '未定'}）\n为什么：{goal.why or '—'}\n"
        f"整体进度 {round(goal_progress(goal) * 100)}%"
        + (f"，还剩 {risk.days_left} 天" if risk.days_left is not None else "")
        + (
            f"，按现在的速度会晚 {risk.late_days} 天"
            if risk.late_days and risk.late_days > 0
            else ""
        )
        + f"\n里程碑：\n{stones or '（还没有）'}\n关键结果：\n{results or '（还没有）'}"
    )
    rules = (
        "\n\n规则：用 daily.calendar.list / daily.todos.list 看我已有的安排；你的建议一律用"
        " daily.capture 放进收件箱等我确认（待办用 kind=todo，时间块用 kind=event），不要直接替我决定。"
        "回复简短，说明理由。"
    )
    if kind == "split" and milestone is not None:
        return (
            f"把里程碑「{milestone.title}」拆成待办",
            f"拆分里程碑：{milestone.title}",
            f"{facts}\n\n请把里程碑「{milestone.title}」拆成 3–6 条具体待办，每条给截止日期（不晚于"
            f" {milestone.due or goal.due or '目标截止日'}），关联目标 goal_id={goal.id}。{rules}",
        )
    if kind == "plan":
        return (
            f"帮「{goal.title}」排时间",
            f"排时间：{goal.title}",
            f"{facts}\n\n请根据进度和我日历上的空档，提出接下来一周的 2–4 个时间块（日程），"
            f"优先落后的里程碑。{rules}",
        )
    return (
        f"起草本周「{goal.title}」的检查",
        f"每周检查：{goal.title}",
        f"{facts}\n\n请根据本周完成的待办和日程，起草一段每周检查（这周推进了什么、卡在哪、下周重点），"
        f"控制在 150 字内，直接回复给我看。{rules}",
    )


@router.post("/goals/{goal_id}/ask", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def ask_about_goal(
    goal_id: UUID,
    body: GoalAskBody,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
) -> GoalAskReply:
    """Ask a bot to split a milestone, plan time or draft the weekly check-in (0010 DS-2-4/6/7).

    Its proposals come back as inbox captures, never as direct writes.
    """
    try:
        goal = await _find_goal(service, principal, goal_id)
    except _ERRORS_HANDLED as error:
        _fail(error)
    milestone = None
    if body.kind == "split":
        milestone = next((m for m in goal.milestones if m.id == body.milestone_id), None)
        if milestone is None:
            raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404)
    today = service.now().astimezone(ZoneInfo(_zone(body.tz))).date()
    text, title, brief = _goal_brief(goal, today, body.kind, milestone)
    message_id, task_id = await hand_to_bot(
        request,
        principal.tenant(),
        bot_id=body.bot_id,
        conversation_id=body.conversation_id,
        text=text,
        title=title,
        brief=brief,
        source="daily.goal",
    )
    return GoalAskReply(task_id=task_id, message_id=message_id)


def install(app: FastAPI, *, clock: Clock, ids: IdSource, public_url: str | None = None) -> None:
    app.state.daily_clock = clock
    app.state.daily_ids = ids
    app.state.daily_public_url = public_url.rstrip("/") if public_url else None
    app.include_router(router)
    from .daily_collections import router as collections_router

    app.include_router(collections_router)
    from .daily_routines import router as routines_router

    app.include_router(routines_router)
    from .daily_feeds import HideFeedSecret
    from .daily_feeds import router as feeds_router

    app.add_middleware(HideFeedSecret)
    app.include_router(feeds_router)
