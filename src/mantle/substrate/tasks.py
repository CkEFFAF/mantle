"""PostgreSQL tasks, runs and steering messages."""

import json
from collections.abc import Collection
from dataclasses import replace
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId

from .channel_queue import count_activity
from .conversations import PostgresConversationStore
from .database import Connection, Database
from .device_access import close_run_reviews
from .device_access_protocol import APPLY_APPROVAL
from .episodes_protocol import EPISODE_IDLE_SECONDS, EpisodeKind, EpisodeTarget, close_episode_job
from .events import PostgresEventLog
from .inbox_delivery import schedule_notice
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft
from .protocol import UnitOfWork
from .registry import tenant_query
from .sealed_json import Unavailable, seal, unseal
from .tasks_protocol import (
    ACTIVE_RUN,
    DEVICE_RECHECK,
    HANDOFF_FINISHED,
    PENDING_ACTION,
    REPLY_ID,
    RUN_LEASE_SECONDS,
    TEAM,
    TERMINAL,
    TRANSITIONS,
    ChatWork,
    InvalidTask,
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
    keep_wake,
    next_attempt_checkpoint,
    owns_run_lease,
    resume_marker,
    run_event,
    run_status_after,
    task_event,
    wake_checkpoint,
)
from .teams_protocol import HELD_UP, LATE_AFTER
from .wake import snapshot
from .wake_protocol import WakeFacts, WakePacket

_TASK = """id, bot_id, scope_id, conversation_id, title, description, status, waiting_on,
      waiting_reason, progress, priority, parent_id, created_by, version, created_at,
      updated_at, (device_job IS NOT NULL) AS has_device_job, trigger_id, workflow_run_id,
      EXISTS (SELECT 1 FROM public.background_commands AS c
              WHERE c.owner_id = tasks.owner_id AND c.task_id = tasks.id
                AND c.told_at IS NULL) AS background"""
_RUN = """id, task_id, bot_id, attempt, status, lease_epoch, checkpoint, summary, error_code,
      started_at, ended_at, lease_expires_at, tainted_by, device_id"""
_INSERT = f"""
    INSERT INTO public.tasks (
      id, owner_kind, owner_id, bot_id, scope_id, conversation_id, title, description,
      priority, parent_id, created_by, created_at, updated_at,device_job,trigger_id,workflow_run_id
    ) VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $11, $12, $13, $14)
    RETURNING {_TASK}
"""
_GET = f"SELECT {_TASK} FROM public.tasks WHERE id = $1"
# State writes serialize with the lease without blocking message foreign key checks.
_EDITABLE = f"SELECT {_TASK} FROM public.tasks WHERE id = $1 AND kind = 'regular'"
_LOCK = f"SELECT {_TASK} FROM public.tasks WHERE id = $1 AND kind = 'regular' FOR NO KEY UPDATE"
_LIST = f"""
    SELECT {_TASK} FROM public.tasks
    WHERE ($1::uuid IS NULL OR bot_id = $1)
      AND ($2::text IS NULL OR status = $2)
      AND ($3::text IS NULL OR scope_id = $3)
      AND ($4::uuid IS NULL OR conversation_id = $4)
      AND (NOT $5 OR status IN ('queued', 'running', 'waiting', 'paused'))
      AND ($6::timestamptz IS NULL OR (created_at, id) < ($6, $7::uuid))
      AND ($8::text IS NULL OR waiting_on = $8)
    ORDER BY created_at DESC, id DESC LIMIT $9
"""
_UPDATE = f"""
    UPDATE public.tasks SET title = $3, description = $4, priority = $5, progress = $6,
      version = version + 1, updated_at = $7
    WHERE id = $1 AND version = $2
    RETURNING {_TASK}
"""
_STOP_TEAM = f"""
    UPDATE public.tasks SET created_by = created_by || '{{"team_stopped": true}}'::jsonb,
      version = version + 1, updated_at = $2
    WHERE id = $1 AND kind = 'regular' AND created_by ? 'team'
    RETURNING {_TASK}
"""
_VERSION = "SELECT version FROM public.tasks WHERE id = $1"
_MOVE = f"""
    UPDATE public.tasks SET status = $2, waiting_on = $3, waiting_reason = $4,
      version = version + 1, transition_version=version+1, updated_at = $5
    WHERE id = $1
    RETURNING {_TASK}
"""
_ACTIVE_RUN = f"""
    SELECT {_RUN} FROM public.runs
    WHERE task_id = $1 AND status IN ('running', 'waiting') FOR NO KEY UPDATE
"""
_END_RUN = f"""
    UPDATE public.runs SET status = $2, checkpoint = (checkpoint - $7::text[]) || $6::jsonb,
      ended_at = CASE WHEN $2 IN ('running', 'waiting') THEN NULL ELSE $3::timestamptz END,
      worked = worked + CASE WHEN status = 'running' AND $2 = 'waiting'
        THEN GREATEST($3::timestamptz - COALESCE(resumed_at, started_at), '0'::interval)
        ELSE '0'::interval END,
      resumed_at = CASE WHEN status = 'waiting' AND $2 = 'running' THEN $3::timestamptz
                        ELSE resumed_at END,
      summary = COALESCE($4, summary), error_code = COALESCE($5, error_code),
      lease_expires_at = CASE WHEN $2 = 'waiting' THEN lease_expires_at ELSE NULL END,
      lease_epoch = CASE WHEN status = 'waiting' AND $2 = 'running'
                              AND lease_expires_at IS NOT NULL THEN lease_epoch + 1
                        ELSE lease_epoch END
    WHERE id = $1
    RETURNING {_RUN}
"""
_BOT = "SELECT max_concurrent_runs, status FROM public.bots WHERE id = $1 FOR UPDATE"
_USER_LOCK = "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended($1::text, 7))"
_BOT_ACTIVE = """
    SELECT pg_catalog.count(*) FROM public.runs AS r JOIN public.tasks AS t
      ON (t.id, t.owner_id) = (r.task_id, r.owner_id)
    WHERE r.bot_id = $1 AND r.status IN ('running', 'waiting')
      AND (r.status = 'running' OR t.waiting_on IS DISTINCT FROM 'user')
"""
_USER_ACTIVE = """
    SELECT pg_catalog.count(*) FROM public.runs AS r JOIN public.tasks AS t
      ON (t.id, t.owner_id) = (r.task_id, r.owner_id)
    WHERE r.status IN ('running', 'waiting')
      AND (r.status = 'running' OR t.waiting_on IS DISTINCT FROM 'user')
"""
_NEXT = f"""
    SELECT {_TASK} FROM public.tasks
    WHERE bot_id = $1 AND status = 'queued' AND kind = 'regular'
    ORDER BY priority DESC, created_at, id LIMIT 1 FOR NO KEY UPDATE SKIP LOCKED
"""
_LAST_RUN = f"""
    SELECT {_RUN} FROM public.runs WHERE task_id = $1 ORDER BY attempt DESC LIMIT 1
"""
_START = f"""
    INSERT INTO public.runs (
      id, owner_kind, owner_id, task_id, bot_id, attempt, status, lease_epoch, checkpoint,
      started_at, tainted_by, episode_request
    ) VALUES ($1, 'user', $2, $3, $4, $5, 'running', $6, $7, $8, $9, $10)
    RETURNING {_RUN}
"""
_RUNNING = f"""
    UPDATE public.tasks SET status = 'running', waiting_on = NULL, waiting_reason = NULL,
      version = version + 1, transition_version=version+1, updated_at = $2
    WHERE id = $1
    RETURNING {_TASK}
"""
_CHECKPOINT = """
    UPDATE public.runs SET checkpoint = $2, tainted_by = $3
    WHERE id = $1 AND status IN ('running', 'waiting')
    RETURNING task_id
"""
_PROGRESS = "UPDATE public.tasks SET progress = $2 WHERE id = $1"
_RUNS = f"SELECT {_RUN} FROM public.runs WHERE task_id = $1 ORDER BY attempt"
_GET_RUN = f"SELECT {_RUN} FROM public.runs WHERE id = $1"
_LOCK_RUN = f"SELECT {_RUN} FROM public.runs WHERE id = $1 FOR NO KEY UPDATE"
_LOCK_BATCH_RUNS = f"""
    SELECT {_RUN} FROM public.runs
    WHERE id=ANY($1::uuid[]) AND task_id=ANY($2::uuid[])
    ORDER BY id FOR NO KEY UPDATE
"""
_LOCK_TASK_ID = "SELECT id FROM public.tasks WHERE id = $1 FOR NO KEY UPDATE"
_RUN_TASK_ID = "SELECT task_id FROM public.runs WHERE id = $1"
_CLAIM_RUN = f"""
    UPDATE public.runs SET lease_expires_at = $2, device_id=$4,
      lease_epoch=lease_epoch+CASE WHEN $4::uuid IS NULL THEN 0 ELSE 1 END
    WHERE id = $1 AND status = 'running' AND lease_expires_at IS NULL
      AND ($3::integer IS NULL OR lease_epoch = $3)
      AND ($4::uuid IS NULL OR EXISTS (SELECT 1 FROM public.devices d WHERE d.id=$4
           AND d.revoked_at IS NULL AND d.cert_expires_at>$5))
    RETURNING {_RUN}
"""
_RENEW_RUN = """
    UPDATE public.runs SET lease_expires_at = $4
    WHERE id = $1 AND lease_epoch = $2 AND status = 'running' AND lease_expires_at > $3
      AND device_id IS NOT DISTINCT FROM $5::uuid
    RETURNING id
"""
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
_OWNER_WAITS = """
    SELECT EXISTS (
        SELECT FROM public.steering_messages AS s
        LEFT JOIN public.messages AS m ON m.id = s.message_id
        WHERE s.run_id = $1 AND s.delivered_at IS NULL
          AND (s.kind = 'interrupt' OR (m.author_kind = 'user' AND m.author_id = $2))
    )
"""
_CHAT_WORK = """
    SELECT r.task_id, r.id, r.resumed_at,
      COALESCE(r.resumed_at, r.started_at) - r.worked AS started_at, COALESCE(
        array_agg(s.message_id ORDER BY s.created_at, s.id)
          FILTER (WHERE s.message_id IS NOT NULL AND s.delivered_at IS NULL), '{}'
    ) AS unread
    FROM public.runs AS r LEFT JOIN public.steering_messages AS s ON s.run_id = r.id
    WHERE r.task_id = ANY($1::uuid[]) AND r.status IN ('running', 'waiting')
    GROUP BY r.task_id, r.id, r.started_at, r.resumed_at, r.worked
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
        has_device_job=row["has_device_job"],
        trigger_id=row["trigger_id"],
        workflow_run_id=row["workflow_run_id"],
        background=row["background"],
    )


async def _list_tasks(conn: Connection, filters: TaskFilter, limit: int) -> list[Task]:
    rows = await conn.fetch(
        _LIST,
        filters.bot_id,
        filters.status,
        filters.scope_id,
        filters.conversation_id,
        filters.active_only,
        filters.cursor[0] if filters.cursor else None,
        filters.cursor[1] if filters.cursor else None,
        filters.waiting_on,
        max(1, min(limit, 200)),
    )
    return [_task(row) for row in rows]


def _run(row: asyncpg.Record) -> Run:
    return Run(
        id=row["id"],
        task_id=row["task_id"],
        bot_id=row["bot_id"],
        attempt=row["attempt"],
        status=row["status"],
        lease_epoch=row["lease_epoch"],
        device_id=row["device_id"],
        checkpoint=_json(row["checkpoint"]),
        summary=row["summary"],
        error_code=row["error_code"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        lease_expires_at=row["lease_expires_at"],
        tainted_by=tuple(row["tainted_by"]),
    )


def _steering(row: asyncpg.Record) -> Steering:
    return Steering(row["id"], row["run_id"], row["message_id"], row["kind"], row["created_at"])


class PostgresSupervisionWork:
    """Discover due identifiers, leaving execution and recovery tenant scoped."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def due_runs(self, now: datetime, limit: int = 32) -> list[tuple[UUID, UUID]]:
        async with self._database.unscoped_transaction() as conn:
            rows = await conn.fetch("SELECT * FROM admin.supervision_due_runs($1, $2)", now, limit)
        return [(row["owner_id"], row["run_id"]) for row in rows]

    async def queued_bots(self, user_limit: int, limit: int = 32) -> list[tuple[UUID, UUID]]:
        async with self._database.unscoped_transaction() as conn:
            rows = await conn.fetch(
                "SELECT * FROM admin.supervision_queued_bots($1, $2)", user_limit, limit
            )
        return [(row["owner_id"], row["bot_id"]) for row in rows]


def _job_aad(ctx: TenantContext, task_id: UUID) -> bytes:
    return b"mantle:device-job:v1:" + ctx.user_id.bytes + task_id.bytes


class PostgresTaskStore:
    def __init__(
        self, database: Database, events: PostgresEventLog, *, close_episodes: bool = False
    ) -> None:
        self._database = database
        self._events = events
        self._episode_jobs = PostgresJobQueue(database) if close_episodes else None

    @tenant_query
    async def device_job(self, ctx: TenantContext, task_id: UUID) -> JsonObject | None:
        async with self._database.tenant_transaction(ctx) as conn:
            envelope = await conn.fetchval(
                "SELECT device_job FROM public.tasks WHERE id=$1", task_id
            )
        if envelope is None:
            return None
        try:
            return unseal(self._database.action_keys, _json(envelope), _job_aad(ctx, task_id))
        except Unavailable:
            return None

    @tenant_query
    async def create(
        self, ctx: TenantContext, draft: TaskDraft, now: datetime, *, work: UnitOfWork | None = None
    ) -> Task:
        envelope = None
        if draft.device_job is not None:
            try:
                envelope = seal(
                    self._database.action_keys, draft.device_job, _job_aad(ctx, draft.id), 49152
                )
            except Unavailable:
                raise InvalidTask("Job encryption unavailable") from None
            if envelope is None:
                raise InvalidTask("Device job too large")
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
                        envelope,
                        draft.trigger_id,
                        draft.workflow_run_id,
                    )
            except asyncpg.ForeignKeyViolationError:
                raise TaskNotFound from None
            assert row is not None
            task = _task(row)
            await self._events.append(ctx, task_event(ctx, task, "task.created"), uow=unit)
            return task

    @tenant_query
    async def get(
        self,
        ctx: TenantContext,
        task_id: UUID,
        *,
        work: UnitOfWork | None = None,
        lock: bool = False,
    ) -> Task | None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_LOCK if lock else _GET, task_id)
        return None if row is None else _task(row)

    @tenant_query
    async def list_tasks(
        self, ctx: TenantContext, filters: TaskFilter, *, limit: int = 50
    ) -> list[Task]:
        async with self._database.tenant_transaction(ctx) as conn:
            return await _list_tasks(conn, filters, limit)

    @tenant_query
    async def update(
        self,
        ctx: TenantContext,
        task_id: UUID,
        changes: TaskChanges,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Task:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            current_row = await conn.fetchrow(_EDITABLE, task_id)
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
        *,
        work: UnitOfWork | None = None,
        lease: Run | None = None,
    ) -> Task:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_LOCK, task_id)
            if row is None:
                raise TaskNotFound
            current = _task(row)
            active = await conn.fetchrow(_ACTIVE_RUN, task_id)
            if lease is not None and not owns_run_lease(
                None if active is None else _run(active), lease, now, expired=change.lost
            ):
                raise RunNotFound
            if expected_version is not None and current.version != expected_version:
                raise TaskConflict(current.version)
            if change.to not in TRANSITIONS[current.status]:
                raise TaskConflict(current.version, reason="transition")
            moved = await conn.fetchrow(
                _MOVE, task_id, change.to, change.waiting_on, change.reason, now
            )
            assert moved is not None
            task = _task(moved)
            if self._database.channels_enabled and task.status in ("done", "failed"):
                await count_activity(
                    conn,
                    ctx.user_id,
                    completed=int(task.status == "done"),
                    failed=int(task.status == "failed"),
                )
            event = await self._events.append(ctx, task_event(ctx, task, "task.updated"), uow=unit)
            if current.status == "waiting" and current.waiting_on != "approval":
                await schedule_notice(
                    self._database, unit, now, "task", task.id, event.id, closed=True
                )
            if task.status in ("waiting", "failed", "done") and task.waiting_on != "approval":
                await schedule_notice(
                    self._database,
                    unit,
                    now,
                    "task",
                    task.id,
                    event.id,
                    status=task.status,
                    waiting_on=task.waiting_on,
                    transition_version=task.version,
                )
            in_team = TEAM in task.created_by
            if (task.status in ("done", "failed") and REPLY_ID in task.created_by) or (
                in_team and task.status in TERMINAL
            ):
                await PostgresJobQueue(self._database).enqueue(
                    JobDraft(
                        "interactive",
                        HANDOFF_FINISHED,
                        now,
                        f"{HANDOFF_FINISHED}:{task.id}",
                        ctx.user_id,
                        {"task_id": str(task.id)},
                    ),
                    now,
                    work=unit,
                )
            if in_team and task.waiting_on in HELD_UP:
                # The others may be done long before the device is back.
                await PostgresJobQueue(self._database).enqueue(
                    JobDraft(
                        "interactive",
                        HANDOFF_FINISHED,
                        now + LATE_AFTER,
                        f"handoff.late:{task.id}:{task.version}",
                        ctx.user_id,
                        {"task_id": str(task.id)},
                    ),
                    now,
                    work=unit,
                )
            run_status = run_status_after(change.to, lost=change.lost)
            if active is not None and run_status is not None:
                ended = await conn.fetchrow(
                    _END_RUN,
                    active["id"],
                    run_status,
                    now,
                    change.summary,
                    change.error_code,
                    {**change.note, **resume_marker(current, run_status)},
                    [*PENDING_ACTION] if change.set_aside else [],
                )
                assert ended is not None
                run = _run(ended)
                if task.has_device_job and task.waiting_on == "device":
                    await PostgresJobQueue(self._database).enqueue(
                        JobDraft(
                            "background",
                            DEVICE_RECHECK,
                            now + timedelta(seconds=15),
                            f"device.recheck:{run.id}:{task.version}",
                            ctx.user_id,
                            {"run_id": str(run.id), "epoch": str(run.lease_epoch)},
                        ),
                        now,
                        work=unit,
                    )
                approval_id = run.checkpoint.get("approval_id")
                if task.waiting_on == "approval" and isinstance(approval_id, str):
                    # A decision may have arrived before the wait committed.
                    # Recheck after commit even if this process stops here.
                    await PostgresJobQueue(self._database).enqueue(
                        JobDraft(
                            "interactive",
                            APPLY_APPROVAL,
                            now,
                            f"approval.wait:{approval_id}",
                            ctx.user_id,
                            {"approval_id": approval_id},
                        ),
                        now,
                        work=unit,
                    )
                if run.status not in ACTIVE_RUN:
                    await close_run_reviews(self._database, self._events, ctx, unit, run.id, now)
                    if run.status != "done":
                        await PostgresConversationStore(
                            self._database, self._events
                        )._fail_run_streams(ctx, run.id, unit)
                    await self._events.append(ctx, run_event(ctx, run, "run.ended"), uow=unit)
                    if self._episode_jobs is not None:
                        kind: EpisodeKind = (
                            "agent_session" if run.checkpoint.get("acp_session") else "run"
                        )
                        draft = close_episode_job(ctx.user_id, EpisodeTarget(kind, run.id), now)
                        if kind == "agent_session":
                            draft = replace(
                                draft, run_after=now + timedelta(seconds=EPISODE_IDLE_SECONDS)
                            )
                        await self._episode_jobs.enqueue(draft, now, work=unit)
            return task

    @tenant_query
    async def stop_team(self, ctx: TenantContext, root_id: UUID, now: datetime) -> Task:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_STOP_TEAM, root_id, now)
            if row is None:
                raise TaskNotFound
            task = _task(row)
            await self._events.append(ctx, task_event(ctx, task, "task.updated"), uow=unit)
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
            checkpoint = {} if last is None else next_attempt_checkpoint(_json(last["checkpoint"]))
            tainted_by = [] if last is None else last["tainted_by"]
            if last is None and (task.trigger_id or task.workflow_run_id):
                tainted_by = [f"task:{task.id}"]
            episode_request = None
            if self._episode_jobs is not None and task.conversation_id is None:
                episode_request = f"{task.title}\n\n{task.description}".rstrip()
            started = await conn.fetchrow(
                _START,
                run_id,
                ctx.user_id,
                task.id,
                bot_id,
                attempt,
                epoch,
                checkpoint,
                now,
                tainted_by,
                episode_request,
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
    async def wake_facts(self, ctx: TenantContext, lease: Run, now: datetime) -> WakeFacts:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET_RUN, lease.id)
            if (
                lease.lease_expires_at is None
                or row is None
                or not owns_run_lease(run := _run(row), lease, now)
            ):
                raise RunNotFound
            found = await conn.fetchrow(_GET, run.task_id)
            if found is None:
                raise RunNotFound
            return await snapshot(conn, ctx, _task(found), run, now)

    @tenant_query
    async def save_wake(
        self, ctx: TenantContext, lease: Run, packet: WakePacket, now: datetime, *, work: UnitOfWork
    ) -> bool:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            run = await self._locked_run(conn, lease.id)
            if lease.lease_expires_at is None or run is None or not owns_run_lease(run, lease, now):
                raise RunNotFound
            saved = wake_checkpoint(run, packet)
            if saved is None:
                return False
            await conn.execute(
                "UPDATE public.runs SET checkpoint=$2,wake=$3 WHERE id=$1",
                run.id,
                saved,
                {"role": "system", "content": [packet.notice()]},
            )
            return True

    @tenant_query
    async def checkpoint(
        self,
        ctx: TenantContext,
        run_id: UUID,
        checkpoint: JsonObject,
        progress: JsonObject | None,
        *,
        fence: tuple[Run, datetime] | None = None,
        tainted_by: Collection[RefId] = (),
    ) -> None:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            run = await self._locked_run(conn, run_id)
            if run is None or (fence is not None and not owns_run_lease(run, *fence)):
                raise RunNotFound
            sources = sorted(set(run.tainted_by).union(tainted_by))
            task_id = await conn.fetchval(_CHECKPOINT, run_id, keep_wake(run, checkpoint), sources)
            if task_id is None:
                raise RunNotFound
            if progress is not None:
                await conn.execute(_PROGRESS, task_id, progress)
                await self._events.append(ctx, run_event(ctx, run, "run.progress"), uow=unit)

    @tenant_query
    async def runs(
        self, ctx: TenantContext, task_id: UUID, *, work: UnitOfWork | None = None
    ) -> list[Run]:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            return [_run(row) for row in await conn.fetch(_RUNS, task_id)]

    @tenant_query
    async def get_run(self, ctx: TenantContext, run_id: UUID) -> Run | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET_RUN, run_id)
        return None if row is None else _run(row)

    @tenant_query
    async def claim_run(
        self,
        ctx: TenantContext,
        run_id: UUID,
        now: datetime,
        *,
        epoch: int | None = None,
        device_id: UUID | None = None,
    ) -> Run | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _CLAIM_RUN,
                run_id,
                now + timedelta(seconds=RUN_LEASE_SECONDS),
                epoch,
                device_id,
                now,
            )
        return None if row is None else _run(row)

    @tenant_query
    async def renew_run(self, ctx: TenantContext, run: Run, now: datetime) -> bool:
        async with self._database.tenant_transaction(ctx) as conn:
            return (
                await conn.fetchval(
                    _RENEW_RUN,
                    run.id,
                    run.lease_epoch,
                    now,
                    now + timedelta(seconds=RUN_LEASE_SECONDS),
                    run.device_id,
                )
                is not None
            )

    async def _locked_runs(self, conn: Connection, run_ids: set[UUID]) -> dict[UUID, Run]:
        # Like _locked_run, lock the parent tasks first. Use a stable order across devices.
        ids = sorted(run_ids)
        # Keep the two tenant-filtered lookups independent. A subquery here can
        # turn into a repeated scan of the runs table under row-level security.
        parents = await conn.fetch("SELECT task_id FROM public.runs WHERE id=ANY($1::uuid[])", ids)
        tasks = await conn.fetch(
            "SELECT id FROM public.tasks WHERE id=ANY($1::uuid[]) ORDER BY id FOR NO KEY UPDATE",
            [parent["task_id"] for parent in parents],
        )
        rows = await conn.fetch(_LOCK_BATCH_RUNS, ids, [task["id"] for task in tasks])
        return {row["id"]: _run(row) for row in rows}

    async def _locked_run(self, conn: Connection, run_id: UUID) -> Run | None:
        task_id = await conn.fetchval(_RUN_TASK_ID, run_id)
        if task_id is None or await conn.fetchval(_LOCK_TASK_ID, task_id) is None:
            return None
        row = await conn.fetchrow(_LOCK_RUN, run_id)
        return None if row is None else _run(row)

    @tenant_query
    async def check_lease(
        self, ctx: TenantContext, lease: Run, now: datetime, *, work: UnitOfWork
    ) -> bool:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            return owns_run_lease(await self._locked_run(conn, lease.id), lease, now)

    @tenant_query
    async def steer(
        self,
        ctx: TenantContext,
        steering_id: UUID,
        run_id: UUID,
        kind: SteeringKind,
        message_id: UUID | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Steering:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(
                _STEER, steering_id, ctx.user_id, run_id, message_id, kind, now
            )
        if row is None:
            raise RunNotFound
        return _steering(row)

    @tenant_query
    async def take_steering(
        self, ctx: TenantContext, run_id: UUID, now: datetime, *, lease: Run | None = None
    ) -> list[Steering]:
        async with self._database.tenant_transaction(ctx) as conn:
            if lease is not None and not owns_run_lease(
                await self._locked_run(conn, run_id), lease, now
            ):
                raise RunNotFound
            rows = await conn.fetch(_TAKE, run_id, now)
        return sorted((_steering(row) for row in rows), key=lambda s: (s.created_at, s.id))

    @tenant_query
    async def owner_waits(self, ctx: TenantContext, run_id: UUID) -> bool:
        async with self._database.tenant_transaction(ctx) as conn:
            return bool(await conn.fetchval(_OWNER_WAITS, run_id, ctx.user_id))

    @tenant_query
    async def work_in(self, ctx: TenantContext, conversation_id: UUID) -> list[ChatWork]:
        async with self._database.tenant_transaction(ctx) as conn:
            filters = TaskFilter(conversation_id=conversation_id, active_only=True)
            found = await _list_tasks(conn, filters, 50)
            tasks = [task for task in found if task.status != "paused"]
            rows = await conn.fetch(_CHAT_WORK, [task.id for task in tasks])
        runs = {row["task_id"]: row for row in rows}
        return [
            ChatWork(
                task,
                runs[task.id]["id"] if task.id in runs else None,
                tuple(runs[task.id]["unread"]) if task.id in runs else (),
                runs[task.id]["started_at"] if task.id in runs else None,
                runs[task.id]["resumed_at"] if task.id in runs else None,
            )
            for task in sorted(tasks, key=lambda task: (task.created_at, task.id))
        ]
