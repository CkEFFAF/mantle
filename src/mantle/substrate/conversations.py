"""PostgreSQL conversations and messages."""

import json
from dataclasses import replace
from datetime import datetime
from typing import Literal, cast
from uuid import UUID

import asyncpg
from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .conversations_protocol import (
    QUICK_IDLE,
    SUMMARY_BATCH_SIZE,
    Conversation,
    ConversationArchived,
    ConversationChanges,
    ConversationConflict,
    ConversationDraft,
    ConversationNotFound,
    Message,
    MessageDraft,
    MessageNotFound,
    SentMessage,
    Summary,
    SummaryBatch,
    SummaryTarget,
    conversation_event,
    message_event,
    quick_job,
    quick_step,
    relay_job,
    summary_event,
)
from .database import Connection, Database, DatabaseUnitOfWork
from .events import PostgresEventLog
from .inbox_delivery import schedule_notice
from .jobs import PostgresJobQueue
from .protocol import UnitOfWork
from .registry import tenant_query

_CONVERSATION = """id, kind, scope_id, title, bot_ids, pinned, archived_at, last_message_at,
      version, created_at, updated_at, members"""
_MESSAGE = """id, conversation_id, thread_id, author_kind, author_id, role, content, text,
      task_id, run_id, reply_to, status, trust, edited_at, created_at, provenance"""
_SUMMARY = """id, conversation_id, upto_message_id, content, model, kind, created_at,
      trust, provenance"""
_SUMMARIES = f"""
    SELECT {_SUMMARY} FROM public.summaries AS s
    WHERE s.conversation_id = $1 AND s.thread_id IS NULL
      AND ($3::uuid IS NULL OR NOT EXISTS (
          SELECT 1 FROM public.messages AS m
          WHERE m.owner_id = s.owner_id AND m.conversation_id = s.conversation_id
            AND m.id <= s.upto_message_id AND m.status = 'complete' AND m.text <> ''
            AND m.task_id IS DISTINCT FROM $3
      ))
    ORDER BY s.upto_message_id DESC, s.created_at DESC, s.id DESC LIMIT $2
"""
_SUMMARY_SOURCE = """
    SELECT scope_id, archived_at, last_message_at, summary_revision
    FROM public.conversations WHERE id = $1
"""
_LOCK_SUMMARY_SOURCE = _SUMMARY_SOURCE + " FOR NO KEY UPDATE"
_SUMMARY_BOUNDARY = """
    SELECT m.id FROM public.messages AS m
    WHERE m.conversation_id = $1 AND m.status = 'complete' AND m.text <> ''
      AND NOT EXISTS (
          SELECT 1 FROM public.messages AS pending
          WHERE pending.owner_id = m.owner_id AND pending.conversation_id = m.conversation_id
            AND pending.status = 'streaming' AND pending.id <= m.id
      )
    ORDER BY m.id DESC LIMIT 1
"""
_SUMMARY_BATCH = f"""
    SELECT {_MESSAGE} FROM public.messages
    WHERE conversation_id = $1 AND ($2::uuid IS NULL OR id > $2) AND id <= $3
      AND status = 'complete' AND text <> ''
    ORDER BY id LIMIT $4
"""
_SAVE_SUMMARY = """
    INSERT INTO public.summaries
      (id, owner_kind, owner_id, conversation_id, upto_message_id, content, model, kind,
       created_at, trust, provenance)
    SELECT $1::uuid, 'user'::public.owner_kind, $2::uuid, $3::uuid, $4::uuid,
           $5::text, $6::text, $7::text, $8::timestamptz, $9::public.trust_level, $10::jsonb
    FROM public.messages
    WHERE id = $4 AND conversation_id = $3 AND owner_id = $2 AND status = 'complete' AND text <> ''
    RETURNING id
"""
_ROOT = """
    INSERT INTO public.scopes (id, owner_kind, owner_id, kind, created_at, updated_at)
    VALUES ($1, 'user', $2, 'user', $3, $3)
    ON CONFLICT (id) DO NOTHING
"""
_OWN_BOTS = "SELECT pg_catalog.count(*) FROM public.bots WHERE id = ANY($1::uuid[])"
_CREATE = f"""
    INSERT INTO public.conversations (
      id, owner_kind, owner_id, kind, scope_id, title, bot_ids, created_at, updated_at
    ) SELECT $1, 'user'::public.owner_kind, $2, $3, id, $5, $6, $7, $7 FROM public.scopes
      WHERE id = $4 AND owner_kind = 'user' AND owner_id = $2 AND status = 'active'
        AND (($3 = 'direct' AND kind = 'user') OR ($3 = 'project' AND kind = 'project')
             OR ($3 IN ('quick', 'group') AND kind IN ('user', 'project')))
    RETURNING {_CONVERSATION}
"""
_LIST = f"""
    WITH grants(pattern, allowed) AS (
      SELECT pg_catalog.unnest($3::text[]), true
      UNION ALL
      SELECT pg_catalog.unnest($4::text[]), false
    )
    SELECT {_CONVERSATION}, (
      SELECT pg_catalog.left(m.text, 120) FROM public.messages m
      WHERE m.owner_id = conversations.owner_id AND m.conversation_id = conversations.id
        AND m.status = 'complete' AND m.role IN ('user', 'assistant')
      ORDER BY m.id DESC LIMIT 1) AS latest
    FROM public.conversations
    WHERE (archived_at IS NOT NULL) = $1 AND kind <> 'quick'
      AND ($3::text[] IS NULL OR (
        SELECT COALESCE(pg_catalog.bool_and(allowed), false) FROM grants
        WHERE (pg_catalog.right(pattern, 3) = '/**' AND (
            scope_id = pg_catalog.left(pattern, -3)
            OR pg_catalog.starts_with(scope_id, pg_catalog.left(pattern, -2))
        )) OR scope_id = pattern
      ))
    ORDER BY last_message_at DESC NULLS LAST, created_at DESC, id LIMIT $2
"""
_GET = f"SELECT {_CONVERSATION} FROM public.conversations WHERE id = $1"
_UPDATE = f"""
    UPDATE public.conversations SET title = $3, bot_ids = $4,
      archived_at = CASE WHEN $5::boolean IS NULL THEN archived_at
                         WHEN $5 THEN COALESCE(archived_at, $6) ELSE NULL END,
      summary_revision = summary_revision + CASE
          WHEN $5::boolean IS NOT NULL AND $5 <> (archived_at IS NOT NULL) THEN 1 ELSE 0 END,
      version = version + 1, updated_at = $6
    WHERE id = $1 AND version = $2 AND NOT (provenance ? 'import_job_id')
    RETURNING {_CONVERSATION}
"""
_KEEP = f"""
    UPDATE public.conversations SET
      kind = CASE WHEN pg_catalog.strpos(scope_id, '/project:') > 0 THEN 'project' ELSE 'direct' END,
      version = version + 1, updated_at = $2
    WHERE id = $1 AND kind = 'quick' AND archived_at IS NULL
    RETURNING {_CONVERSATION}
"""
_QUICK_STATE = """
    SELECT archived_at, last_message_at, created_at FROM public.conversations
    WHERE id = $1 AND kind = 'quick' FOR NO KEY UPDATE
"""
_QUICK_ARCHIVE = f"""
    UPDATE public.conversations SET archived_at = $2, summary_revision = summary_revision + 1,
      version = version + 1, updated_at = $2
    WHERE id = $1 AND kind = 'quick' AND archived_at IS NULL
    RETURNING {_CONVERSATION}
"""
_QUICK_PURGE = """
    UPDATE public.messages SET content = '[]', text = '', status = 'redacted', edited_at = $2
    WHERE conversation_id = $1 AND status <> 'redacted'
"""
_ACTIVE = """
    SELECT scope_id, archived_at, members FROM public.conversations WHERE id = $1 FOR UPDATE
"""
_POST = f"""
    INSERT INTO public.messages (
      id, owner_kind, owner_id, conversation_id, thread_id, author_kind, author_id, role,
      content, text, task_id, run_id, reply_to, status, trust, provenance, created_at
    ) VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16)
    RETURNING {_MESSAGE}
"""
_TOUCH = """
    UPDATE public.conversations SET last_message_at = GREATEST(last_message_at, $2)
    WHERE id = $1
"""
_PAGE = f"""
    SELECT {_MESSAGE} FROM public.messages
    WHERE conversation_id = $1 AND ($2::uuid IS NULL OR id < $2) AND ($4::uuid IS NULL OR task_id = $4 OR task_id = ANY($6::uuid[]))
      AND ($5::uuid IS NULL OR id > $5)
      AND ($4::uuid IS NULL OR NOT EXISTS (
          SELECT FROM public.steering_messages AS s JOIN public.runs AS r ON r.id = s.run_id
          WHERE s.message_id = public.messages.id AND s.delivered_at IS NULL AND r.status = 'running'
      ))
    ORDER BY id DESC LIMIT $3
"""
_SENT = """
    SELECT id, pg_catalog.left(text, 160) AS text, created_at FROM public.messages
    WHERE conversation_id = $1 AND ($2::uuid IS NULL OR id < $2)
      AND author_kind = 'user' AND author_id = $4 AND status = 'complete'
    ORDER BY id DESC LIMIT $3
"""
_GET_MESSAGE = f"SELECT {_MESSAGE} FROM public.messages WHERE id = $1"
_LOCK_MESSAGE_CONVERSATION = """
    SELECT id FROM public.conversations WHERE id = (
        SELECT conversation_id FROM public.messages WHERE id = $1
    ) FOR NO KEY UPDATE
"""
_CLAIM_ROUTE = """
    UPDATE public.messages SET routed_at = $2 WHERE id = $1
    AND routed_at IS NULL AND status = 'complete'
    RETURNING id
"""
_ASSIGN_TASK = f"""
    UPDATE public.messages SET task_id = $2
    WHERE id = $1 AND status = 'complete' AND author_kind = 'user' AND task_id IS DISTINCT FROM $2 AND NOT (provenance ? 'import_job_id')
    RETURNING {_MESSAGE}
"""
_SCOPE = "SELECT scope_id FROM public.conversations WHERE id = $1"
_IS_SHARED = "SELECT members <> '[]'::jsonb FROM public.conversations WHERE id = $1"
_EDIT = f"""
    UPDATE public.messages SET content = $2, text = $3, edited_at = $4
    WHERE id = $1 AND author_kind = 'user' AND author_id = $5 AND status = 'complete'
      AND NOT (provenance ? 'import_job_id')
    RETURNING {_MESSAGE}
"""
_FINISH = f"""
    UPDATE public.messages SET content = $2, text = $3, status = $4
    WHERE id = $1 AND status = 'streaming'
    RETURNING {_MESSAGE}
"""
_APPEND_STREAM = f"""
    UPDATE public.messages SET text = text || $2,
      content = pg_catalog.jsonb_build_array(pg_catalog.jsonb_build_object('type', 'text', 'text', text || $2))
    WHERE id = $1 AND status = 'streaming' AND author_kind = 'bot'
    RETURNING {_MESSAGE}
"""
_FAIL_STREAMS = f"""
    UPDATE public.messages SET status = 'failed'
    WHERE run_id = $1 AND status = 'streaming'
    RETURNING {_MESSAGE}
"""
_REDACT = f"""
    UPDATE public.messages SET content = '[]', text = '', status = 'redacted', edited_at = $2
    WHERE id = $1 AND status <> 'redacted' AND NOT (provenance ? 'import_job_id')
    RETURNING {_MESSAGE}
"""
_COPY = """
    SELECT id FROM public.messages
    WHERE conversation_id = $1 AND (provenance ->> 'room_message' = $2::uuid::text
      OR (id = $2 AND NOT provenance ? 'room_message'))
"""
_REFRESH_COPY = f"""
    UPDATE public.messages SET content = $2, text = $3, status = $4, edited_at = $5
    WHERE id = $1 AND provenance ? 'room_message' AND status <> 'redacted'
      AND (text, status) IS DISTINCT FROM ($3, $4)
    RETURNING {_MESSAGE}
"""
_ANSWER = f"""
    UPDATE public.messages
    SET content = pg_catalog.jsonb_set(content, ARRAY['0', 'answered'], pg_catalog.to_jsonb($2::text))
    WHERE id = $1 AND status = 'complete'
      AND (author_kind = 'bot' OR (author_kind = 'system' AND provenance ? 'memory_question'))
      AND content -> 0 ->> 'type' = 'choice'
      AND content -> 0 ->> 'answered' IS NULL
      AND content -> 0 -> 'options' @> pg_catalog.jsonb_build_array(
          pg_catalog.jsonb_build_object('id', $2::text)
      )
    RETURNING {_MESSAGE}
"""
_SEARCH = f"""
    SELECT {_MESSAGE}, (
        SELECT c.scope_id FROM public.conversations c WHERE c.id = m.conversation_id
    ) AS search_scope FROM public.messages m
    WHERE search @@ public.mantle_search_query($1) AND status <> 'redacted'
      AND EXISTS (SELECT 1 FROM public.conversations c
                  WHERE c.id = m.conversation_id AND c.owner_id = m.owner_id AND c.kind <> 'quick')
    ORDER BY pg_catalog.ts_rank_cd(search, public.mantle_search_query($1)) DESC, id DESC
    LIMIT $2
"""


def _json(value: object) -> object:
    return json.loads(value) if isinstance(value, str) else value


def _conversation(row: asyncpg.Record) -> Conversation:
    return Conversation(
        id=row["id"],
        kind=row["kind"],
        scope_id=row["scope_id"],
        title=row["title"],
        bot_ids=list(row["bot_ids"]),
        pinned=cast(list[JsonValue], _json(row["pinned"])),
        archived_at=row["archived_at"],
        last_message_at=row["last_message_at"],
        version=row["version"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        members=cast(list[JsonObject], _json(row["members"])),
    )


def _message(row: asyncpg.Record) -> Message:
    return Message(
        id=row["id"],
        conversation_id=row["conversation_id"],
        thread_id=row["thread_id"],
        author_kind=row["author_kind"],
        author_id=row["author_id"],
        role=row["role"],
        content=cast(list[JsonObject], _json(row["content"])),
        text=row["text"],
        task_id=row["task_id"],
        run_id=row["run_id"],
        reply_to=row["reply_to"],
        status=row["status"],
        trust=row["trust"],
        edited_at=row["edited_at"],
        created_at=row["created_at"],
        search_scope=row.get("search_scope"),
        provenance=cast(JsonObject, _json(row["provenance"])),
    )


class PostgresSummaryDiscovery:
    """Return identifiers for idle work. Summary text always uses a tenant transaction."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def due(self, before: datetime, limit: int = 32) -> list[tuple[UUID, SummaryTarget]]:
        async with self._database.unscoped_transaction() as conn:
            rows = await conn.fetch(
                "SELECT * FROM admin.due_conversation_summaries($1, $2)", before, limit
            )
        return [
            (
                row["owner_id"],
                SummaryTarget(
                    row["conversation_id"], row["revision"], row["after_id"], row["through_id"]
                ),
            )
            for row in rows
        ]


class PostgresConversationStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    @tenant_query
    async def create(
        self,
        ctx: TenantContext,
        draft: ConversationDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Conversation:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            bots = list(dict.fromkeys(draft.bot_ids))
            if await conn.fetchval(_OWN_BOTS, bots) != len(bots):
                raise ConversationNotFound
            root = f"user:{ctx.user_id}"
            if draft.scope_id == root:  # Direct chats live in the root, made on first use.
                await conn.execute(_ROOT, root, ctx.user_id, now)
            try:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        _CREATE,
                        draft.id,
                        ctx.user_id,
                        draft.kind,
                        draft.scope_id,
                        draft.title,
                        bots,
                        now,
                    )
            except asyncpg.ForeignKeyViolationError:
                raise ConversationNotFound from None
            if row is None:
                raise ConversationNotFound
            conversation = _conversation(row)
            await self._events.append(
                ctx, conversation_event(ctx, conversation, "conversation.created"), uow=unit
            )
            if conversation.kind == "quick":
                await PostgresJobQueue(self._database).enqueue(
                    quick_job(ctx, conversation.id, now + QUICK_IDLE), now, work=unit
                )
            return conversation

    @tenant_query
    async def keep(self, ctx: TenantContext, conversation_id: UUID, now: datetime) -> Conversation:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_KEEP, conversation_id, now)
            if row is None:
                raise ConversationNotFound
            conversation = _conversation(row)
            await self._events.append(
                ctx, conversation_event(ctx, conversation, "conversation.updated"), uow=unit
            )
            return conversation

    @tenant_query
    async def expire_quick(
        self, ctx: TenantContext, conversation_id: UUID, now: datetime
    ) -> datetime | None:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            state = await conn.fetchrow(_QUICK_STATE, conversation_id)
            if state is None:  # kept, or gone
                return None
            action, again = quick_step(
                state["archived_at"], state["last_message_at"], state["created_at"], now
            )
            if action == "archive":
                row = await conn.fetchrow(_QUICK_ARCHIVE, conversation_id, now)
                if row is not None:
                    await self._events.append(
                        ctx,
                        conversation_event(ctx, _conversation(row), "conversation.updated"),
                        uow=unit,
                    )
            elif action == "purge":
                await conn.execute(_QUICK_PURGE, conversation_id, now)
            return again

    @tenant_query
    async def list_conversations(
        self,
        ctx: TenantContext,
        *,
        archived: bool = False,
        limit: int = 50,
        scope_patterns: tuple[str, ...] | None = None,
        blocked_patterns: tuple[str, ...] = (),
    ) -> list[Conversation]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _LIST, archived, max(1, min(limit, 200)), scope_patterns, blocked_patterns
            )
        return [replace(_conversation(row), latest=row["latest"]) for row in rows]

    @tenant_query
    async def get(
        self, ctx: TenantContext, conversation_id: UUID, *, work: UnitOfWork | None = None
    ) -> Conversation | None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_GET, conversation_id)
        return None if row is None else _conversation(row)

    @tenant_query
    async def update(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        changes: ConversationChanges,
        expected_version: int,
        now: datetime,
    ) -> Conversation:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            current_row = await conn.fetchrow(_GET, conversation_id)
            if current_row is None:
                raise ConversationNotFound
            current = _conversation(current_row)
            bots = (
                current.bot_ids if changes.bot_ids is None else list(dict.fromkeys(changes.bot_ids))
            )
            if await conn.fetchval(_OWN_BOTS, bots) != len(bots):
                raise ConversationNotFound
            row = await conn.fetchrow(
                _UPDATE,
                conversation_id,
                expected_version,
                current.title if changes.title is None else changes.title,
                bots,
                changes.archived,
                now,
            )
            if row is None:
                raise ConversationConflict(current.version)
            conversation = _conversation(row)
            await self._events.append(
                ctx, conversation_event(ctx, conversation, "conversation.updated"), uow=unit
            )
            return conversation

    @tenant_query
    async def post(
        self,
        ctx: TenantContext,
        draft: MessageDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Message:
        trust, provenance = draft.source()
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            conversation = await conn.fetchrow(_ACTIVE, draft.conversation_id)
            if conversation is None:
                raise ConversationNotFound
            if conversation["archived_at"] is not None:
                raise ConversationArchived
            try:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        _POST,
                        draft.id,
                        ctx.user_id,
                        draft.conversation_id,
                        draft.thread_id,
                        draft.author_kind,
                        draft.author_id,
                        draft.role,
                        draft.content,
                        draft.text,
                        draft.task_id,
                        draft.run_id,
                        draft.reply_to,
                        draft.status,
                        trust,
                        provenance,
                        now,
                    )
            except asyncpg.ForeignKeyViolationError:
                raise ConversationNotFound from None
            assert row is not None
            await conn.execute(_TOUCH, draft.conversation_id, now)
            message = _message(row)
            event = await self._events.append(
                ctx,
                message_event(
                    ctx, conversation["scope_id"], message, "message.created", actor=draft.actor()
                ),
                uow=unit,
            )
            if (
                message.author_kind == "bot"
                and message.content
                and message.content[0].get("type") == "choice"
                and message.provenance.get("routing") == "ask"
                and "approval" not in message.provenance
                and "import_job_id" not in message.provenance
            ):
                await schedule_notice(self._database, unit, now, "message", message.id, event.id)
            if conversation["members"]:
                await self._relay(ctx, unit, message, now, event.id)
            return message

    async def _relay(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        message: Message,
        now: datetime,
        change: int,
    ) -> None:
        if (job := relay_job(ctx, message, now, change)) is not None:
            await PostgresJobQueue(self._database).enqueue(job, now, work=unit)

    @tenant_query
    async def mirror(
        self,
        ctx: TenantContext,
        draft: MessageDraft,
        now: datetime,
        *,
        reply_to_room: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> tuple[Message, bool] | None:
        original = UUID(str(draft.provenance["room_message"]))
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            if await conn.fetchrow(_ACTIVE, draft.conversation_id) is None:  # Also the lock.
                raise ConversationNotFound
            existing = await conn.fetchval(_COPY, draft.conversation_id, original)
            if existing is not None:
                row = await conn.fetchrow(
                    _REFRESH_COPY, existing, draft.content, draft.text, draft.status, now
                )
                if row is not None:
                    await self._updated(ctx, unit, _message(row))
                    return _message(row), False
                current = await conn.fetchrow(_GET_MESSAGE, existing)
                assert current is not None
                return _message(current), False
            if draft.status == "redacted":
                return None
            reply = (
                None
                if reply_to_room is None
                else await conn.fetchval(_COPY, draft.conversation_id, reply_to_room)
            )
            return await self.post(ctx, replace(draft, reply_to=reply), now, work=unit), True

    @tenant_query
    async def messages(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        before: UUID | None = None,
        after: UUID | None = None,
        limit: int = 50,
        task_id: UUID | None = None,
        also_tasks: tuple[UUID, ...] = (),
    ) -> list[Message]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _PAGE,
                conversation_id,
                before,
                max(1, min(limit, 200)),
                task_id,
                after,
                list(also_tasks),
            )
        return [_message(row) for row in reversed(rows)]

    @tenant_query
    async def sent(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        before: UUID | None = None,
        limit: int = 200,
    ) -> list[SentMessage]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _SENT, conversation_id, before, max(1, min(limit, 200)), ctx.user_id
            )
        return [SentMessage(**dict(row)) for row in reversed(rows)]

    @tenant_query
    async def summaries(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        limit: int = 20,
        task_id: UUID | None = None,
    ) -> list[Summary]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_SUMMARIES, conversation_id, max(1, min(limit, 100)), task_id)
        return [Summary(**dict(row)) for row in rows]

    @staticmethod
    async def _previous_summary(conn: Connection, conversation_id: UUID) -> Summary | None:
        row = await conn.fetchrow(_SUMMARIES, conversation_id, 1, None)
        return None if row is None else Summary(**dict(row))

    @tenant_query
    async def summary_target(
        self, ctx: TenantContext, conversation_id: UUID
    ) -> SummaryTarget | None:
        async with self._database.tenant_transaction(ctx) as conn:
            source = await conn.fetchrow(_SUMMARY_SOURCE, conversation_id)
            if source is None:
                raise ConversationNotFound
            if source["archived_at"] is not None:
                raise ConversationArchived
            boundary = await conn.fetchval(_SUMMARY_BOUNDARY, conversation_id)
            previous = await self._previous_summary(conn, conversation_id)
        after = None if previous is None else previous.upto_message_id
        if boundary is None or (after is not None and after >= boundary):
            return None
        return SummaryTarget(conversation_id, source["summary_revision"], after, boundary)

    @staticmethod
    def _summary_available(
        source: asyncpg.Record | None, target: SummaryTarget, idle_before: datetime | None
    ) -> bool:
        return (
            source is not None
            and source["archived_at"] is None
            and source["summary_revision"] == target.revision
            and (
                idle_before is None
                or (
                    source["last_message_at"] is not None
                    and source["last_message_at"] <= idle_before
                )
            )
        )

    @tenant_query
    async def summary_batch(
        self, ctx: TenantContext, target: SummaryTarget, *, idle_before: datetime | None = None
    ) -> SummaryBatch | None:
        async with self._database.tenant_transaction(ctx) as conn:
            source = await conn.fetchrow(_SUMMARY_SOURCE, target.conversation_id)
            if source is None or not self._summary_available(source, target, idle_before):
                return None
            previous = await self._previous_summary(conn, target.conversation_id)
            if (None if previous is None else previous.upto_message_id) != target.after_id:
                return None
            rows = await conn.fetch(
                _SUMMARY_BATCH,
                target.conversation_id,
                target.after_id,
                target.through_id,
                SUMMARY_BATCH_SIZE,
            )
        return SummaryBatch(source["scope_id"], previous, [_message(row) for row in rows])

    @tenant_query
    async def save_summary(
        self,
        ctx: TenantContext,
        target: SummaryTarget,
        summary: Summary,
        *,
        idle_before: datetime | None = None,
        work: UnitOfWork | None = None,
    ) -> bool:
        if summary.conversation_id != target.conversation_id or not target.covers(
            summary.upto_message_id
        ):
            return False
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            source = await conn.fetchrow(_LOCK_SUMMARY_SOURCE, target.conversation_id)
            if source is None or not self._summary_available(source, target, idle_before):
                return False
            previous = await self._previous_summary(conn, target.conversation_id)
            if (None if previous is None else previous.upto_message_id) != target.after_id:
                return False
            stored = await conn.fetchval(
                _SAVE_SUMMARY,
                summary.id,
                ctx.user_id,
                summary.conversation_id,
                summary.upto_message_id,
                summary.content,
                summary.model,
                summary.kind,
                summary.created_at,
                summary.trust,
                summary.provenance,
            )
            if stored is None:
                return False
            await self._events.append(
                ctx, summary_event(ctx, source["scope_id"], summary), uow=unit
            )
        return True

    @tenant_query
    async def get_message(
        self, ctx: TenantContext, message_id: UUID, *, work: UnitOfWork | None = None
    ) -> Message | None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_GET_MESSAGE, message_id)
        return None if row is None else _message(row)

    @tenant_query
    async def claim_routing(
        self, ctx: TenantContext, message_id: UUID, now: datetime, *, work: UnitOfWork
    ) -> bool:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            return await conn.fetchval(_CLAIM_ROUTE, message_id, now) is not None

    @tenant_query
    async def assign_task(
        self, ctx: TenantContext, message_id: UUID, task_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_ASSIGN_TASK, message_id, task_id)
            if row is not None:
                await self._updated(ctx, unit, _message(row))

    async def _updated(
        self, ctx: TenantContext, unit: DatabaseUnitOfWork, message: Message
    ) -> None:
        conn = unit.connection_for(self._database, ctx)
        scope_id = await conn.fetchval(_SCOPE, message.conversation_id)
        event = await self._events.append(
            ctx, message_event(ctx, scope_id, message, "message.updated"), uow=unit
        )
        if (
            message.author_kind == "bot"
            and message.provenance.get("routing") == "ask"
            and "approval" not in message.provenance
            and message.content
            and message.content[0].get("type") == "choice"
            and message.content[0].get("answered")
        ):
            await schedule_notice(
                self._database, unit, event.ts, "message", message.id, closed=True
            )

    async def _change(
        self,
        ctx: TenantContext,
        statement: str,
        event_type: str,
        message_id: UUID,
        *args: object,
        work: UnitOfWork | None = None,
        activity_at: datetime | None = None,
    ) -> Message:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            # Editing a completed message also updates its conversation through triggers.
            if await conn.fetchval(_LOCK_MESSAGE_CONVERSATION, message_id) is None:
                raise MessageNotFound
            row = await conn.fetchrow(statement, message_id, *args)
            if row is None:
                raise MessageNotFound
            message = _message(row)
            if activity_at is not None:
                await conn.execute(_TOUCH, message.conversation_id, activity_at)
            scope_id = await conn.fetchval(_SCOPE, message.conversation_id)
            event = await self._events.append(
                ctx, message_event(ctx, scope_id, message, event_type), uow=unit
            )
            if self._database.inbox_enabled and message.status == "redacted":
                if message.provenance.get("routing") == "ask":
                    await schedule_notice(
                        self._database, unit, event.ts, "message", message.id, closed=True
                    )
                elif message.author_kind == "user":
                    # A routing card cannot be answered once its source was withdrawn.
                    replies = await conn.fetch(
                        """SELECT id FROM public.messages WHERE owner_id=$1
                        AND conversation_id=$2 AND reply_to=$3 AND author_kind='bot'
                        AND provenance->>'routing'='ask' AND status='complete'""",
                        ctx.user_id,
                        message.conversation_id,
                        message.id,
                    )
                    for reply in replies:
                        await schedule_notice(
                            self._database, unit, event.ts, "message", reply["id"], closed=True
                        )
                elif message.author_kind == "system" and "memory_question" in message.provenance:
                    question = await conn.fetchval(
                        "SELECT id FROM public.memory_questions WHERE owner_id=$1 AND message_id=$2",
                        ctx.user_id,
                        message.id,
                    )
                    if question is not None:
                        await schedule_notice(
                            self._database, unit, event.ts, "memory", question, closed=True
                        )
            if await conn.fetchval(_IS_SHARED, message.conversation_id):
                await self._relay(ctx, unit, message, event.ts, event.id)
            return message

    @tenant_query
    async def edit(
        self,
        ctx: TenantContext,
        message_id: UUID,
        content: list[JsonObject],
        text: str,
        now: datetime,
    ) -> Message:
        return await self._change(
            ctx,
            _EDIT,
            "message.updated",
            message_id,
            content,
            text,
            now,
            ctx.user_id,
            activity_at=now,
        )

    @tenant_query
    async def finish(
        self,
        ctx: TenantContext,
        message_id: UUID,
        content: list[JsonObject],
        text: str,
        status: Literal["complete", "failed"],
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Message:
        return await self._change(
            ctx,
            _FINISH,
            "message.completed",
            message_id,
            content,
            text,
            status,
            work=work,
            activity_at=now,
        )

    @tenant_query
    async def append_stream(
        self, ctx: TenantContext, message_id: UUID, delta: str, *, work: UnitOfWork | None = None
    ) -> Message:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_APPEND_STREAM, message_id, delta)
            if row is None:
                raise MessageNotFound
            message = _message(row)
            if delta:
                scope_id = await conn.fetchval(_SCOPE, message.conversation_id)
                await self._events.append(
                    ctx,
                    message_event(
                        ctx,
                        scope_id,
                        message,
                        "message.delta",
                        delta_start=len(message.text) - len(delta),
                    ),
                    uow=unit,
                )
            return message

    async def _fail_run_streams(
        self, ctx: TenantContext, run_id: UUID, work: DatabaseUnitOfWork
    ) -> None:
        conn = work.connection_for(self._database, ctx)
        for row in await conn.fetch(_FAIL_STREAMS, run_id):
            message = _message(row)
            scope_id = await conn.fetchval(_SCOPE, message.conversation_id)
            await self._events.append(
                ctx, message_event(ctx, scope_id, message, "message.completed"), uow=work
            )

    @tenant_query
    async def redact(self, ctx: TenantContext, message_id: UUID, now: datetime) -> Message:
        return await self._change(ctx, _REDACT, "message.updated", message_id, now, activity_at=now)

    @tenant_query
    async def mark_answered(
        self,
        ctx: TenantContext,
        message_id: UUID,
        option_id: str,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(_ANSWER, message_id, option_id)
            if row is None:
                return False
            message = _message(row)
            await self._updated(ctx, unit, message)
            return True

    @tenant_query
    async def search(self, ctx: TenantContext, text: str, *, limit: int = 20) -> list[Message]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_SEARCH, text, max(1, min(limit, 50)))
        return [_message(row) for row in rows]
