"""PostgreSQL planner store (0053). Every statement is fixed; values are parameters."""

import json
from datetime import date, datetime
from typing import Any
from uuid import UUID

import asyncpg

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
    Source,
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
from .database import Connection, Database
from .registry import tenant_query

_EVENT = "id,title,starts_at,ends_at,all_day,kind,location,remind_minutes,source,version,created_at,updated_at"
_EVENTS = (
    "SELECT " + _EVENT + " FROM public.daily_events WHERE owner_id=$1 AND starts_at < $3"
    " AND COALESCE(ends_at, starts_at) >= $2 ORDER BY starts_at, id LIMIT 1000"
)
_EVENT_GET = "SELECT " + _EVENT + " FROM public.daily_events WHERE owner_id=$1 AND id=$2"
_EVENT_NEW = (
    "INSERT INTO public.daily_events(owner_kind,owner_id,id,title,starts_at,ends_at,all_day,kind,location,"
    "remind_minutes,source,created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$11)"
    " RETURNING " + _EVENT
)
_EVENT_SET = (
    "UPDATE public.daily_events SET title=$3,starts_at=$4,ends_at=$5,all_day=$6,kind=$7,location=$8,"
    "remind_minutes=$9,source=$10,updated_at=$11,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$12 RETURNING " + _EVENT
)
_EVENT_VERSION = "SELECT version FROM public.daily_events WHERE owner_id=$1 AND id=$2"
_EVENT_DEL = "DELETE FROM public.daily_events WHERE owner_id=$1 AND id=$2 RETURNING id"

_TODO = (
    "id,title,due_at,due_kind,priority,goal_id,state,done_at,source,version,created_at,updated_at"
)
_TODOS = (
    "SELECT " + _TODO + " FROM public.daily_todos WHERE owner_id=$1 AND state=ANY($2::text[])"
    " AND ($3::timestamptz IS NULL OR (due_at IS NOT NULL AND due_at < $3))"
    " ORDER BY due_at NULLS LAST, priority, id LIMIT $4"
)
_TODO_GET = "SELECT " + _TODO + " FROM public.daily_todos WHERE owner_id=$1 AND id=$2"
_TODO_NEW = (
    "INSERT INTO public.daily_todos(owner_kind,owner_id,id,title,due_at,due_kind,priority,goal_id,state,"
    "done_at,source,created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$11)"
    " RETURNING " + _TODO
)
_TODO_SET = (
    "UPDATE public.daily_todos SET title=$3,due_at=$4,due_kind=$5,priority=$6,goal_id=$7,state=$8,"
    "done_at=$9,source=$10,updated_at=$11,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$12 RETURNING " + _TODO
)
_TODO_VERSION = "SELECT version FROM public.daily_todos WHERE owner_id=$1 AND id=$2"
_TODO_DEL = "DELETE FROM public.daily_todos WHERE owner_id=$1 AND id=$2 RETURNING id"

_GOAL = "id,title,why,due,color,state,idx,version,created_at"
_GOALS = "SELECT " + _GOAL + " FROM public.daily_goals WHERE owner_id=$1 ORDER BY idx, id LIMIT 200"
_GOAL_EXISTS = "SELECT 1 FROM public.daily_goals WHERE owner_id=$1 AND id=$2 FOR SHARE"
_GOAL_NEW = (
    "INSERT INTO public.daily_goals(owner_kind,owner_id,id,title,why,due,color,state,idx,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$9) RETURNING " + _GOAL
)
_GOAL_SET = (
    "UPDATE public.daily_goals SET title=$3,why=$4,due=$5,color=$6,state=$7,idx=$8,updated_at=$9,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$10 RETURNING " + _GOAL
)
_GOAL_VERSION = "SELECT version FROM public.daily_goals WHERE owner_id=$1 AND id=$2"
_GOAL_DEL = "DELETE FROM public.daily_goals WHERE owner_id=$1 AND id=$2 RETURNING id"

_MILE = "id,goal_id,title,due,state,progress,progress_mode,idx,version"
_MILES = (
    "SELECT " + _MILE + " FROM public.daily_milestones WHERE owner_id=$1 ORDER BY goal_id, idx, id"
)
_MILE_NEW = (
    "INSERT INTO public.daily_milestones(owner_kind,owner_id,id,goal_id,title,due,state,progress,progress_mode,idx)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING " + _MILE
)
_MILE_SET = (
    "UPDATE public.daily_milestones SET goal_id=$3,title=$4,due=$5,state=$6,progress=$7,progress_mode=$8,"
    "idx=$9,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$10 RETURNING " + _MILE
)
_MILE_VERSION = "SELECT version FROM public.daily_milestones WHERE owner_id=$1 AND id=$2"
_MILE_DEL = "DELETE FROM public.daily_milestones WHERE owner_id=$1 AND id=$2 RETURNING id"

_KR = "id,goal_id,label,current,target,unit,version"
_KRS = "SELECT " + _KR + " FROM public.daily_key_results WHERE owner_id=$1 ORDER BY goal_id, id"
_KR_NEW = (
    "INSERT INTO public.daily_key_results(owner_kind,owner_id,id,goal_id,label,current,target,unit)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7) RETURNING " + _KR
)
_KR_SET = (
    "UPDATE public.daily_key_results SET goal_id=$3,label=$4,current=$5,target=$6,unit=$7,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$8 RETURNING " + _KR
)
_KR_VERSION = "SELECT version FROM public.daily_key_results WHERE owner_id=$1 AND id=$2"
_KR_DEL = "DELETE FROM public.daily_key_results WHERE owner_id=$1 AND id=$2 RETURNING id"

_MARKS = (
    "SELECT day,labels FROM public.daily_day_marks WHERE owner_id=$1 AND day BETWEEN $2 AND $3"
    " ORDER BY day LIMIT 400"
)
_MARK_SET = (
    "INSERT INTO public.daily_day_marks(owner_kind,owner_id,day,labels) VALUES ('user',$1,$2,$3)"
    " ON CONFLICT (owner_id,owner_kind,day) DO UPDATE SET labels=EXCLUDED.labels"
)
_MARK_DEL = "DELETE FROM public.daily_day_marks WHERE owner_id=$1 AND day=$2"
_CHECKINS = (
    "SELECT week,text,updated_at FROM public.daily_goal_checkins WHERE owner_id=$1"
    " ORDER BY week DESC LIMIT $2"
)
_CHECKIN_SET = (
    "INSERT INTO public.daily_goal_checkins(owner_kind,owner_id,week,text,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$4) ON CONFLICT (owner_id,owner_kind,week)"
    " DO UPDATE SET text=EXCLUDED.text,updated_at=EXCLUDED.updated_at RETURNING week,text,updated_at"
)


def _source(value: Any) -> Source:
    data = json.loads(value) if isinstance(value, str) else dict(value)
    bot = data.get("bot_id")
    return Source(data.get("kind", "user"), UUID(bot) if bot else None, data.get("note"))


def _source_json(source: Source) -> dict[str, Any]:
    data: dict[str, Any] = {"kind": source.kind}
    if source.bot_id is not None:
        data["bot_id"] = str(source.bot_id)
    if source.note:
        data["note"] = source.note[:200]
    return data


def _event(row: asyncpg.Record) -> Event:
    data = dict(row)
    data["remind_minutes"] = tuple(data["remind_minutes"])
    data["source"] = _source(data["source"])
    return Event(**data)


def _todo(row: asyncpg.Record) -> Todo:
    data = dict(row)
    data["source"] = _source(data["source"])
    return Todo(**data)


async def _conflict(
    conn: Connection, statement: str, user: UUID, key: UUID
) -> PlannerConflict | PlannerNotFound:
    current = await conn.fetchval(statement, user, key)
    return PlannerNotFound() if current is None else PlannerConflict(current)


class PostgresPlannerStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def events_between(
        self, ctx: TenantContext, start: datetime, end: datetime
    ) -> list[Event]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_event(row) for row in await conn.fetch(_EVENTS, ctx.user_id, start, end)]

    @tenant_query
    async def get_event(self, ctx: TenantContext, event_id: UUID) -> Event:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_EVENT_GET, ctx.user_id, event_id)
        if row is None:
            raise PlannerNotFound
        return _event(row)

    @tenant_query
    async def save_event(
        self, ctx: TenantContext, event: Event, now: datetime, *, expected: int | None = None
    ) -> Event:
        check_event(event)
        values = (
            event.title.strip(),
            event.starts_at,
            event.ends_at,
            event.all_day,
            event.kind,
            event.location,
            list(event.remind_minutes),
            _source_json(event.source),
        )
        async with self._db.tenant_transaction(ctx) as conn:
            if expected is None:
                try:
                    row = await conn.fetchrow(_EVENT_NEW, ctx.user_id, event.id, *values, now)
                except asyncpg.UniqueViolationError:
                    raise PlannerConflict(1) from None
            else:
                row = await conn.fetchrow(_EVENT_SET, ctx.user_id, event.id, *values, now, expected)
                if row is None:
                    raise await _conflict(conn, _EVENT_VERSION, ctx.user_id, event.id)
        assert row is not None
        return _event(row)

    @tenant_query
    async def delete_event(self, ctx: TenantContext, event_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_EVENT_DEL, ctx.user_id, event_id) is None:
                raise PlannerNotFound

    @tenant_query
    async def todos(
        self,
        ctx: TenantContext,
        *,
        states: tuple[TodoState, ...] = ("open",),
        due_before: datetime | None = None,
        limit: int = 200,
    ) -> list[Todo]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _TODOS, ctx.user_id, list(states), due_before, max(1, min(limit, 500))
            )
        return [_todo(row) for row in rows]

    @tenant_query
    async def get_todo(self, ctx: TenantContext, todo_id: UUID) -> Todo:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_TODO_GET, ctx.user_id, todo_id)
        if row is None:
            raise PlannerNotFound
        return _todo(row)

    @tenant_query
    async def save_todo(
        self, ctx: TenantContext, todo: Todo, now: datetime, *, expected: int | None = None
    ) -> Todo:
        check_todo(todo)
        values = (
            todo.title.strip(),
            todo.due_at,
            todo.due_kind,
            todo.priority,
            todo.goal_id,
            todo.state,
            todo.done_at,
            _source_json(todo.source),
        )
        async with self._db.tenant_transaction(ctx) as conn:
            if (
                todo.goal_id is not None
                and await conn.fetchval(_GOAL_EXISTS, ctx.user_id, todo.goal_id) is None
            ):
                raise PlannerNotFound
            if expected is None:
                try:
                    row = await conn.fetchrow(_TODO_NEW, ctx.user_id, todo.id, *values, now)
                except asyncpg.UniqueViolationError:
                    raise PlannerConflict(1) from None
            else:
                row = await conn.fetchrow(_TODO_SET, ctx.user_id, todo.id, *values, now, expected)
                if row is None:
                    raise await _conflict(conn, _TODO_VERSION, ctx.user_id, todo.id)
        assert row is not None
        return _todo(row)

    @tenant_query
    async def delete_todo(self, ctx: TenantContext, todo_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_TODO_DEL, ctx.user_id, todo_id) is None:
                raise PlannerNotFound

    @tenant_query
    async def goals(self, ctx: TenantContext) -> list[Goal]:
        async with self._db.tenant_transaction(ctx) as conn:
            goals = await conn.fetch(_GOALS, ctx.user_id)
            miles = await conn.fetch(_MILES, ctx.user_id)
            results = await conn.fetch(_KRS, ctx.user_id)
        by_goal: dict[UUID, tuple[list[Milestone], list[KeyResult]]] = {
            g["id"]: ([], []) for g in goals
        }
        for row in miles:
            if row["goal_id"] in by_goal:
                by_goal[row["goal_id"]][0].append(Milestone(**dict(row)))
        for row in results:
            if row["goal_id"] in by_goal:
                by_goal[row["goal_id"]][1].append(KeyResult(**dict(row)))
        return [
            Goal(
                **dict(row),
                milestones=tuple(by_goal[row["id"]][0]),
                key_results=tuple(by_goal[row["id"]][1]),
            )
            for row in goals
        ]

    @tenant_query
    async def save_goal(
        self, ctx: TenantContext, goal: Goal, now: datetime, *, expected: int | None = None
    ) -> Goal:
        check_goal(goal)
        values = (goal.title.strip(), goal.why.strip(), goal.due, goal.color, goal.state, goal.idx)
        async with self._db.tenant_transaction(ctx) as conn:
            if expected is None:
                try:
                    row = await conn.fetchrow(_GOAL_NEW, ctx.user_id, goal.id, *values, now)
                except asyncpg.UniqueViolationError:
                    raise PlannerConflict(1) from None
            else:
                row = await conn.fetchrow(_GOAL_SET, ctx.user_id, goal.id, *values, now, expected)
                if row is None:
                    raise await _conflict(conn, _GOAL_VERSION, ctx.user_id, goal.id)
        assert row is not None
        return Goal(**dict(row))

    @tenant_query
    async def delete_goal(self, ctx: TenantContext, goal_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_GOAL_DEL, ctx.user_id, goal_id) is None:
                raise PlannerNotFound

    @tenant_query
    async def save_milestone(
        self, ctx: TenantContext, milestone: Milestone, *, expected: int | None = None
    ) -> Milestone:
        check_milestone(milestone)
        m = milestone
        values = (m.goal_id, m.title.strip(), m.due, m.state, m.progress, m.progress_mode, m.idx)
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_GOAL_EXISTS, ctx.user_id, m.goal_id) is None:
                raise PlannerNotFound
            if expected is None:
                try:
                    row = await conn.fetchrow(_MILE_NEW, ctx.user_id, m.id, *values)
                except asyncpg.UniqueViolationError:
                    raise PlannerConflict(1) from None
            else:
                row = await conn.fetchrow(_MILE_SET, ctx.user_id, m.id, *values, expected)
                if row is None:
                    raise await _conflict(conn, _MILE_VERSION, ctx.user_id, m.id)
        assert row is not None
        return Milestone(**dict(row))

    @tenant_query
    async def delete_milestone(self, ctx: TenantContext, milestone_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_MILE_DEL, ctx.user_id, milestone_id) is None:
                raise PlannerNotFound

    @tenant_query
    async def save_key_result(
        self, ctx: TenantContext, result: KeyResult, *, expected: int | None = None
    ) -> KeyResult:
        check_key_result(result)
        r = result
        values = (r.goal_id, r.label.strip(), r.current, r.target, r.unit.strip())
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_GOAL_EXISTS, ctx.user_id, r.goal_id) is None:
                raise PlannerNotFound
            if expected is None:
                try:
                    row = await conn.fetchrow(_KR_NEW, ctx.user_id, r.id, *values)
                except asyncpg.UniqueViolationError:
                    raise PlannerConflict(1) from None
            else:
                row = await conn.fetchrow(_KR_SET, ctx.user_id, r.id, *values, expected)
                if row is None:
                    raise await _conflict(conn, _KR_VERSION, ctx.user_id, r.id)
        assert row is not None
        return KeyResult(**dict(row))

    @tenant_query
    async def delete_key_result(self, ctx: TenantContext, result_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_KR_DEL, ctx.user_id, result_id) is None:
                raise PlannerNotFound

    @tenant_query
    async def marks_between(self, ctx: TenantContext, start: date, end: date) -> list[DayMark]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_MARKS, ctx.user_id, start, end)
        return [DayMark(row["day"], tuple(row["labels"])) for row in rows]

    @tenant_query
    async def set_marks(self, ctx: TenantContext, day: date, labels: tuple[str, ...]) -> DayMark:
        clean = check_marks(labels)
        async with self._db.tenant_transaction(ctx) as conn:
            if clean:
                await conn.execute(_MARK_SET, ctx.user_id, day, list(clean))
            else:
                await conn.execute(_MARK_DEL, ctx.user_id, day)
        return DayMark(day, clean)

    @tenant_query
    async def checkins(self, ctx: TenantContext, *, limit: int = 12) -> list[Checkin]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_CHECKINS, ctx.user_id, max(1, min(limit, 52)))
        return [Checkin(r["week"], r["text"], r["updated_at"]) for r in rows]

    @tenant_query
    async def save_checkin(
        self, ctx: TenantContext, week: date, text: str, now: datetime
    ) -> Checkin:
        clean = check_checkin(week, text)
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_CHECKIN_SET, ctx.user_id, week, clean, now)
        assert row is not None
        return Checkin(row["week"], row["text"], row["updated_at"])
