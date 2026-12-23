"""Daily planner service: today's overview, quick add and goal progress (m34, 0010)."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from mantle.core.tenancy import TenantContext
from mantle.substrate.daily_protocol import Event, Goal, PlannerStore, Source, Todo

from .quickadd import parse


@dataclass(frozen=True, slots=True)
class Overview:
    day: date
    events_today: int
    todos_today: int
    overdue: int
    open_todos: int
    next_event: Event | None


def day_bounds(day: date, zone: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(zone)
    start = datetime.combine(day, time(0), tz)
    return start, start + timedelta(days=1)


def goal_progress(goal: Goal) -> float:
    """Average milestone progress; a goal marked done is complete."""
    if goal.state == "done":
        return 1.0
    stones = [m for m in goal.milestones if m.state != "dropped"]
    if not stones:
        return 0.0
    return round(sum(1.0 if m.state == "done" else m.progress for m in stones) / len(stones), 4)


class Planner:
    def __init__(
        self, store: PlannerStore, ids: Callable[[], UUID], now: Callable[[], datetime]
    ) -> None:
        self.store, self._ids, self._now = store, ids, now

    def new_id(self) -> UUID:
        return self._ids()

    def now(self) -> datetime:
        return self._now()

    async def overview(self, ctx: TenantContext, zone: str) -> Overview:
        now = self._now()
        today = now.astimezone(ZoneInfo(zone)).date()
        start, end = day_bounds(today, zone)
        events = await self.store.events_between(ctx, start, end)
        open_todos = await self.store.todos(ctx, states=("open",), limit=500)
        due_today = [t for t in open_todos if t.due_at is not None and start <= t.due_at < end]
        overdue = [t for t in open_todos if t.due_at is not None and t.due_at < start]
        upcoming = [e for e in events if e.starts_at >= now and not e.all_day]
        return Overview(
            today,
            len(events),
            len(due_today),
            len(overdue),
            len(open_todos),
            upcoming[0] if upcoming else None,
        )

    async def quick_add(self, ctx: TenantContext, text: str, zone: str) -> Event | Todo:
        now = self._now()
        parsed = parse(text, now, zone)
        source = Source("quick_add", None, text.strip()[:200])
        if parsed.kind == "event" and parsed.starts_at is not None:
            event = Event(
                self._ids(),
                parsed.title,
                parsed.starts_at,
                kind=parsed.event_kind,
                source=source,
                remind_minutes=(0,) if parsed.event_kind == "remind" else (10,),
            )
            return await self.store.save_event(ctx, event, now)
        todo = Todo(self._ids(), parsed.title, parsed.due_at, parsed.due_kind, source=source)
        return await self.store.save_todo(ctx, todo, now)

    async def complete(self, ctx: TenantContext, todo_id: UUID, done: bool, expected: int) -> Todo:
        todo = await self.store.get_todo(ctx, todo_id)
        now = self._now()
        changed = replace(todo, state="done" if done else "open", done_at=now if done else None)
        return await self.store.save_todo(ctx, changed, now, expected=expected)


@dataclass(frozen=True, slots=True)
class Risk:
    """Where a goal stands against its deadline (0010 DS-2-6), computed, not guessed."""

    days_left: int | None
    expected: float | None
    """The share that should be done by now if work were spread evenly since the goal began."""
    late_days: int | None
    """Days past the deadline at the current pace; ``None`` without a pace or a deadline."""


def goal_risk(goal: Goal, today: date) -> Risk:
    if goal.due is None or goal.created_at is None or goal.state != "active":
        return Risk(None, None, None)
    start = goal.created_at.date()
    total = max((goal.due - start).days, 1)
    elapsed = min(max((today - start).days, 0), total)
    progress = goal_progress(goal)
    expected = round(elapsed / total, 4)
    late = None
    if progress > 0 and elapsed > 0:
        projected = start + timedelta(days=round(elapsed / progress))
        late = (projected - goal.due).days
    return Risk((goal.due - today).days, expected, late)
