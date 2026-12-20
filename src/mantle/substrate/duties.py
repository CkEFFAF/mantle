"""Tenant-owned bot assignments and lease-fenced conversation-free tasks (0072)."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .duties_protocol import (
    DUTY_RUN,
    DutyConflict,
    DutyNotFound,
    DutyResult,
    DutyTask,
    check_duty,
    check_new,
    claimed,
    finished,
    reviewed,
    verify_lease,
)
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft
from .protocol import UnitOfWork
from .registry import tenant_query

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
_GET = """
    SELECT id,bot_id,duty,subject,input,created_at,scope_id,status,output,duty_lease_id,
           duty_lease_until,duty_feedback,duty_attempt,description
    FROM public.tasks WHERE owner_id=$1 AND id=$2 AND kind='duty'
"""
_LOCK = _GET + " FOR NO KEY UPDATE"
_SAVE = """
    UPDATE public.tasks SET status=$3,duty_lease_id=$4,duty_lease_until=$5,output=$6,
        duty_attempt=$7,updated_at=$8,version=version+1,transition_version=version+1,
        waiting_on=CASE WHEN $3='waiting' THEN 'device' END,
        waiting_reason=CASE WHEN $3='waiting' THEN 'device_unavailable' END
    WHERE owner_id=$1 AND id=$2 AND kind='duty'
"""


def _json(value: object) -> JsonObject:
    return cast(JsonObject, json.loads(value) if isinstance(value, str) else value)


async def _read(
    conn: Connection, ctx: TenantContext, task_id: UUID, *, lock: bool = False
) -> DutyTask:
    row = await conn.fetchrow(_LOCK if lock else _GET, ctx.user_id, task_id)
    if row is None:
        raise DutyNotFound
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


class PostgresDutyStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def assign(
        self,
        ctx: TenantContext,
        duty: str,
        bot_id: UUID | None,
        now: datetime,
        *,
        only_if_empty: bool = False,
    ) -> None:
        check_duty(duty)
        async with self._db.tenant_transaction(ctx) as conn:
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
    async def create(self, ctx: TenantContext, task: DutyTask) -> DutyTask:
        check_new(task)
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            if await conn.fetchval(_BINDING, ctx.user_id, task.duty) != task.bot_id:
                raise DutyNotFound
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
            await PostgresJobQueue(self._db).enqueue(
                JobDraft(
                    "background",
                    DUTY_RUN,
                    task.created_at,
                    f"duty.run:{task.id}",
                    ctx.user_id,
                    {"task_id": str(task.id)},
                ),
                task.created_at,
                work=unit,
            )
        return task

    @tenant_query
    async def get(self, ctx: TenantContext, task_id: UUID) -> DutyTask:
        async with self._db.tenant_transaction(ctx) as conn:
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
    async def finish(
        self,
        ctx: TenantContext,
        task_id: UUID,
        lease_id: UUID,
        status: DutyResult,
        output: JsonObject | None,
        now: datetime,
    ) -> DutyTask:
        async with self._db.tenant_transaction(ctx) as conn:
            task = await _read(conn, ctx, task_id, lock=True)
            return await _save(conn, ctx, finished(task, lease_id, status, output, now), now)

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
