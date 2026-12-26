"""Tenant-owned bot assignments and lease-fenced conversation-free tasks (0072)."""

import json
from collections.abc import Collection
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Connection, Database, DatabaseUnitOfWork
from .duties_protocol import (
    DIAGNOSE,
    DIAGNOSIS_COOLDOWN,
    DIAGNOSIS_WINDOW,
    DUTY_RUN,
    PLAN,
    REDOES,
    REMIND,
    REWRITE,
    DutyConflict,
    DutyNotFound,
    DutyResult,
    DutyTask,
    ExecutionMode,
    check_duty,
    check_new,
    check_project,
    check_reservation,
    claimed,
    diagnosis_request,
    finished,
    recorded,
    reviewed,
    verify_lease,
)
from .inbox_delivery import schedule_notice
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft, Lane
from .protocol import UnitOfWork
from .registry import tenant_query
from .research_changes import ResearchChanges
from .review_returns import arrived

_INSERT = """
    INSERT INTO public.bot_duties(owner_kind,owner_id,duty,bot_id,updated_at)
    VALUES ('user',$1,$2,$3,$4) ON CONFLICT (owner_id,duty) DO NOTHING RETURNING bot_id
"""
_BINDING = "SELECT bot_id FROM public.bot_duties WHERE owner_id=$1 AND duty=$2 FOR UPDATE"
_CANCEL = """
    UPDATE public.tasks SET status='cancelled',duty_lease_id=NULL,duty_lease_until=NULL,
        waiting_on=NULL,waiting_reason=NULL,version=version+1,transition_version=version+1,
        updated_at=$4
    WHERE owner_id=$1 AND duty=$2 AND bot_id=$3 AND kind='duty'
      AND status IN ('queued','running','waiting')
"""
_CREATE = """
    INSERT INTO public.tasks(owner_kind, owner_id, id, bot_id, kind, duty, title,
        description, subject, input, scope_id, created_by, created_at, updated_at)
    VALUES ('user',$1,$2,$3,'duty',$4,$4,$5,$6,$7,$8,'{"kind":"system","source":"duty"}',$9,$9)
"""
_ROWS = """
    SELECT id,bot_id,duty,subject,input,created_at,scope_id,status,output,duty_lease_id,
           duty_lease_until,duty_feedback,duty_attempt,description, progress->'duty_executor' AS executor,
           updated_at
    FROM public.tasks WHERE owner_id=$1 AND kind='duty'
"""
_GET = _ROWS + " AND id=$2"
_LOCK = _GET + " FOR NO KEY UPDATE"
_LATEST = _ROWS + " AND duty=$2 AND subject=$3::jsonb ORDER BY created_at DESC, id DESC LIMIT 1"
_RECENT = _ROWS + " AND duty=$2 ORDER BY created_at DESC, id DESC LIMIT $3"
_MADE = _ROWS + " AND duty=$2 AND output->>'draft_id'=$3 ORDER BY created_at DESC, id DESC LIMIT 1"
_ABOUT = (
    _ROWS
    + """
    AND duty LIKE 'learning.%'
    AND (subject->>'section_id'=ANY($2::text[]) OR subject->>'chapter_id'=ANY($2::text[])
        OR subject->>'space_id'=ANY($2::text[]) OR input->'request'->>'chapter_id'=ANY($2::text[]))
    ORDER BY created_at DESC, id DESC LIMIT $3
"""
)
_STOP = """
    UPDATE public.tasks SET status='cancelled',duty_lease_id=NULL,duty_lease_until=NULL,
        waiting_on=NULL,waiting_reason=NULL,version=version+1,transition_version=version+1,
        updated_at=$3
    WHERE owner_id=$1 AND id=ANY($2::uuid[]) AND kind='duty'
      AND status IN ('queued','running','waiting') RETURNING id
"""
_DISMISS = """
    UPDATE public.tasks SET status=CASE WHEN status='done' THEN status ELSE 'cancelled' END,
        duty_lease_id=NULL,duty_lease_until=NULL,waiting_on=NULL,waiting_reason=NULL,
        duty_feedback=CASE WHEN status='done' THEN coalesce(duty_feedback,$3::jsonb) END,
        version=version+1,transition_version=version+1,updated_at=$4
    WHERE owner_id=$1 AND id=$2 AND kind='duty'
      AND (status IN ('queued','running','waiting','failed')
        OR status='done' AND duty_feedback IS NULL)
"""
_DIAGNOSES = (
    _ROWS
    + """
    AND duty='research.diagnose' AND subject->>'project'=$2
    AND ($3::text IS NULL OR subject->>'run_id'=$3)
    ORDER BY created_at DESC, id DESC LIMIT 100
"""
)
_EVENT = """
    SELECT id FROM public.research_events
    WHERE owner_id=$1 AND id=$2 AND scope_id=$3
      AND run_id IS NOT DISTINCT FROM $4::uuid
      AND fingerprint IS NOT DISTINCT FROM $5::text
    FOR KEY SHARE
"""
# Some legacy diagnoses have no scopes row. Serialize on the validated
# canonical project (including its owner), even before a scope is registered.
_PROJECT_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended($1, 8021))"
_RESERVATIONS = """
    SELECT coalesce(bool_or(subject->>'event_id'=$3
            OR (created_at>$4 AND subject->>'fingerprint'=$5)),false) AS duplicate,
        count(*) FILTER (WHERE created_at>$6) AS count,
        coalesce(sum((input->>'reserved_tokens')::integer) FILTER (WHERE created_at>$6),0) AS used
    FROM public.tasks
    WHERE owner_id=$1 AND kind='duty' AND duty IN ('research.diagnose','bot.remind')
      AND subject->>'project'=$2
"""
_SAVE = """
    UPDATE public.tasks SET status=$3,duty_lease_id=$4,duty_lease_until=$5,output=$6,
        duty_attempt=$7,updated_at=$8,version=version+1,transition_version=version+1,
        waiting_on=CASE WHEN $3='waiting' THEN 'device' END,
        waiting_reason=CASE WHEN $3='waiting' THEN 'device_unavailable' END
    WHERE owner_id=$1 AND id=$2 AND kind='duty'
"""


def _json(value: object) -> JsonObject:
    return cast(JsonObject, json.loads(value) if isinstance(value, str) else value)


def made_of(task: DutyTask) -> UUID | None:
    """The content a finished duty changed or made. A rewrite only suggests, for the same section."""
    if task.status != "done" or task.output is None:
        return None
    key = task.subject.get("section_id") if task.duty == REWRITE else task.output.get("draft_id")
    return UUID(str(key)) if key else None


async def _read(
    conn: Connection, ctx: TenantContext, task_id: UUID, *, lock: bool = False
) -> DutyTask:
    row = await conn.fetchrow(_LOCK if lock else _GET, ctx.user_id, task_id)
    if row is None:
        raise DutyNotFound
    return _task(row)


def _task(row: asyncpg.Record) -> DutyTask:
    return DutyTask(
        id=row["id"],
        bot_id=row["bot_id"],
        duty=row["duty"],
        subject=_json(row["subject"]),
        input=_json(row["input"]),
        created_at=row["created_at"],
        scope_id=row["scope_id"],
        status=row["status"],
        output=_json(row["output"]) if row["output"] is not None else None,
        lease_id=row["duty_lease_id"],
        lease_until=row["duty_lease_until"],
        feedback=_json(row["duty_feedback"]) if row["duty_feedback"] is not None else None,
        attempt=row["duty_attempt"],
        description=row["description"],
        executor=_json(row["executor"]) if row["executor"] is not None else None,
        changed_at=row["updated_at"],
    )


async def _save(conn: Connection, ctx: TenantContext, task: DutyTask, now: datetime) -> DutyTask:
    await conn.execute(
        _SAVE,
        ctx.user_id,
        task.id,
        task.status,
        task.lease_id,
        task.lease_until,
        task.output,
        task.attempt,
        now,
    )
    return task


async def _reserve(
    conn: Connection,
    ctx: TenantContext,
    project: str,
    now: datetime,
    tokens: int,
    *,
    event_id: UUID | None = None,
    fingerprint: str | None = None,
) -> None:
    await conn.execute(_PROJECT_LOCK, project)
    prior = await conn.fetchrow(
        _RESERVATIONS,
        ctx.user_id,
        project,
        str(event_id) if event_id else None,
        now - DIAGNOSIS_COOLDOWN,
        fingerprint,
        now - DIAGNOSIS_WINDOW,
    )
    assert prior is not None
    check_reservation(
        tokens, duplicate=prior["duplicate"], count=prior["count"], used=prior["used"]
    )


async def _enqueue_task(
    database: Database,
    ctx: TenantContext,
    unit: DatabaseUnitOfWork,
    task: DutyTask,
    *,
    kind: str = DUTY_RUN,
    lane: Lane = "background",
) -> None:
    conn = unit.connection_for(database, ctx)
    try:
        await conn.execute(
            _CREATE,
            ctx.user_id,
            task.id,
            task.bot_id,
            task.duty,
            task.description,
            task.subject,
            task.input,
            task.scope_id,
            task.created_at,
        )
    except asyncpg.ForeignKeyViolationError:
        raise DutyNotFound from None
    except asyncpg.UniqueViolationError:
        raise DutyConflict from None
    await PostgresJobQueue(database).enqueue(
        JobDraft(
            lane,
            kind,
            task.created_at,
            f"{kind}:{task.id}",
            ctx.user_id,
            {"task_id": str(task.id)},
        ),
        task.created_at,
        work=unit,
    )


class PostgresDutyStore(ResearchChanges):
    @tenant_query
    async def assign(
        self,
        ctx: TenantContext,
        duty: str,
        bot_id: UUID | None,
        now: datetime,
        *,
        only_if_empty: bool = False,
        only_if_idle: bool = False,
        work: UnitOfWork | None = None,
    ) -> None:
        check_duty(duty)
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            if bot_id is not None:
                found = await conn.fetchval(
                    "SELECT id FROM public.bots WHERE owner_id=$1 AND id=$2 FOR KEY SHARE",
                    ctx.user_id,
                    bot_id,
                )
                if found is None:
                    raise DutyNotFound
                if await conn.fetchval(_INSERT, ctx.user_id, duty, bot_id, now) is not None:
                    return
            old = await conn.fetchval(_BINDING, ctx.user_id, duty)
            if old == bot_id:
                return
            if old is None or only_if_empty:
                raise DutyConflict
            # The binding lock also fences create. Cancellation revokes any live lease.
            if only_if_idle:
                if await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM public.tasks WHERE owner_id=$1 AND duty=$2"
                    " AND bot_id=$3 AND kind='duty' AND status IN ('queued','running','waiting'))",
                    ctx.user_id,
                    duty,
                    old,
                ):
                    raise DutyConflict
            else:
                await conn.execute(_CANCEL, ctx.user_id, duty, old, now)
            if bot_id is None:
                await conn.execute(
                    "DELETE FROM public.bot_duties WHERE owner_id=$1 AND duty=$2", ctx.user_id, duty
                )
            else:
                await conn.execute(
                    "UPDATE public.bot_duties SET bot_id=$3,updated_at=$4 WHERE owner_id=$1 AND duty=$2",
                    ctx.user_id,
                    duty,
                    bot_id,
                    now,
                )

    @tenant_query
    async def assignments(self, ctx: TenantContext) -> dict[str, UUID]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                "SELECT duty,bot_id FROM public.bot_duties WHERE owner_id=$1", ctx.user_id
            )
        return {r["duty"]: r["bot_id"] for r in rows}

    @tenant_query
    async def create(
        self, ctx: TenantContext, task: DutyTask, *, work: UnitOfWork | None = None
    ) -> DutyTask:
        check_new(task)
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            if await conn.fetchval(_BINDING, ctx.user_id, task.duty) != task.bot_id:
                raise DutyNotFound
            if task.duty == DIAGNOSE:
                request = diagnosis_request(ctx, task)
                if (
                    await conn.fetchval(
                        _EVENT,
                        ctx.user_id,
                        request.event_id,
                        request.project,
                        request.run_id,
                        request.fingerprint,
                    )
                    is None
                ):
                    raise DutyNotFound
                await _reserve(
                    conn,
                    ctx,
                    request.project,
                    task.created_at,
                    request.tokens,
                    event_id=request.event_id,
                    fingerprint=request.fingerprint,
                )
            await _enqueue_task(self._db, ctx, unit, task)
        return task

    @tenant_query
    async def diagnoses(
        self, ctx: TenantContext, scope: str, run_id: UUID | None = None
    ) -> list[DutyTask]:
        check_project(ctx, scope)
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_DIAGNOSES, ctx.user_id, scope, str(run_id) if run_id else None)
        return [_task(row) for row in rows]

    @tenant_query
    async def get(self, ctx: TenantContext, task_id: UUID) -> DutyTask:
        async with self._db.tenant_transaction(ctx) as conn:
            return await _read(conn, ctx, task_id)

    @tenant_query
    async def recent(self, ctx: TenantContext, duty: str, *, limit: int = 50) -> list[DutyTask]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_RECENT, ctx.user_id, duty, max(1, min(limit, 200)))
        return [_task(row) for row in rows]

    @tenant_query
    async def made(self, ctx: TenantContext, duty: str, draft_id: UUID) -> DutyTask | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_MADE, ctx.user_id, duty, str(draft_id))
        return None if row is None else _task(row)

    @tenant_query
    async def latest(self, ctx: TenantContext, duty: str, subject: JsonObject) -> DutyTask | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_LATEST, ctx.user_id, duty, subject)
        return None if row is None else _task(row)

    @tenant_query
    async def about(
        self, ctx: TenantContext, targets: Collection[UUID], *, limit: int = 200
    ) -> list[DutyTask]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _ABOUT, ctx.user_id, [str(t) for t in targets], max(1, min(limit, 500))
            )
        return [_task(row) for row in rows]

    @tenant_query
    async def cancel(self, ctx: TenantContext, task_ids: Collection[UUID], now: datetime) -> int:
        async with self._db.tenant_transaction(ctx) as conn:
            return len(await conn.fetch(_STOP, ctx.user_id, [*task_ids], now))

    @tenant_query
    async def dismiss(self, ctx: TenantContext, task_id: UUID, now: datetime) -> DutyTask:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(_DISMISS, ctx.user_id, task_id, {"decision": "reject"}, now)
            return await _read(conn, ctx, task_id)

    @tenant_query
    async def claim(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask:
        async with self._db.tenant_transaction(ctx) as conn:
            task = await _read(conn, ctx, task_id, lock=True)
            return await _save(conn, ctx, claimed(task, lease_id, now), now)

    @tenant_query
    async def check_lease(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, now: datetime
    ) -> DutyTask:
        return verify_lease(await self.get(ctx, task_id), lease_id, now)

    @tenant_query
    async def record_execution(
        self, ctx: TenantContext, task_id: UUID, lease_id: UUID, mode: ExecutionMode, now: datetime
    ) -> DutyTask:
        async with self._db.tenant_transaction(ctx) as conn:
            previous = await _read(conn, ctx, task_id, lock=True)
            task = recorded(previous, lease_id, mode, now)
            if previous.executor is None:
                await conn.execute(
                    """
                    UPDATE public.tasks SET progress=jsonb_set(progress,'{duty_executor}',$3::jsonb),
                        updated_at=$4,version=version+1
                    WHERE owner_id=$1 AND id=$2 AND kind='duty'
                    """,
                    ctx.user_id,
                    task_id,
                    task.executor,
                    now,
                )
            return task

    @tenant_query
    async def finish(
        self,
        ctx: TenantContext,
        task_id: UUID,
        lease_id: UUID,
        status: DutyResult,
        output: JsonObject | None,
        now: datetime,
    ) -> DutyTask:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            task = await _read(conn, ctx, task_id, lock=True)
            saved = await _save(conn, ctx, finished(task, lease_id, status, output, now), now)
            if task.duty == REMIND and status in ("done", "failed"):
                scope = str(task.subject["project"])
                check_project(ctx, scope)
                await self._changed(
                    ctx,
                    unit,
                    scope,
                    "research.reminder.changed",
                    UUID(str(task.subject["reminder_id"])),
                )
            if task.duty in REDOES and status in ("done", "failed"):
                await arrived(self._db, unit, task_id, made_of(saved), now)
            if task.duty == PLAN and status in ("done", "failed"):
                await schedule_notice(self._db, unit, now, "plan", task_id)
            return saved

    @tenant_query
    async def feedback(
        self,
        ctx: TenantContext,
        task_id: UUID,
        feedback: JsonObject,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> DutyTask:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            task = reviewed(await _read(conn, ctx, task_id, lock=True), feedback)
            await conn.execute(
                "UPDATE public.tasks SET duty_feedback=$3,updated_at=$4,version=version+1 WHERE owner_id=$1 AND id=$2 AND kind='duty'",
                ctx.user_id,
                task_id,
                feedback,
                now,
            )
            return task
