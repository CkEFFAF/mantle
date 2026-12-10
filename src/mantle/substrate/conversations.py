"""PostgreSQL conversations and messages."""

import json
from datetime import datetime
from typing import Literal, cast
from uuid import UUID

import asyncpg
from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .conversations_protocol import (
    Conversation,
    ConversationArchived,
    ConversationChanges,
    ConversationConflict,
    ConversationDraft,
    ConversationNotFound,
    Message,
    MessageDraft,
    MessageNotFound,
    conversation_event,
    message_event,
)
from .database import Database, DatabaseUnitOfWork
from .events import PostgresEventLog
from .protocol import UnitOfWork
from .registry import tenant_query

_CONVERSATION = """id, kind, scope_id, title, bot_ids, pinned, archived_at, last_message_at,
      version, created_at, updated_at"""
_MESSAGE = """id, conversation_id, thread_id, author_kind, author_id, role, content, text,
      task_id, run_id, reply_to, status, trust, edited_at, created_at, provenance"""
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
        AND (($3 = 'direct' AND kind = 'user') OR ($3 = 'project' AND kind = 'project'))
    RETURNING {_CONVERSATION}
"""
_LIST = f"""
    WITH grants(pattern, allowed) AS (
      SELECT pg_catalog.unnest($3::text[]), true
      UNION ALL
      SELECT pg_catalog.unnest($4::text[]), false
    )
    SELECT {_CONVERSATION} FROM public.conversations
    WHERE (archived_at IS NOT NULL) = $1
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
      version = version + 1, updated_at = $6
    WHERE id = $1 AND version = $2
    RETURNING {_CONVERSATION}
"""
_ACTIVE = """
    SELECT scope_id, archived_at FROM public.conversations WHERE id = $1 FOR UPDATE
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
    WHERE conversation_id = $1 AND ($2::uuid IS NULL OR id < $2) AND ($4::uuid IS NULL OR task_id = $4)
      AND ($4::uuid IS NULL OR NOT EXISTS (
          SELECT FROM public.steering_messages AS s JOIN public.runs AS r ON r.id = s.run_id
          WHERE s.message_id = public.messages.id AND s.delivered_at IS NULL AND r.status = 'running'
      ))
    ORDER BY id DESC LIMIT $3
"""
_GET_MESSAGE = f"SELECT {_MESSAGE} FROM public.messages WHERE id = $1"
_CLAIM_ROUTE = """
    UPDATE public.messages SET routed_at = $2 WHERE id = $1
    AND routed_at IS NULL AND status = 'complete'
    RETURNING id
"""
_ASSIGN_TASK = f"""
    UPDATE public.messages SET task_id = $2
    WHERE id = $1 AND status = 'complete' AND author_kind = 'user' AND task_id IS DISTINCT FROM $2
    RETURNING {_MESSAGE}
"""
_SCOPE = "SELECT scope_id FROM public.conversations WHERE id = $1"
_EDIT = f"""
    UPDATE public.messages SET content = $2, text = $3, edited_at = $4
    WHERE id = $1 AND author_kind = 'user' AND author_id = $5 AND status = 'complete'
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
    WHERE id = $1 AND status <> 'redacted'
    RETURNING {_MESSAGE}
"""
_ANSWER = f"""
    UPDATE public.messages
    SET content = pg_catalog.jsonb_set(content, ARRAY['0', 'answered'], pg_catalog.to_jsonb($2::text))
    WHERE id = $1 AND author_kind = 'bot' AND content -> 0 ->> 'type' = 'choice'
      AND content -> 0 ->> 'answered' IS NULL
      AND content -> 0 -> 'options' @> pg_catalog.jsonb_build_array(
          pg_catalog.jsonb_build_object('id', $2::text)
      )
    RETURNING {_MESSAGE}
"""
_SEARCH = f"""
    SELECT {_MESSAGE} FROM public.messages
    WHERE search @@ public.mantle_search_query($1) AND status <> 'redacted'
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
        provenance=cast(JsonObject, _json(row["provenance"])),
    )


class PostgresConversationStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    @tenant_query
    async def create(
        self, ctx: TenantContext, draft: ConversationDraft, now: datetime
    ) -> Conversation:
        async with self._database.unit_of_work(ctx, None) as unit:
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
            return conversation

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
        return [_conversation(row) for row in rows]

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
                        draft.trust,
                        draft.provenance,
                        now,
                    )
            except asyncpg.ForeignKeyViolationError:
                raise ConversationNotFound from None
            assert row is not None
            await conn.execute(_TOUCH, draft.conversation_id, now)
            message = _message(row)
            await self._events.append(
                ctx,
                message_event(
                    ctx, conversation["scope_id"], message, "message.created", actor=draft.actor()
                ),
                uow=unit,
            )
            return message

    @tenant_query
    async def messages(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        before: UUID | None = None,
        limit: int = 50,
        task_id: UUID | None = None,
    ) -> list[Message]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _PAGE, conversation_id, before, max(1, min(limit, 200)), task_id
            )
        return [_message(row) for row in reversed(rows)]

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
        await self._events.append(
            ctx, message_event(ctx, scope_id, message, "message.updated"), uow=unit
        )

    async def _change(
        self,
        ctx: TenantContext,
        statement: str,
        event_type: str,
        *args: object,
        work: UnitOfWork | None = None,
    ) -> Message:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(statement, *args)
            if row is None:
                raise MessageNotFound
            message = _message(row)
            scope_id = await conn.fetchval(_SCOPE, message.conversation_id)
            await self._events.append(
                ctx, message_event(ctx, scope_id, message, event_type), uow=unit
            )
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
            ctx, _EDIT, "message.updated", message_id, content, text, now, ctx.user_id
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
            ctx, _FINISH, "message.completed", message_id, content, text, status, work=work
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
        return await self._change(ctx, _REDACT, "message.updated", message_id, now)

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
            await self._updated(ctx, unit, _message(row))
            return True

    @tenant_query
    async def search(self, ctx: TenantContext, text: str, *, limit: int = 20) -> list[Message]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_SEARCH, text, max(1, min(limit, 50)))
        return [_message(row) for row in rows]
