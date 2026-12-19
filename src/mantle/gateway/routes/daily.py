"""Personal daily planner over HTTP: calendar, events, to-dos, goals, day marks, quick add (m34 §3.2)."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, NoReturn
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.daily.service import Planner, day_bounds, goal_progress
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

from ..authentication import BrowserPrincipal, identity_database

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


def _goal(g: Goal) -> GoalReply:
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
    response: Response, principal: BrowserPrincipal, service: Service, tz: Tz = "UTC"
) -> OverviewReply:
    response.headers["Cache-Control"] = "no-store"
    view = await service.overview(principal.tenant(), _zone(tz))
    return OverviewReply(
        day=view.day,
        events_today=view.events_today,
        todos_today=view.todos_today,
        overdue=view.overdue,
        open_todos=view.open_todos,
        next_event=_event(view.next_event) if view.next_event else None,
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
    response: Response, principal: BrowserPrincipal, service: Service
) -> list[GoalReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_goal(g) for g in await service.store.goals(principal.tenant())]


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


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.daily_clock = clock
    app.state.daily_ids = ids
    app.include_router(router)
