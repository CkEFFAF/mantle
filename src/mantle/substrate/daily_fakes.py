"""In-memory planner with the same behaviour as ``PostgresPlannerStore``."""

from dataclasses import replace
from datetime import date, datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .daily_protocol import (
    Checkin,
    DayMark,
    Event,
    Goal,
    KeyResult,
    Milestone,
    PlannerConflict,
    PlannerNotFound,
    Todo,
    TodoState,
    check_checkin,
    check_event,
    check_goal,
    check_key_result,
    check_marks,
    check_milestone,
    check_todo,
)

type _Rows[T] = dict[tuple[UUID, UUID], T]


def _put[T: (Event, Todo, Goal, Milestone, KeyResult)](
    rows: _Rows[T], owner: UUID, item: T, expected: int | None, now: datetime | None
) -> T:
    key = (owner, item.id)
    current = rows.get(key)
    if expected is None:
        if current is not None:
            raise PlannerConflict(current.version)
        stamped: T = item
        stamped = replace(item, version=1)
        if now is not None and hasattr(item, "created_at"):
            stamped = replace(stamped, created_at=now)  # type: ignore[call-arg]
        if now is not None and hasattr(item, "updated_at"):
            stamped = replace(stamped, updated_at=now)  # type: ignore[call-arg]
    else:
        if current is None:
            raise PlannerNotFound
        if current.version != expected:
            raise PlannerConflict(current.version)
        stamped = replace(item, version=expected + 1)
        if hasattr(item, "created_at"):
            stamped = replace(stamped, created_at=getattr(current, "created_at", None))  # type: ignore[call-arg]
        if now is not None and hasattr(item, "updated_at"):
            stamped = replace(stamped, updated_at=now)  # type: ignore[call-arg]
    rows[key] = stamped
    return stamped


class InMemoryPlannerStore:
    def __init__(self) -> None:
        self._events: _Rows[Event] = {}
        self._todos: _Rows[Todo] = {}
        self._goals: _Rows[Goal] = {}
        self._milestones: _Rows[Milestone] = {}
        self._results: _Rows[KeyResult] = {}
        self._checkins: dict[tuple[UUID, date], Checkin] = {}
        self._marks: dict[tuple[UUID, date], tuple[str, ...]] = {}

    async def events_between(
        self, ctx: TenantContext, start: datetime, end: datetime
    ) -> list[Event]:
        found = [
            e
            for (owner, _), e in self._events.items()
            if owner == ctx.user_id and e.starts_at < end and (e.ends_at or e.starts_at) >= start
        ]
        return sorted(found, key=lambda e: (e.starts_at, e.id))

    async def get_event(self, ctx: TenantContext, event_id: UUID) -> Event:
        try:
            return self._events[(ctx.user_id, event_id)]
        except KeyError:
            raise PlannerNotFound from None

    async def save_event(
        self, ctx: TenantContext, event: Event, now: datetime, *, expected: int | None = None
    ) -> Event:
        check_event(event)
        return _put(self._events, ctx.user_id, event, expected, now)

    async def delete_event(self, ctx: TenantContext, event_id: UUID) -> None:
        if self._events.pop((ctx.user_id, event_id), None) is None:
            raise PlannerNotFound

    async def todos(
        self,
        ctx: TenantContext,
        *,
        states: tuple[TodoState, ...] = ("open",),
        due_before: datetime | None = None,
        limit: int = 200,
    ) -> list[Todo]:
        found = [
            t
            for (owner, _), t in self._todos.items()
            if owner == ctx.user_id
            and t.state in states
            and (due_before is None or (t.due_at is not None and t.due_at < due_before))
        ]
        found.sort(
            key=lambda t: (
                t.due_at is None,
                t.due_at.timestamp() if t.due_at else 0.0,
                t.priority,
                t.id,
            )
        )
        return found[: max(1, min(limit, 500))]

    async def get_todo(self, ctx: TenantContext, todo_id: UUID) -> Todo:
        try:
            return self._todos[(ctx.user_id, todo_id)]
        except KeyError:
            raise PlannerNotFound from None

    async def save_todo(
        self, ctx: TenantContext, todo: Todo, now: datetime, *, expected: int | None = None
    ) -> Todo:
        check_todo(todo)
        if todo.goal_id is not None and (ctx.user_id, todo.goal_id) not in self._goals:
            raise PlannerNotFound
        return _put(self._todos, ctx.user_id, todo, expected, now)

    async def delete_todo(self, ctx: TenantContext, todo_id: UUID) -> None:
        if self._todos.pop((ctx.user_id, todo_id), None) is None:
            raise PlannerNotFound

    async def goals(self, ctx: TenantContext) -> list[Goal]:
        mine = sorted(
            (g for (owner, _), g in self._goals.items() if owner == ctx.user_id),
            key=lambda g: (g.idx, g.id),
        )
        return [
            replace(
                g,
                milestones=tuple(
                    sorted(
                        (
                            m
                            for (o, _), m in self._milestones.items()
                            if o == ctx.user_id and m.goal_id == g.id
                        ),
                        key=lambda m: (m.idx, m.id),
                    )
                ),
                key_results=tuple(
                    sorted(
                        (
                            r
                            for (o, _), r in self._results.items()
                            if o == ctx.user_id and r.goal_id == g.id
                        ),
                        key=lambda r: r.id,
                    )
                ),
            )
            for g in mine
        ]

    async def save_goal(
        self, ctx: TenantContext, goal: Goal, now: datetime, *, expected: int | None = None
    ) -> Goal:
        check_goal(goal)
        bare = replace(goal, milestones=(), key_results=())
        return _put(self._goals, ctx.user_id, bare, expected, now)

    async def delete_goal(self, ctx: TenantContext, goal_id: UUID) -> None:
        if self._goals.pop((ctx.user_id, goal_id), None) is None:
            raise PlannerNotFound
        for rows in (self._milestones, self._results):
            for key in [k for k, v in rows.items() if k[0] == ctx.user_id and v.goal_id == goal_id]:
                del rows[key]
        for key, todo in list(self._todos.items()):
            if key[0] == ctx.user_id and todo.goal_id == goal_id:
                self._todos[key] = replace(todo, goal_id=None)

    async def save_milestone(
        self, ctx: TenantContext, milestone: Milestone, *, expected: int | None = None
    ) -> Milestone:
        check_milestone(milestone)
        if (ctx.user_id, milestone.goal_id) not in self._goals:
            raise PlannerNotFound
        return _put(self._milestones, ctx.user_id, milestone, expected, None)

    async def delete_milestone(self, ctx: TenantContext, milestone_id: UUID) -> None:
        if self._milestones.pop((ctx.user_id, milestone_id), None) is None:
            raise PlannerNotFound

    async def save_key_result(
        self, ctx: TenantContext, result: KeyResult, *, expected: int | None = None
    ) -> KeyResult:
        check_key_result(result)
        if (ctx.user_id, result.goal_id) not in self._goals:
            raise PlannerNotFound
        return _put(self._results, ctx.user_id, result, expected, None)

    async def delete_key_result(self, ctx: TenantContext, result_id: UUID) -> None:
        if self._results.pop((ctx.user_id, result_id), None) is None:
            raise PlannerNotFound

    async def marks_between(self, ctx: TenantContext, start: date, end: date) -> list[DayMark]:
        return [
            DayMark(day, labels)
            for (owner, day), labels in sorted(self._marks.items(), key=lambda item: item[0][1])
            if owner == ctx.user_id and start <= day <= end and labels
        ]

    async def set_marks(self, ctx: TenantContext, day: date, labels: tuple[str, ...]) -> DayMark:
        clean = check_marks(labels)
        if clean:
            self._marks[(ctx.user_id, day)] = clean
        else:
            self._marks.pop((ctx.user_id, day), None)
        return DayMark(day, clean)

    async def checkins(self, ctx: TenantContext, *, limit: int = 12) -> list[Checkin]:
        found = [c for (owner, _), c in self._checkins.items() if owner == ctx.user_id]
        found.sort(key=lambda c: c.week, reverse=True)
        return found[: max(1, min(limit, 52))]

    async def save_checkin(
        self, ctx: TenantContext, week: date, text: str, now: datetime
    ) -> Checkin:
        saved = Checkin(week, check_checkin(week, text), now)
        self._checkins[(ctx.user_id, week)] = saved
        return saved
