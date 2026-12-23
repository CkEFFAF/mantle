"""Personal daily planner: events, to-dos, goals with milestones and key results, day marks (m34 §2.3).

Writes replace the whole row and carry the version the caller read (``expected``); a stale version
raises ``PlannerConflict``. Rows of other accounts are invisible and raise ``PlannerNotFound``.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

type EventKind = Literal["meet", "deadline", "remind", "todo", "study", "life"]
type TodoState = Literal["open", "done", "dropped"]
type DueKind = Literal["none", "date", "datetime"]
type GoalState = Literal["active", "done", "dropped"]
type MilestoneState = Literal["todo", "run", "done", "dropped"]
type ProgressMode = Literal["manual", "todos"]

EVENT_KINDS: tuple[EventKind, ...] = ("meet", "deadline", "remind", "todo", "study", "life")
MARK_LABEL_MAX = 8
MARKS_PER_DAY = 4


class PlannerNotFound(LookupError):
    """The row does not exist or belongs to someone else."""


class PlannerConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("The row changed since it was read")
        self.current = current


class InvalidPlannerValue(ValueError):
    """A field is out of range; the message names the field."""


@dataclass(frozen=True, slots=True)
class Source:
    """Where a row came from: the user, a bot (capture / routine), or the quick-add parser."""

    kind: Literal[
        "user", "bot", "quick_add", "capture", "routine", "learning", "research", "import"
    ] = "user"
    bot_id: UUID | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class Event:
    id: UUID
    title: str
    starts_at: datetime
    ends_at: datetime | None = None
    all_day: bool = False
    kind: EventKind = "meet"
    location: str | None = None
    remind_minutes: tuple[int, ...] = ()
    source: Source = field(default_factory=Source)
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Todo:
    id: UUID
    title: str
    due_at: datetime | None = None
    due_kind: DueKind = "none"
    priority: int = 2
    goal_id: UUID | None = None
    state: TodoState = "open"
    done_at: datetime | None = None
    source: Source = field(default_factory=Source)
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Milestone:
    id: UUID
    goal_id: UUID
    title: str
    due: date | None = None
    state: MilestoneState = "todo"
    progress: float = 0.0
    progress_mode: ProgressMode = "manual"
    idx: int = 0
    version: int = 1


@dataclass(frozen=True, slots=True)
class KeyResult:
    id: UUID
    goal_id: UUID
    label: str
    current: Decimal = Decimal(0)
    target: Decimal = Decimal(1)
    unit: str = ""
    version: int = 1


@dataclass(frozen=True, slots=True)
class Goal:
    id: UUID
    title: str
    why: str = ""
    due: date | None = None
    color: str = "#3b5bdb"
    state: GoalState = "active"
    idx: int = 0
    version: int = 1
    created_at: datetime | None = None
    milestones: tuple[Milestone, ...] = ()
    key_results: tuple[KeyResult, ...] = ()


@dataclass(frozen=True, slots=True)
class Checkin:
    """One weekly goal check-in; ``week`` is that week's Monday."""

    week: date
    text: str
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class DayMark:
    day: date
    labels: tuple[str, ...]


def check_text(name: str, value: str, limit: int, *, required: bool = True) -> str:
    text = value.strip()
    if (required and not text) or len(text) > limit:
        raise InvalidPlannerValue(name)
    return text


def check_event(event: Event) -> None:
    check_text("title", event.title, 200)
    if event.location is not None:
        check_text("location", event.location, 200, required=False)
    if event.kind not in EVENT_KINDS:
        raise InvalidPlannerValue("kind")
    if event.ends_at is not None and event.ends_at < event.starts_at:
        raise InvalidPlannerValue("ends_at")
    if len(event.remind_minutes) > 4 or any(not 0 <= m <= 40320 for m in event.remind_minutes):
        raise InvalidPlannerValue("remind_minutes")


def check_todo(todo: Todo) -> None:
    check_text("title", todo.title, 200)
    if not 1 <= todo.priority <= 3:
        raise InvalidPlannerValue("priority")
    if (todo.due_kind == "none") != (todo.due_at is None):
        raise InvalidPlannerValue("due_kind")


def check_goal(goal: Goal) -> None:
    check_text("title", goal.title, 120)
    check_text("why", goal.why, 300, required=False)
    if len(goal.color) != 7 or not goal.color.startswith("#"):
        raise InvalidPlannerValue("color")


def check_milestone(milestone: Milestone) -> None:
    check_text("title", milestone.title, 120)
    if not 0.0 <= milestone.progress <= 1.0:
        raise InvalidPlannerValue("progress")


def check_key_result(result: KeyResult) -> None:
    check_text("label", result.label, 80)
    check_text("unit", result.unit, 16, required=False)
    if result.target <= 0 or result.current < 0:
        raise InvalidPlannerValue("target")


def check_checkin(week: date, text: str) -> str:
    if week.isoweekday() != 1:
        raise InvalidPlannerValue("week")
    return check_text("text", text, 1000)


def check_marks(labels: tuple[str, ...]) -> tuple[str, ...]:
    clean = tuple(dict.fromkeys(check_text("label", label, MARK_LABEL_MAX) for label in labels))
    if len(clean) > MARKS_PER_DAY:
        raise InvalidPlannerValue("labels")
    return clean


class PlannerStore(Protocol):
    async def events_between(
        self, ctx: TenantContext, start: datetime, end: datetime
    ) -> list[Event]: ...

    async def get_event(self, ctx: TenantContext, event_id: UUID) -> Event: ...

    async def save_event(
        self, ctx: TenantContext, event: Event, now: datetime, *, expected: int | None = None
    ) -> Event:
        """Create when ``expected`` is None, otherwise replace the row at that version."""
        ...

    async def delete_event(self, ctx: TenantContext, event_id: UUID) -> None: ...

    async def todos(
        self,
        ctx: TenantContext,
        *,
        states: tuple[TodoState, ...] = ("open",),
        due_before: datetime | None = None,
        limit: int = 200,
    ) -> list[Todo]: ...

    async def get_todo(self, ctx: TenantContext, todo_id: UUID) -> Todo: ...

    async def save_todo(
        self, ctx: TenantContext, todo: Todo, now: datetime, *, expected: int | None = None
    ) -> Todo: ...

    async def delete_todo(self, ctx: TenantContext, todo_id: UUID) -> None: ...

    async def goals(self, ctx: TenantContext) -> list[Goal]:
        """Goals with their milestones and key results, in display order."""
        ...

    async def save_goal(
        self, ctx: TenantContext, goal: Goal, now: datetime, *, expected: int | None = None
    ) -> Goal: ...

    async def delete_goal(self, ctx: TenantContext, goal_id: UUID) -> None: ...

    async def save_milestone(
        self, ctx: TenantContext, milestone: Milestone, *, expected: int | None = None
    ) -> Milestone: ...

    async def delete_milestone(self, ctx: TenantContext, milestone_id: UUID) -> None: ...

    async def save_key_result(
        self, ctx: TenantContext, result: KeyResult, *, expected: int | None = None
    ) -> KeyResult: ...

    async def delete_key_result(self, ctx: TenantContext, result_id: UUID) -> None: ...

    async def marks_between(self, ctx: TenantContext, start: date, end: date) -> list[DayMark]: ...

    async def set_marks(
        self, ctx: TenantContext, day: date, labels: tuple[str, ...]
    ) -> DayMark: ...

    async def checkins(self, ctx: TenantContext, *, limit: int = 12) -> list[Checkin]:
        """Newest week first."""
        ...

    async def save_checkin(
        self, ctx: TenantContext, week: date, text: str, now: datetime
    ) -> Checkin:
        """Write (or rewrite) the check-in of the week starting ``week`` (a Monday)."""
        ...
