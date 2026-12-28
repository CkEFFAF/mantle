"""Tenant inbox with atomic delivery, preference versions and cursor pagination."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .channel_queue import notification_scope, queue_channels
from .database import Connection, Database
from .events_protocol import EventLog
from .inbox_protocol import (
    DELIVER,
    NOTICE_TEXT,
    Change,
    Cursor,
    MissingNotice,
    Notice,
    NoticeSource,
    NoticeTask,
    Preferences,
    StaleSettings,
    View,
    WorkspaceNotifications,
    changed,
    merge,
)
from .jobs_protocol import Job
from .protocol import InvalidUnitOfWork, UnitOfWork
from .registry import tenant_query

_PREFERENCES = """
    SELECT quiet_hours,channels,digest,version FROM public.notification_settings
    WHERE owner_id=$1
"""
_COLUMNS = """id,kind,priority,title,body,link,dedupe_key,count,source,read_at,
                snoozed_until,delivered,created_at,updated_at"""
_GET = f"SELECT {_COLUMNS} FROM public.notifications WHERE owner_id=$1 AND id=$2"
_PREVIOUS = f"""
    SELECT {_COLUMNS} FROM public.notifications
    WHERE owner_id=$1 AND dedupe_key=$2 AND read_at IS NULL FOR UPDATE
"""
_INSERT = """
    INSERT INTO public.notifications(owner_kind,owner_id,id,kind,priority,title,body,link,
        dedupe_key,count,source,snoozed_until,delivered,created_at,updated_at)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)
    ON CONFLICT(owner_id,id) DO UPDATE SET priority=EXCLUDED.priority,
        title=EXCLUDED.title,body=EXCLUDED.body,link=EXCLUDED.link,count=EXCLUDED.count,
        source=EXCLUDED.source,snoozed_until=EXCLUDED.snoozed_until,delivered=EXCLUDED.delivered,
        updated_at=EXCLUDED.updated_at
"""
_PAGE = f"""
    SELECT {_COLUMNS} FROM public.notifications
    WHERE owner_id=$1 AND ($4::timestamptz IS NULL OR (updated_at,id)<($4,$5::uuid))
      AND CASE $2::text WHEN 'digest' THEN delivered->>'digest'='true' AND (snoozed_until IS NULL OR snoozed_until<=$3)
                       WHEN 'later' THEN snoozed_until>$3
                       ELSE delivered->>'in_app'='true' AND (snoozed_until IS NULL OR snoozed_until<=$3)
                         AND ($2<>'unread' OR read_at IS NULL) END
    ORDER BY updated_at DESC,id DESC LIMIT $6
"""
_COUNT = """
    SELECT count(*) FROM public.notifications WHERE owner_id=$1 AND read_at IS NULL
      AND delivered->>'in_app'='true' AND (snoozed_until IS NULL OR snoozed_until<=$2)
"""
_TASKS = """
    SELECT n.id AS notice_id,t.title,t.scope_id,t.conversation_id,c.title AS conversation_title,
      t.waiting_reason,m.id AS message_id,COALESCE(left(m.text,$3),'') AS text
    FROM (
      SELECT id,updated_at,(source->>'task_id')::uuid AS task_id FROM public.notifications
      WHERE owner_id=$1 AND read_at IS NULL AND source ? 'task_id'
        AND kind IN ('task.done','task.failed','task.waiting')
        AND delivered->>'in_app'='true' AND (snoozed_until IS NULL OR snoozed_until<=$2)
      ORDER BY updated_at DESC,id DESC LIMIT 100
    ) n
    JOIN public.tasks t ON t.owner_id=$1 AND t.id=n.task_id
    LEFT JOIN public.conversations c ON c.owner_id=$1 AND c.id=t.conversation_id
    LEFT JOIN LATERAL (
      SELECT id,text FROM public.messages
      -- Ids grow with time: nothing older than the task is looked at.
      WHERE owner_id=$1 AND conversation_id=t.conversation_id AND id>t.id AND task_id=t.id
        AND author_kind='bot' AND status='complete' AND text<>''
      ORDER BY id DESC LIMIT 1
    ) m ON true
    ORDER BY n.updated_at DESC,n.id DESC
"""
_CHANGE = """
    UPDATE public.notifications SET
      read_at=CASE WHEN $3='read' THEN COALESCE(read_at,$4) WHEN $3 IN ('unread','snooze') THEN NULL ELSE read_at END,
      updated_at=CASE WHEN $3 IN ('snooze','resume') THEN $4 ELSE updated_at END,
      dedupe_key=CASE WHEN $3='read' THEN NULL ELSE dedupe_key END,
      snoozed_until=CASE WHEN $3='snooze' THEN $5::timestamptz WHEN $3 IN ('resume','read') THEN NULL ELSE snoozed_until END
    WHERE owner_id=$1 AND id=ANY($2::uuid[])
"""
# A job can run after its subject has changed. Check it again inside the
# transaction that holds the per-owner lock and completes the job.
_LIVE = {
    "plan": """
        SELECT 1 FROM public.tasks WHERE owner_id=$1 AND id=$2 AND kind='duty'
          AND duty='learning.plan' AND status IN ('done','failed') AND duty_feedback IS NULL
        FOR SHARE
    """,
    "review": """
        SELECT 1 FROM public.review_councils WHERE owner_id=$1 AND id=$2 AND status='done'
        FOR SHARE
    """,
    "redone": """
        SELECT 1 FROM public.review_councils WHERE owner_id=$1 AND id=$2 AND status='adopted'
          AND (($3::text='failed' AND redo_failed) OR ($3='done' AND redone_id IS NOT NULL))
        FOR SHARE
    """,
    # Not when the user already started it, or turned the plan off.
    "learning": """
        SELECT 1 FROM public.learn_exam_plans
        WHERE owner_id=$1 AND id=$2 AND enabled AND due_at IS NOT NULL
        FOR SHARE
    """,
    "connector": """
        SELECT 1 FROM public.connector_tool_changes
        WHERE owner_id=$1 AND owner_kind='user' AND id=$2 AND NOT acknowledged
        FOR SHARE
    """,
    "research": """
        SELECT 1 FROM public.research_auto_firings
        WHERE owner_id=$1 AND id=$2 AND outcome IN ('done','needs_approval')
          AND EXISTS (
            SELECT 1 FROM jsonb_array_elements(actions) AS effect
            WHERE effect->>'do' IN ('notify','propose_baseline')
              AND effect->'ok'='true'::jsonb AND NOT (effect ? 'skipped')
          )
    """,
    "task": """SELECT 1 FROM public.tasks WHERE owner_id=$1 AND id=$2 AND status=$3
        AND waiting_on IS NOT DISTINCT FROM $4::text AND waiting_on IS DISTINCT FROM 'approval'
        AND transition_version=$5""",
    "workflow": "SELECT 1 FROM public.workflow_steps WHERE owner_id=$1 AND id=$2 AND kind='notify' AND status='done'",
    "trigger": "SELECT 1 FROM public.triggers WHERE owner_id=$1 AND id=$2 AND NOT enabled AND failure_streak>=5 AND deleted_at IS NULL",
    "approval": "SELECT 1 FROM public.approvals WHERE owner_id=$1 AND id=$2 AND status='pending'",
    "message": """
        SELECT 1 FROM public.messages m
        JOIN public.messages original ON original.id=m.reply_to
          AND original.owner_id=m.owner_id AND original.conversation_id=m.conversation_id
        JOIN public.conversations c ON c.id=m.conversation_id AND c.owner_id=m.owner_id
        WHERE m.owner_id=$1 AND m.id=$2 AND m.status='complete'
          AND c.archived_at IS NULL AND m.author_id=ANY(c.bot_ids)
          AND original.author_kind='user' AND original.status='complete'
          AND m.author_kind='bot' AND m.content->0->>'type'='choice'
          AND m.content->0->>'answered' IS NULL AND m.provenance->>'routing'='ask'
    """,
    "memory": """
        SELECT 1 FROM public.memory_questions q JOIN public.memory_items m
          ON m.owner_id=q.owner_id AND m.owner_kind=q.owner_kind AND m.id=q.existing_memory_id
        JOIN public.episodes e ON e.owner_id=q.owner_id AND e.owner_kind=q.owner_kind AND e.id=q.episode_id
        JOIN public.messages msg ON msg.owner_id=q.owner_id AND msg.id=q.message_id
        WHERE q.owner_id=$1 AND q.id=$2 AND q.status='open' AND e.status='active'
          AND msg.status='complete' AND msg.provenance->>'memory_question'=q.id::text
          AND m.status='active' AND m.version::text=q.proposal->>'target_version'
          AND q.created_at>$3::timestamptz-interval '14 days'
    """,
}


async def _lock(conn: Connection, user: UUID) -> None:
    await conn.execute(
        """INSERT INTO public.notification_settings(owner_kind,owner_id)
        VALUES ('user',$1) ON CONFLICT DO NOTHING""",
        user,
    )
    await conn.fetchval(
        "SELECT version FROM public.notification_settings WHERE owner_id=$1 FOR UPDATE", user
    )


async def _settle(conn: Connection, user: UUID, job: Job, now: datetime) -> bool:
    if job.kind != DELIVER or job.owner_id != user:
        raise InvalidUnitOfWork("Inbox delivery must use the job owner")
    return bool(
        await conn.fetchval("SELECT admin.complete_job($1,$2,$3)", job.id, job.attempts, now)
    )


def _notice(row: asyncpg.Record) -> Notice:
    return Notice.model_validate(dict(row))


class PostgresInboxStore:
    def __init__(self, db: Database, events: EventLog):
        self._db = db
        self._events = events

    @tenant_query
    async def workspace_settings(
        self, ctx: TenantContext, source: NoticeSource
    ) -> WorkspaceNotifications:
        async with self._db.unit_of_work(ctx) as unit:
            _, settings = await notification_scope(self._db, unit, source)
            return settings

    @tenant_query
    async def preferences(self, ctx: TenantContext) -> Preferences:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_PREFERENCES, ctx.user_id)
        return Preferences(version=0) if row is None else Preferences.model_validate(dict(row))

    @tenant_query
    async def save(
        self, ctx: TenantContext, data: Preferences, *, work: UnitOfWork | None = None
    ) -> Preferences:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            await _lock(conn, ctx.user_id)
            version = await conn.fetchval(
                """
                UPDATE public.notification_settings SET quiet_hours=$2,channels=$3,digest=$4,version=version+1
                WHERE owner_id=$1 AND version=$5 RETURNING version
            """,
                ctx.user_id,
                data.quiet_hours.model_dump(),
                data.channels.model_dump(),
                data.digest.model_dump(),
                data.version,
            )
            if version is None:
                raise StaleSettings
            await self._events.append(ctx, changed(ctx, "settings"), uow=unit)
            return data.model_copy(update={"version": version})

    @tenant_query
    async def deliver(
        self, ctx: TenantContext, item: Notice, *, job: Job | None = None
    ) -> Notice | None:
        user = ctx.user_id
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            await _lock(conn, user)
            if job is not None:
                if not await _settle(conn, user, job, item.created_at):
                    return None
                source = job.payload["source"]
                target = UUID(job.payload["target"])
                args: list[object] = [user, target]
                if source == "task":
                    args.extend(
                        (
                            job.payload["status"],
                            job.payload.get("waiting_on"),
                            int(job.payload["transition_version"]),
                        )
                    )
                elif source == "memory":
                    args.append(item.created_at)
                elif source == "redone":
                    # The target may be a continuation of the original redo task.
                    args = [user, UUID(job.payload["review"]), job.payload["status"]]
                if not await conn.fetchval(_LIVE[source], *args):
                    return None
            old = await conn.fetchrow(_PREVIOUS, user, item.key)
            previous = _notice(old) if old else None
            result = merge(previous, item)
            if result is previous:
                return result
            promoted = False
            if previous and result.id == previous.id:
                promoted = bool(
                    previous.snoozed_until
                    and not result.snoozed_until
                    and result.priority == "urgent"
                )
                result = result.model_copy(
                    update={
                        "delivered": result.delivered.model_copy(
                            update={"external": previous.delivered.external}
                        )
                    }
                )
            result = await queue_channels(self._db, unit, user, result, promoted=promoted)
            if not (
                result.delivered.external or result.delivered.in_app or result.delivered.digest
            ):
                return None
            if old and old["id"] != result.id:
                # Retain the older unread entry outside the merge window.
                await conn.execute(
                    "UPDATE public.notifications SET dedupe_key=NULL WHERE owner_id=$1 AND id=$2",
                    user,
                    old["id"],
                )
            await conn.execute(
                _INSERT,
                user,
                result.id,
                result.kind,
                result.priority,
                result.title,
                result.body,
                result.link,
                result.dedupe_key,
                result.count,
                result.source.model_dump(mode="json", exclude_none=True),
                result.snoozed_until,
                result.delivered.model_dump(),
                result.created_at,
                result.updated_at,
            )
            await self._events.append(ctx, changed(ctx, "received"), uow=unit)
            return result

    @tenant_query
    async def page(
        self,
        ctx: TenantContext,
        view: View,
        now: datetime,
        *,
        before: Cursor | None = None,
        limit: int = 50,
    ) -> tuple[list[Notice], int]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _PAGE, ctx.user_id, view, now, *(before or (None, None)), max(1, min(limit, 101))
            )
            count = await conn.fetchval(_COUNT, ctx.user_id, now)
        return [_notice(row) for row in rows], int(count)

    @tenant_query
    async def tasks(self, ctx: TenantContext, now: datetime) -> list[NoticeTask]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_TASKS, ctx.user_id, now, NOTICE_TEXT)
        return [NoticeTask.model_validate(dict(row)) for row in rows]

    @tenant_query
    async def get(self, ctx: TenantContext, key: UUID) -> Notice:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, key)
        if row is None:
            raise MissingNotice
        return _notice(row)

    @tenant_query
    async def change(
        self,
        ctx: TenantContext,
        ids: list[UUID],
        action: Change,
        now: datetime,
        until: datetime | None = None,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            await _lock(conn, ctx.user_id)
            visible = await conn.fetch(
                "SELECT id FROM public.notifications WHERE owner_id=$1 AND id=ANY($2::uuid[]) ORDER BY id FOR UPDATE",
                ctx.user_id,
                ids,
            )
            if not ids or len(visible) != len(set(ids)):
                raise MissingNotice
            await conn.execute(_CHANGE, ctx.user_id, ids, action, now, until)
            await self._events.append(ctx, changed(ctx, "updated"), uow=unit)

    @tenant_query
    async def resolve(
        self,
        ctx: TenantContext,
        dedupe_key: str,
        now: datetime,
        *,
        through_event: int | None = None,
        job: Job | None = None,
    ) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            await _lock(conn, ctx.user_id)
            if job and not await _settle(conn, ctx.user_id, job, now):
                return
            key = await conn.fetchval(
                """UPDATE public.notifications
                SET read_at=COALESCE(read_at,$3),resolved_at=$3,snoozed_until=NULL,dedupe_key=NULL
                WHERE owner_id=$1 AND resolved_at IS NULL
                  AND kind=split_part($2,':',1)
                  AND ($4::bigint IS NULL OR (source->>'event_id')::bigint <= $4)
                  AND COALESCE(source->>'approval_id',source->>'question_id',
                               source->>'message_id',source->>'task_id')=split_part($2,':',2)
                RETURNING id""",
                ctx.user_id,
                dedupe_key,
                now,
                through_event,
            )
            if key is not None:
                await self._events.append(ctx, changed(ctx, "updated"), uow=unit)
