"""PostgreSQL tasks, runs and steering messages."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database
from .events import PostgresEventLog
from .protocol import UnitOfWork
from .registry import tenant_query
from .tasks_protocol import (
    ACTIVE_RUN,
    TRANSITIONS,
    Run,
    RunNotFound,
    Steering,
    SteeringKind,
    Task,
    TaskChanges,
    TaskConflict,
    TaskDraft,
    TaskFilter,
    TaskNotFound,
    Transition,
    run_event,
    run_status_after,
    task_event,
)

_TASK = """id, bot_id, scope_id, conversation_id, title, description, status, waiting_on,
      waiting_reason, progress, priority, parent_id, created_by, version, created_at,
      updated_at"""
_RUN = """id, task_id, bot_id, attempt, status, lease_epoch, checkpoint, summary, error_code,
      started_at, ended_at"""
_INSERT = f"""
    INSERT INTO public.tasks (
      id, owner_kind, owner_id, bot_id, scope_id, conversation_id, title, description,
      priority, parent_id, created_by, created_at, updated_at
    ) VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $11)
    RETURNING {_TASK}
"""
_GET = f"SELECT {_TASK} FROM public.tasks WHERE id = $1"
_LOCK = f"SELECT {_TASK} FROM public.tasks WHERE id = $1 FOR UPDATE"
_LIST = f"""
    SELECT {_TASK} FROM public.tasks
    WHERE ($1::uuid IS NULL OR bot_id = $1)
      AND ($2::text IS NULL OR status = $2)
      AND ($3::text IS NULL OR scope_id = $3)
    ORDER BY created_at DESC, id DESC LIMIT $4
"""
_UPDATE = f"""
    UPDATE public.tasks SET title = $3, description = $4, priority = $5, progress = $6,
      version = version + 1, updated_at = $7
    WHERE id = $1 AND version = $2
    RETURNING {_TASK}
"""
_VERSION = "SELECT version FROM public.tasks WHERE id = $1"
_MOVE = f"""
    UPDATE public.tasks SET status = $2, waiting_on = $3, waiting_reason = $4,
      version = version + 1, updated_at = $5
    WHERE id = $1
    RETURNING {_TASK}
"""
_ACTIVE_RUN = f"""
    SELECT {_RUN} FROM public.runs
    WHERE task_id = $1 AND status IN ('running', 'waiting') FOR UPDATE
"""
_END_RUN = f"""
    UPDATE public.runs SET status = $2,
      ended_at = CASE WHEN $2 IN ('running', 'waiting') THEN NULL ELSE $3::timestamptz END,
      summary = COALESCE($4, summary), error_code = COALESCE($5, error_code)
    WHERE id = $1
    RETURNING {_RUN}
"""
_BOT = "SELECT max_concurrent_runs, status FROM public.bots WHERE id = $1 FOR UPDATE"
_USER_LOCK = "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended($1::text, 7))"
_BOT_ACTIVE = """
    SELECT pg_catalog.count(*) FROM public.runs
    WHERE bot_id = $1 AND status IN ('running', 'waiting')
"""
_USER_ACTIVE = "SELECT pg_catalog.count(*) FROM public.runs WHERE status IN ('running', 'waiting')"
_NEXT = f"""
    SELECT {_TASK} FROM public.tasks
    WHERE bot_id = $1 AND status = 'queued'
    ORDER BY priority DESC, created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
"""
_LAST_RUN = f"""
    SELECT {_RUN} FROM public.runs WHERE task_id = $1 ORDER BY attempt DESC LIMIT 1
"""
_START = f"""
    INSERT INTO public.runs (
      id, owner_kind, owner_id, task_id, bot_id, attempt, status, lease_epoch, checkpoint,
      started_at
    ) VALUES ($1, 'user', $2, $3, $4, $5, 'running', $6, $7, $8)
    RETURNING {_RUN}
"""
_RUNNING = f"""
    UPDATE public.tasks SET status = 'running', waiting_on = NULL, waiting_reason = NULL,
      version = version + 1, updated_at = $2
    WHERE id = $1
    RETURNING {_TASK}
"""
_CHECKPOINT = """
    UPDATE public.runs SET checkpoint = $2
    WHERE id = $1 AND status IN ('running', 'waiting')
    RETURNING task_id
"""
_PROGRESS = "UPDATE public.tasks SET progress = $2 WHERE id = $1"
_RUNS = f"SELECT {_RUN} FROM public.runs WHERE task_id = $1 ORDER BY attempt"
_GET_RUN = f"SELECT {_RUN} FROM public.runs WHERE id = $1"
_STEER = """
    INSERT INTO public.steering_messages
      (id, owner_kind, owner_id, run_id, message_id, kind, created_at)
    SELECT $1, 'user', $2, r.id, $4, $5, $6 FROM public.runs AS r
    WHERE r.id = $3 AND r.status IN ('running', 'waiting')
    RETURNING id, run_id, message_id, kind, created_at
"""
_TAKE = """
    UPDATE public.steering_messages SET delivered_at = $2
    WHERE run_id = $1 AND delivered_at IS NULL
    RETURNING id, run_id, message_id, kind, created_at
"""


def _json(value: object) -> JsonObject:
    return cast(JsonObject, json.loads(value) if isinstance(value, str) else value)


def _task(row: asyncpg.Record) -> Task:
    return Task(
        id=row["id"],
        bot_id=row["bot_id"],
        scope_id=row["scope_id"],
        conversation_id=row["conversation_id"],
        title=row["title"],
        description=row["description"],
        status=row["status"],
        waiting_on=row["waiting_on"],
        waiting_reason=row["waiting_reason"],
        progress=_json(row["progress"]),
        priority=row["priority"],
        parent_id=row["parent_id"],
        created_by=_json(row["created_by"]),
        version=row["version"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _run(row: asyncpg.Record) -> Run:
    return Run(
        id=row["id"],
        task_id=row["task_id"],
        bot_id=row["bot_id"],
        attempt=row["attempt"],
        status=row["status"],
        lease_epoch=row["lease_epoch"],
        checkpoint=_json(row["checkpoint"]),
        summary=row["summary"],
        error_code=row["error_code"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
    )


def _steering(row: asyncpg.Record) -> Steering:
    return Steering(row["id"], row["run_id"], row["message_id"], row["kind"], row["created_at"])


class PostgresTaskStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    @tenant_query
    async def create(
        self, ctx: TenantContext, draft: TaskDraft, now: datetime, *, work: UnitOfWork | None = None
    ) -> Task:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            try:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        _INSERT,
                        draft.id,
                        ctx.user_id,
                        draft.bot_id,
                        draft.scope_id,
                        draft.conversation_id,
                        draft.title,
                        draft.description,
                        draft.priority,
                        draft.parent_id,
                        draft.created_by,
                        now,
                    )
            except asyncpg.ForeignKeyViolationError:
                raise TaskNotFound from None
            assert row is not None
            task = _task(row)
            await self._events.append(ctx, task_event(ctx, task, "task.created"), uow=unit)
            return task

    @tenant_query
    async def get(self, ctx: TenantContext, task_id: UUID) -> Task | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, task_id)
        return None if row is None else _task(row)

    @tenant_query
    async def list_tasks(
        self, ctx: TenantContext, filters: TaskFilter, *, limit: int = 50
    ) -> list[Task]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _LIST, filters.bot_id, filters.status, filters.scope_id, max(1, min(limit, 200))
            )
        return [_task(row) for row in rows]

    @tenant_query
    async def update(
        self,
        ctx: TenantContext,
        task_id: UUID,
        changes: TaskChanges,
        expected_version: int,
        now: datetime,
    ) -> Task:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            current_row = await conn.fetchrow(_GET, task_id)
            if current_row is None:
                raise TaskNotFound
            current = _task(current_row)
            row = await conn.fetchrow(
                _UPDATE,
                task_id,
                expected_version,
                current.title if changes.title is None else changes.title,
                current.description if changes.description is None else changes.description,
                current.priority if changes.priority is None else changes.priority,
                current.progress if changes.progress is None else changes.progress,
                now,
            )
            if row is None:
                raise TaskConflict(int(await conn.fetchval(_VERSION, task_id)))
            task = _task(row)
            await self._events.append(ctx, task_event(ctx, task, "task.updated"), uow=unit)
            return task

    @tenant_query
    async def transition(
        self,
        ctx: TenantContext,
        task_id: UUID,
        change: Transition,
        expected_version: int | None,
        now: datetime,
    ) -> Task:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_LOCK, task_id)
            if row is None:
                raise TaskNotFound
            current = _task(row)
            if expected_version is not None and current.version != expected_version:
                raise TaskConflict(current.version)
            if change.to not in TRANSITIONS[current.status]:
                raise TaskConflict(current.version, reason="transition")
            moved = await conn.fetchrow(
                _MOVE, task_id, change.to, change.waiting_on, change.reason, now
            )
            assert moved is not None
            task = _task(moved)
            await self._events.append(ctx, task_event(ctx, task, "task.updated"), uow=unit)
            run_status = run_status_after(change.to, lost=change.lost)
            active = await conn.fetchrow(_ACTIVE_RUN, task_id)
            if active is not None and run_status is not None:
                ended = await conn.fetchrow(
                    _END_RUN, active["id"], run_status, now, change.summary, change.error_code
                )
                assert ended is not None
                run = _run(ended)
                if run.status not in ACTIVE_RUN:
                    await self._events.append(ctx, run_event(ctx, run, "run.ended"), uow=unit)
            return task

    @tenant_query
    async def start_next(
        self, ctx: TenantContext, bot_id: UUID, run_id: UUID, now: datetime, *, user_limit: int
    ) -> Run | None:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            bot = await conn.fetchrow(_BOT, bot_id)
            if bot is None or bot["status"] != "active":
                return None
            await conn.execute(_USER_LOCK, str(ctx.user_id))
            if await conn.fetchval(_BOT_ACTIVE, bot_id) >= bot["max_concurrent_runs"]:
                return None
            if await conn.fetchval(_USER_ACTIVE) >= user_limit:
                return None
            row = await conn.fetchrow(_NEXT, bot_id)
            if row is None:
                return None
            task = _task(row)
            last = await conn.fetchrow(_LAST_RUN, task.id)
            attempt = 1 if last is None else last["attempt"] + 1
            epoch = 0 if last is None else last["lease_epoch"] + 1
            checkpoint = {} if last is None else _json(last["checkpoint"])
            started = await conn.fetchrow(
                _START, run_id, ctx.user_id, task.id, bot_id, attempt, epoch, checkpoint, now
            )
            assert started is not None
            running = await conn.fetchrow(_RUNNING, task.id, now)
            assert running is not None
            run = _run(started)
            await self._events.append(
                ctx, task_event(ctx, _task(running), "task.updated"), uow=unit
            )
            await self._events.append(ctx, run_event(ctx, run, "run.started"), uow=unit)
            return run

    @tenant_query
    async def checkpoint(
        self, ctx: TenantContext, run_id: UUID, checkpoint: JsonObject, progress: JsonObject | None
    ) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            task_id = await conn.fetchval(_CHECKPOINT, run_id, checkpoint)
            if task_id is None:
                raise RunNotFound
            if progress is not None:
                await conn.execute(_PROGRESS, task_id, progress)

    @tenant_query
    async def runs(self, ctx: TenantContext, task_id: UUID) -> list[Run]:
        async with self._database.tenant_transaction(ctx) as conn:
            return [_run(row) for row in await conn.fetch(_RUNS, task_id)]

    @tenant_query
    async def get_run(self, ctx: TenantContext, run_id: UUID) -> Run | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET_RUN, run_id)
        return None if row is None else _run(row)

    @tenant_query
    async def steer(
        self,
        ctx: TenantContext,
        steering_id: UUID,
        run_id: UUID,
        kind: SteeringKind,
        message_id: UUID | None,
        now: datetime,
    ) -> Steering:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _STEER, steering_id, ctx.user_id, run_id, message_id, kind, now
            )
        if row is None:
            raise RunNotFound
        return _steering(row)

    @tenant_query
    async def take_steering(
        self, ctx: TenantContext, run_id: UUID, now: datetime
    ) -> list[Steering]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_TAKE, run_id, now)
        return sorted((_steering(row) for row in rows), key=lambda s: (s.created_at, s.id))
