"""Bot-set project reminders and their one-shot wake-up in the bot's chat (0080, 0091)."""

from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, DatabaseUnitOfWork
from .duties import _PROJECT_LOCK, _enqueue_task, _reserve
from .duties_protocol import DutyBudgetExceeded, DutyConflict, DutyNotFound, check_project
from .jobs import PostgresJobQueue
from .protocol import UnitOfWork
from .registry import tenant_query
from .reminders_protocol import (
    REMINDER_TOKENS,
    Deliver,
    Reminder,
    ReminderDecision,
    decide_reminder,
    fingerprint,
    legacy_reminder_task,
    reminder_job,
)
from .research_audit import audit_change
from .research_candidates import require_research_run
from .research_candidates_protocol import CandidateNotFound
from .research_changes import ResearchChanges
from .run_limits import PostgresRunLimitStore
from .workspaces import PostgresWorkspaceStore

_BOT = """
    SELECT b.scope_id FROM public.bots b JOIN public.scopes s
      ON s.owner_id=b.owner_id AND s.owner_kind=b.owner_kind AND s.id=$3
    WHERE b.owner_id=$1 AND b.id=$2 AND s.id=ANY(b.projects) AND s.kind='project'
"""
_ACTIVE = (
    _BOT
    + """
    AND b.status='active' AND s.status='active'
    AND ($4::bool OR 'bot.remind'=ANY(b.tools) OR strpos(s.id,'/domain:research/project:')>0)
    FOR SHARE OF b,s
"""
)
_ACTIVE_LEGACY = (
    _BOT
    + """
    AND b.status='active' AND s.status='active'
    AND b.executor->>'kind'='native' AND 'bot.remind'=ANY(b.tools)
    FOR SHARE OF b,s
"""
)
_REFS = """
    SELECT r.experiment_id FROM public.research_runs r
    JOIN public.research_variants v ON v.owner_id=r.owner_id AND v.owner_kind=r.owner_kind
        AND v.id=r.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.owner_kind=v.owner_kind
        AND i.id=v.idea_id
    WHERE r.owner_id=$1 AND i.scope_id=$2 AND r.experiment_id=ANY($3::uuid[])
    ORDER BY r.experiment_id FOR SHARE OF r,v,i
"""
# The wake-up goes to a live project chat the bot is a member of.
_CHAT = """
    SELECT 1 FROM public.conversations WHERE owner_id=$1 AND id=$2 AND scope_id=$3
    AND kind='project' AND archived_at IS NULL AND $4=ANY(bot_ids)
"""
_CHAT_SCHEDULE = _CHAT + " FOR SHARE"
# Delivery writes a message and updates the conversation, so lock it for the
# stronger mode upfront. Removing a Bot and archiving a chat serialize with delivery.
_CHAT_WAKE = _CHAT + " FOR NO KEY UPDATE"
_INSERT = """
    INSERT INTO public.bot_reminders
        (owner_kind,owner_id,id,scope_id,bot_id,run_id,due_at,note,ref_count,created_at,fingerprint,
         status,conversation_id,origin)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,'scheduled',$11,$12)
    ON CONFLICT DO NOTHING RETURNING id
"""
_ATTACH = """
    INSERT INTO public.bot_reminder_refs(owner_kind,owner_id,reminder_id,position,experiment_id)
    SELECT 'user',$1,$2,ordinal-1,ref
    FROM unnest($3::uuid[]) WITH ORDINALITY AS refs(ref,ordinal)
"""
_ROWS = """
    SELECT r.id,r.scope_id,r.bot_id,r.run_id,r.due_at,r.note,r.created_at,r.status,r.version,
        r.task_id,r.ref_count,r.conversation_id,r.origin,r.dispatched_at,
        ARRAY(SELECT experiment_id FROM public.bot_reminder_refs x
              WHERE x.owner_id=r.owner_id AND x.reminder_id=r.id ORDER BY x.position) AS context_refs,
        t.status AS task_status,
        CASE WHEN t.status='done' AND t.kind='duty' AND t.duty='bot.remind'
             THEN t.output->>'advice' END AS advice
    FROM public.bot_reminders r
    LEFT JOIN public.tasks t ON t.owner_id=r.owner_id AND t.owner_kind=r.owner_kind AND t.id=r.task_id
        AND t.bot_id=r.bot_id
    WHERE r.owner_id=$1
"""
_REPEAT = _ROWS + " AND r.run_id=$2 AND r.fingerprint=$3 AND r.scope_id=$4 AND r.bot_id=$5"
_REPEAT_SDK = _ROWS + " AND r.run_id IS NULL AND r.fingerprint=$2 AND r.scope_id=$3 AND r.bot_id=$4"
_LOCK = _ROWS + " AND r.id=$2 AND ($3::text IS NULL OR r.scope_id=$3) FOR NO KEY UPDATE OF r"
# Confirmed reminders remain cancellable until dispatch. Pending ones are
# ordered by deadline descending so that expired proposals cannot crowd out
# any still-actionable ones. The same cap is checked under the project lock.
_LIST = (
    _ROWS
    + """
    AND r.scope_id=$2 AND r.bot_id=$3
    ORDER BY (r.status='scheduled') DESC,(r.status='pending') DESC,
        CASE WHEN r.status='pending' THEN r.due_at END DESC,r.created_at DESC,r.id DESC
    LIMIT 100
"""
)
_ACTIVE_COUNT = """
    SELECT count(*) FROM public.bot_reminders WHERE owner_id=$1 AND scope_id=$2 AND bot_id=$3
    AND (status='scheduled' OR (status='pending' AND due_at>$4))
"""
_UPDATE = """
    UPDATE public.bot_reminders SET status=$3,version=$4,task_id=$5,dispatched_at=$6
    WHERE owner_id=$1 AND id=$2
"""
_WAKES = """
    SELECT count(*) FROM public.bot_reminders WHERE owner_id=$1 AND scope_id=$2
    AND status='dispatched' AND dispatched_at>$3
"""


def _row(record: asyncpg.Record) -> Reminder:
    data = dict(record)
    del data["ref_count"]
    data["context_refs"] = tuple(data["context_refs"])
    return Reminder(**data)


async def _authorized(
    conn: Connection, ctx: TenantContext, row: Reminder, count: int
) -> str | None:
    # Deleted runs cascade to the reference table. Re-check the complete set as
    # well as current membership, including when a run has changed its variant.
    if row.conversation_id is None:
        scope = await conn.fetchval(_ACTIVE_LEGACY, ctx.user_id, row.bot_id, row.scope_id)
    else:
        scope = await conn.fetchval(
            _ACTIVE, ctx.user_id, row.bot_id, row.scope_id, row.origin == "sdk"
        )
    if not isinstance(scope, str) or len(row.context_refs) != count:
        return None
    if count and len(await conn.fetch(_REFS, ctx.user_id, row.scope_id, row.context_refs)) != count:
        return None
    return scope


class PostgresReminderStore(ResearchChanges):
    async def _changed_reminder(
        self, ctx: TenantContext, unit: DatabaseUnitOfWork, row: Reminder, action: str
    ) -> None:
        conn = unit.connection_for(self._db, ctx)
        if row.version > 1:
            await conn.execute(
                _UPDATE,
                ctx.user_id,
                row.id,
                row.status,
                row.version,
                row.task_id,
                row.dispatched_at,
            )
        await audit_change(
            self._db,
            conn,
            ctx,
            action,
            row.id,
            row.scope_id,
            before=row.version - 1,
            after=row.version,
        )
        await self._changed(ctx, unit, row.scope_id, "research.reminder.changed", row.id)

    @tenant_query
    async def propose(
        self,
        ctx: TenantContext,
        draft: Reminder,
        *,
        lease_epoch: int,
        bot_version: int,
        work: UnitOfWork | None = None,
    ) -> Reminder:
        """A native bot's tool call, fenced by its live run lease."""
        if draft.origin != "tool" or draft.run_id is None:
            raise DutyConflict
        key = fingerprint(ctx, draft)
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            try:
                await require_research_run(
                    conn,
                    ctx,
                    draft.bot_id,
                    bot_version,
                    draft.scope_id,
                    draft.run_id,
                    lease_epoch,
                    draft.created_at,
                    conversation_id=draft.conversation_id,
                )
            except CandidateNotFound:
                raise DutyNotFound from None
            return await self._insert(ctx, unit, draft, key)

    @tenant_query
    async def schedule(
        self, ctx: TenantContext, draft: Reminder, *, work: UnitOfWork | None = None
    ) -> Reminder:
        """A local agent's reminder through the SDK: no native run, the chat comes from its env."""
        if draft.origin != "sdk":
            raise DutyConflict
        key = fingerprint(ctx, draft)
        async with self._db.unit_of_work(ctx, work) as unit:
            return await self._insert(ctx, unit, draft, key)

    async def _insert(
        self, ctx: TenantContext, unit: DatabaseUnitOfWork, draft: Reminder, key: str
    ) -> Reminder:
        conn = unit.connection_for(self._db, ctx)
        if not await _authorized(conn, ctx, draft, len(draft.context_refs)) or not (
            await conn.fetchval(
                _CHAT_SCHEDULE, ctx.user_id, draft.conversation_id, draft.scope_id, draft.bot_id
            )
        ):
            raise DutyNotFound
        await conn.execute(_PROJECT_LOCK, draft.scope_id)
        prior = (
            await conn.fetchrow(
                _REPEAT, ctx.user_id, draft.run_id, key, draft.scope_id, draft.bot_id
            )
            if draft.run_id is not None
            else await conn.fetchrow(_REPEAT_SDK, ctx.user_id, key, draft.scope_id, draft.bot_id)
        )
        if prior is not None:
            return _row(prior)
        if (
            await conn.fetchval(
                _ACTIVE_COUNT, ctx.user_id, draft.scope_id, draft.bot_id, draft.created_at
            )
            >= 100
        ):
            raise DutyConflict
        inserted = await conn.fetchval(
            _INSERT,
            ctx.user_id,
            draft.id,
            draft.scope_id,
            draft.bot_id,
            draft.run_id,
            draft.due_at,
            draft.note,
            len(draft.context_refs),
            draft.created_at,
            key,
            draft.conversation_id,
            draft.origin,
        )
        if inserted is None:
            raise DutyConflict
        if draft.context_refs:
            await conn.execute(_ATTACH, ctx.user_id, draft.id, draft.context_refs)
        row = replace(draft, after=None)
        await PostgresJobQueue(self._db).enqueue(
            reminder_job(ctx, row), draft.created_at, work=unit
        )
        await self._changed_reminder(ctx, unit, row, "research.reminder.schedule")
        return row

    @tenant_query
    async def reminders(self, ctx: TenantContext, scope: str, bot_id: UUID) -> list[Reminder]:
        check_project(ctx, scope)
        async with self._db.tenant_transaction(ctx) as conn:
            if not await conn.fetchval(_BOT, ctx.user_id, bot_id, scope):
                raise DutyNotFound
            return [_row(r) for r in await conn.fetch(_LIST, ctx.user_id, scope, bot_id)]

    @tenant_query
    async def decide(
        self,
        ctx: TenantContext,
        scope: str,
        reminder_id: UUID,
        decision: ReminderDecision,
        expected: int,
        now: datetime,
    ) -> Reminder:
        check_project(ctx, scope)
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            record = await conn.fetchrow(_LOCK, ctx.user_id, reminder_id, scope)
            if record is None:
                raise DutyNotFound
            row = decide_reminder(_row(record), decision, expected, now)
            await self._changed_reminder(ctx, unit, row, "research.reminder." + decision)
            return row

    @tenant_query
    async def wake(
        self,
        ctx: TenantContext,
        reminder_id: UUID,
        task_id: UUID,
        now: datetime,
        deliver: Deliver | None = None,
    ) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            record = await conn.fetchrow(_LOCK, ctx.user_id, reminder_id, None)
            if record is None:
                raise DutyNotFound
            row = _row(record)
            if row.status != "scheduled" or now < row.due_at:
                return
            result = replace(row, version=row.version + 1, status="failed")
            scope = await _authorized(conn, ctx, row, record["ref_count"])
            if scope is not None and row.conversation_id is None:
                try:
                    await _reserve(conn, ctx, row.scope_id, now, REMINDER_TOKENS)
                except DutyBudgetExceeded:
                    result = replace(result, status="budget_exceeded")
                else:
                    await _enqueue_task(
                        self._db, ctx, unit, legacy_reminder_task(row, task_id, scope, now)
                    )
                    result = replace(result, status="dispatched", task_id=task_id)
            elif (
                scope is not None
                and deliver is not None
                and await conn.fetchval(
                    _CHAT_WAKE, ctx.user_id, row.conversation_id, row.scope_id, row.bot_id
                )
            ):
                await conn.execute(_PROJECT_LOCK, row.scope_id)
                recent = await conn.fetchval(
                    _WAKES, ctx.user_id, row.scope_id, now - timedelta(hours=24)
                )
                limits = await PostgresRunLimitStore(self._db).get(ctx, work=unit)
                if recent >= limits.wakes or not await PostgresWorkspaceStore(
                    self._db
                ).automation_allowed(ctx, row.bot_id, now, work=unit):
                    result = replace(result, status="budget_exceeded")
                elif await deliver(replace(row, task_id=task_id), unit):
                    result = replace(
                        result, status="dispatched", task_id=task_id, dispatched_at=now
                    )
            await self._changed_reminder(ctx, unit, result, "research.reminder.wake")
