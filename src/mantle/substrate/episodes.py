"""Tenant-scoped PostgreSQL storage and bounded source reads for episodes."""

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust

from .database import Connection, Database
from .episodes_protocol import (
    MAX_EVIDENCE,
    MAX_REQUEST,
    MAX_TRANSCRIPT_BYTES,
    Episode,
    EpisodeBatch,
    EpisodeCursor,
    EpisodeDraft,
    EpisodeEvidence,
    EpisodeNotIdle,
    EpisodeTarget,
    close_episode_job,
    materialize_episodes,
)
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft
from .memory_policy import policy_for_work
from .memory_protocol import EMBED_MEMORY, Embedding
from .memory_writer_protocol import eligible_for_writing, memory_write_job
from .protocol import Owner
from .registry import tenant_query
from .tasks_protocol import MACHINE_PROMPTS, machine_prompt

_EPISODE = """
    id, owner_kind, owner_id, scope_id, source_kind, source_id, started_at, ended_at, title,
    summary, message_ids, trust, provenance, status, last_used_at, created_at, updated_at
"""
_GET = (
    f"SELECT {_EPISODE} FROM public.episodes WHERE id = $1 AND (status = 'active' OR $2::boolean)"
)
_PAGE = f"""
    WITH grants(pattern, allowed) AS (
      SELECT pg_catalog.unnest($6::text[]), true
      UNION ALL
      SELECT pg_catalog.unnest($7::text[]), false
    )
    SELECT {_EPISODE} FROM public.episodes WHERE status = 'active'
      AND ($1::text IS NULL OR scope_id = $1 OR pg_catalog.starts_with(scope_id, $1 || '/'))
      AND ($2::text IS NULL OR search @@ public.mantle_search_query($2))
      AND ($3::timestamptz IS NULL OR (ended_at, id) < ($3, $4::uuid))
      AND ($6::text[] IS NULL OR (
        SELECT COALESCE(pg_catalog.bool_and(allowed), false) FROM grants
        WHERE scope_id = pattern OR (pg_catalog.right(pattern, 3) = '/**' AND (
          scope_id = pg_catalog.left(pattern, -3)
          OR pg_catalog.starts_with(scope_id, pg_catalog.left(pattern, -2))
        ))
      ))
    ORDER BY ended_at DESC, id DESC LIMIT $5
"""
_CONVERSATION = """
    SELECT owner_kind, owner_id, scope_id, summary_revision, archived_at, last_message_at
    FROM public.conversations WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2
"""
_LOCK_CONVERSATION = _CONVERSATION + " FOR NO KEY UPDATE"
_CONVERSATION_AFTER = """
    SELECT through_message_id FROM public.episodes
    WHERE owner_id = $1 AND source_kind = 'conversation' AND source_id = $2 AND thread_id IS NULL
    ORDER BY through_message_id DESC NULLS LAST LIMIT 1
"""
# Who spoke, which bot a user's message went to, and what a handoff asked for. A message is
# the system's own when its task says so, which also covers messages stored before 0016.
_SPOKEN = """
    m.id, m.role, m.text, m.created_at, m.trust, m.provenance, m.author_kind,
    b.name AS bot_name, b.scope_id AS bot_scope, giver.name AS requested_by,
    CASE WHEN giver.id IS NOT NULL THEN t.description END AS request,
    t.created_by AS task_origin,
    m.author_kind = 'user' AND (
      SELECT pg_catalog.count(*) > 1 FROM public.tasks AS other
      WHERE (other.owner_id, other.owner_kind) = (m.owner_id, m.owner_kind)
        AND other.conversation_id = m.conversation_id
        AND other.created_by->>'message_id' = m.id::text
    ) AS several
"""
_SPEAKERS = """
    LEFT JOIN public.tasks AS t
      ON (t.owner_id, t.owner_kind, t.id) = (m.owner_id, m.owner_kind, m.task_id)
    LEFT JOIN public.bots AS b ON (b.owner_id, b.owner_kind, b.id) = (m.owner_id, m.owner_kind,
      CASE m.author_kind WHEN 'bot' THEN m.author_id WHEN 'user' THEN t.bot_id END)
    LEFT JOIN public.bots AS giver ON (giver.owner_id, giver.owner_kind) = (m.owner_id, m.owner_kind)
      AND m.author_kind = 'bot' AND t.created_by->>'source' = 'bot_handoff'
      AND giver.id::text = t.created_by->>'id'
"""
_CONVERSATION_MESSAGES = f"""
    SELECT {_SPOKEN} FROM public.messages AS m {_SPEAKERS}
    WHERE m.owner_id = $1 AND m.conversation_id = $2 AND m.status = 'complete' AND m.text <> ''
      AND ($3::uuid IS NULL OR m.id > $3) AND m.id <= $4
    ORDER BY m.id LIMIT $5
"""
_RUN_SOURCE = """
    SELECT r.owner_kind, r.owner_id, r.id, r.bot_id, r.task_id, r.started_at, r.ended_at,
      r.checkpoint->>'acp_session' AS session_id, r.summary, r.episode_request,
      COALESCE(NULLIF(t.scope_id, 'user:' || t.owner_id::text),
        CASE WHEN c.kind = 'project' THEN c.scope_id END, b.scope_id) AS scope_id, t.conversation_id
    FROM public.runs AS r
    JOIN public.tasks AS t ON (t.owner_id, t.owner_kind, t.id) = (r.owner_id, r.owner_kind, r.task_id)
    JOIN public.bots AS b ON (b.owner_id, b.owner_kind, b.id) = (r.owner_id, r.owner_kind, r.bot_id)
    LEFT JOIN public.conversations AS c ON (c.owner_id, c.owner_kind, c.id) = (t.owner_id, t.owner_kind, t.conversation_id)
    WHERE r.owner_id = $1 AND r.id = $2 AND r.ended_at IS NOT NULL
      AND r.status IN ('done', 'failed', 'cancelled', 'lost', 'paused')
"""
_LOCK_RUN_SOURCE = _RUN_SOURCE + " FOR NO KEY UPDATE OF r"
_RUN_COVERAGE = """
    SELECT through_message_id FROM public.episodes WHERE owner_id = $1 AND source_kind = $2 AND source_id = $3
    ORDER BY through_message_id DESC NULLS LAST LIMIT 1
"""
_RUN_MESSAGES = f"""
    SELECT {_SPOKEN} FROM public.messages AS m {_SPEAKERS}
    WHERE m.owner_id = $1 AND m.conversation_id = $2 AND m.status = 'complete' AND m.text <> ''
      AND (m.run_id = $3 OR (m.run_id IS NULL AND m.task_id = $4 AND m.created_at <= $5))
      AND ($7::uuid IS NULL OR m.id > $7)
    ORDER BY m.id LIMIT $6
"""
_ACP_CONTINUATION = """
    SELECT r.ended_at IS NULL FROM public.runs AS r JOIN public.tasks AS t
      ON (t.owner_id, t.owner_kind, t.id) = (r.owner_id, r.owner_kind, r.task_id)
    WHERE r.owner_id = $1 AND r.bot_id = $2 AND t.conversation_id IS NOT DISTINCT FROM $3
      AND ($3 IS NOT NULL OR r.task_id = $7)
      AND r.id <> $4 AND ((r.ended_at IS NULL AND r.status = 'running'
        AND r.checkpoint->>'acp_pending_session' = $5) OR (
        r.checkpoint->>'acp_session' = $5 AND (r.ended_at, r.id) > ($6::timestamptz, $4)
      ))
    ORDER BY r.ended_at DESC NULLS FIRST LIMIT 1
"""
_ACP_MESSAGES = f"""
    WITH session_turns AS (
      SELECT r.id, r.task_id, r.ended_at FROM public.runs AS r JOIN public.tasks AS t
        ON (t.owner_id, t.owner_kind, t.id) = (r.owner_id, r.owner_kind, r.task_id)
      WHERE r.owner_id = $1 AND r.bot_id = $2 AND t.conversation_id = $3
        AND r.checkpoint->>'acp_session' = $4 AND (r.ended_at, r.id) <= ($5, $7)
    )
    SELECT {_SPOKEN} FROM public.messages AS m {_SPEAKERS}
    WHERE m.owner_id = $1 AND m.conversation_id = $3 AND m.status = 'complete' AND m.text <> ''
      AND NOT EXISTS (
        SELECT FROM public.episodes AS e JOIN session_turns AS r ON r.id = e.source_id
        WHERE e.owner_id = $1 AND e.source_kind = 'agent_session' AND e.message_ids @> ARRAY[m.id]
      )
      AND EXISTS (SELECT FROM session_turns AS r WHERE r.id = m.run_id
        OR (m.run_id IS NULL AND r.task_id = m.task_id AND m.created_at <= r.ended_at))
    ORDER BY m.id LIMIT $6
"""
_EVIDENCE = f"""
    SELECT {_SPOKEN}
    FROM public.episodes AS e JOIN public.messages AS m
      ON (m.owner_id, m.owner_kind) = (e.owner_id, e.owner_kind) AND m.id = ANY(e.message_ids)
    {_SPEAKERS}
    WHERE e.id = $1 AND e.status = 'active' AND m.status = 'complete'
    ORDER BY m.id
"""
_WRITER_CONVERSATION_TURNS = """
    SELECT pg_catalog.count(*) = 3 FROM (
      SELECT 1 FROM public.messages AS m WHERE m.owner_kind = 'user' AND m.owner_id = $1
        AND m.conversation_id = $2 AND m.created_at <= $3 AND m.role = 'user'
        AND m.status = 'complete' AND m.text <> '' AND NOT EXISTS (
          SELECT FROM public.tasks AS t
          WHERE (t.owner_id, t.owner_kind, t.id) = (m.owner_id, m.owner_kind, m.task_id)
            AND t.created_by->>'message_id' = m.id::text
            AND t.created_by->>'source' = ANY($4::text[])
        ) LIMIT 3
    ) AS turns
"""
_INSERT = """
    INSERT INTO public.episodes (id, owner_kind, owner_id, scope_id, source_kind, source_id,
      through_message_id, started_at, ended_at, title, summary, message_ids, trust, provenance,
      created_at, updated_at, input_through_message_id)
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $15, $16)
"""
_WAITING = """
    SELECT count(*) FROM public.episodes AS e
    WHERE e.owner_id = $1 AND e.owner_kind = 'user' AND e.status = 'active' AND NOT EXISTS (
      SELECT FROM public.episode_embeddings AS v
      WHERE v.owner_id = e.owner_id AND v.episode_id = e.id AND v.model = $2)
"""
_EMBED = """
    INSERT INTO public.episode_embeddings (owner_kind, owner_id, episode_id, model, dim, embedding, created_at)
    SELECT owner_kind, owner_id, id, $2, $3, $4::text::public.vector, $5
    FROM public.episodes WHERE id = $1 AND owner_id = $6 AND status IN ('active','archived') FOR KEY SHARE
    ON CONFLICT (owner_id, episode_id, model) DO UPDATE SET dim = EXCLUDED.dim,
      embedding = EXCLUDED.embedding, created_at = EXCLUDED.created_at
    RETURNING episode_id
"""


def _object(raw: object) -> JsonObject:
    return cast(JsonObject, json.loads(raw) if isinstance(raw, str) else raw)


def _episode(row: asyncpg.Record) -> Episode:
    return Episode(
        row["id"],
        Owner(row["owner_kind"], row["owner_id"]),
        row["scope_id"],
        row["source_kind"],
        row["source_id"],
        row["started_at"],
        row["ended_at"],
        row["title"],
        row["summary"],
        tuple(row["message_ids"]),
        row["trust"],
        _object(row["provenance"]),
        row["status"],
        row["last_used_at"],
        row["created_at"],
        row["updated_at"],
    )


def _evidence(row: asyncpg.Record, reader: UUID) -> EpisodeEvidence:
    task = _object(row["task_origin"]) if row["task_origin"] is not None else {}
    trust = content_trust(row["trust"], _object(row["provenance"]), reader=reader)
    if row["author_kind"] == "user" and machine_prompt(task, row["id"]):
        # Not the user's words, so it can neither confirm a memory nor count as their turn.
        return EpisodeEvidence(row["id"], "system", row["text"], row["created_at"], trust)
    account = _object(row["provenance"]).get("author_of")
    if isinstance(account, str) and account:
        # Another account's words (0015 §3.4): named as theirs, and never any bot's experience.
        return EpisodeEvidence(
            row["id"], row["role"], row["text"], row["created_at"], trust, account=account
        )
    request = row["request"]
    if request is not None and task.get("trust") != "internal":
        trust = "untrusted"
    return EpisodeEvidence(
        row["id"],
        row["role"],
        row["text"],
        row["created_at"],
        trust,
        None if row["several"] else row["bot_name"],
        None if row["several"] else row["bot_scope"],
        None if request is None else request[:MAX_REQUEST],
        row["requested_by"],
    )


def _bounded(rows: Sequence[asyncpg.Record], reader: UUID) -> tuple[EpisodeEvidence, ...]:
    remaining = MAX_TRANSCRIPT_BYTES
    result: list[EpisodeEvidence] = []
    for row in rows:
        evidence = _evidence(row, reader)
        size = len(evidence.text.encode()) + len((evidence.request or "").encode())
        if result and size > remaining:
            break
        result.append(evidence)
        remaining -= size
    return tuple(result)


class PostgresEpisodeStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events
        self._jobs = PostgresJobQueue(database)

    @tenant_query
    async def batch(
        self, ctx: TenantContext, target: EpisodeTarget, idle_before: datetime
    ) -> EpisodeBatch | None:
        async with self._database.tenant_transaction(ctx) as conn:
            return await self._batch(conn, ctx, target, idle_before)

    async def _batch(
        self,
        conn: Connection,
        ctx: TenantContext,
        target: EpisodeTarget,
        idle_before: datetime,
        *,
        locked: bool = False,
    ) -> EpisodeBatch | None:
        if target.kind == "conversation":
            return await self._conversation_batch(conn, ctx, target, idle_before, locked=locked)
        if target.kind not in ("run", "agent_session"):
            return None
        return await self._run_batch(conn, ctx, target, idle_before, locked=locked)

    async def _conversation_batch(
        self,
        conn: Connection,
        ctx: TenantContext,
        target: EpisodeTarget,
        idle_before: datetime,
        *,
        locked: bool,
    ) -> EpisodeBatch | None:
        owner = ctx.user_id
        row = await conn.fetchrow(
            _LOCK_CONVERSATION if locked else _CONVERSATION, owner, target.source_id
        )
        if (
            row is None
            or target.through_id is None
            or row["summary_revision"] != target.revision
            or row["archived_at"] is not None
            or row["last_message_at"] is None
            or row["last_message_at"] > idle_before
            or await conn.fetchval(_CONVERSATION_AFTER, owner, target.source_id) != target.after_id
        ):
            return None
        rows = await conn.fetch(
            _CONVERSATION_MESSAGES,
            owner,
            target.source_id,
            target.after_id,
            target.through_id,
            MAX_EVIDENCE,
        )
        evidence = _bounded(rows, owner)
        return (
            EpisodeBatch(
                target,
                Owner.user(owner),
                row["scope_id"],
                target.source_id,
                target.revision,
                evidence,
            )
            if evidence
            else None
        )

    async def _run_batch(
        self,
        conn: Connection,
        ctx: TenantContext,
        target: EpisodeTarget,
        idle_before: datetime,
        *,
        locked: bool,
    ) -> EpisodeBatch | None:
        owner = ctx.user_id
        row = await conn.fetchrow(
            _LOCK_RUN_SOURCE if locked else _RUN_SOURCE, owner, target.source_id
        )
        if row is None or row["scope_id"] is None:
            return None
        coverage = await conn.fetchrow(_RUN_COVERAGE, owner, target.kind, target.source_id)
        if coverage is not None and (
            target.after_id is None or coverage["through_message_id"] != target.after_id
        ):
            return None
        if coverage is None and target.after_id is not None:
            return None
        conversation_id = row["conversation_id"]
        revision = None
        if conversation_id is not None:
            conversation = await conn.fetchrow(
                _LOCK_CONVERSATION if locked else _CONVERSATION, owner, conversation_id
            )
            if conversation is None:
                return None
            revision = conversation["summary_revision"]
        if target.kind == "agent_session":
            session_id = row["session_id"]
            if not session_id:
                return None
            if row["ended_at"] > idle_before:
                raise EpisodeNotIdle
            active = await conn.fetchval(
                _ACP_CONTINUATION,
                owner,
                row["bot_id"],
                conversation_id,
                target.source_id,
                session_id,
                row["ended_at"],
                row["task_id"],
            )
            if active is True:
                raise EpisodeNotIdle
            if active is False:
                return None
            rows = await conn.fetch(
                _ACP_MESSAGES,
                owner,
                row["bot_id"],
                conversation_id,
                session_id,
                row["ended_at"],
                MAX_EVIDENCE,
                target.source_id,
            )
        else:
            rows = await conn.fetch(
                _RUN_MESSAGES,
                owner,
                conversation_id,
                target.source_id,
                row["task_id"],
                row["ended_at"],
                MAX_EVIDENCE,
                target.after_id,
            )
        evidence = _bounded(rows, owner)
        if not evidence:
            if conversation_id is not None or target.after_id is not None:
                return None
            evidence = tuple(
                EpisodeEvidence(None, role, text, at, "untrusted")
                for role, text, at in (
                    ("user", row["episode_request"], row["started_at"]),
                    ("assistant", row["summary"], row["ended_at"]),
                )
                if text
            )
            if not evidence:
                return None
        return EpisodeBatch(
            target, Owner.user(owner), row["scope_id"], conversation_id, revision, evidence
        )

    @tenant_query
    async def save_batch(
        self,
        ctx: TenantContext,
        batch: EpisodeBatch,
        drafts: Sequence[EpisodeDraft],
        now: datetime,
        idle_before: datetime,
    ) -> tuple[Episode, ...]:
        built = materialize_episodes(batch, drafts, now)
        writes_eligible = eligible_for_writing(batch.evidence)
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            if await self._batch(conn, ctx, batch.target, idle_before, locked=True) != batch:
                return ()
            if not writes_eligible and batch.conversation_id is not None:
                writes_eligible = bool(
                    await conn.fetchval(
                        _WRITER_CONVERSATION_TURNS,
                        ctx.user_id,
                        batch.conversation_id,
                        batch.evidence[-1].at,
                        list(MACHINE_PROMPTS),
                    )
                )
            if writes_eligible and any(episode.message_ids for episode in built):
                writes_eligible = (await policy_for_work(conn, ctx.user_id)).automatic_extraction
            for episode in built:
                await conn.execute(
                    _INSERT,
                    episode.id,
                    episode.owner.kind,
                    episode.owner.id,
                    episode.scope_id,
                    episode.source_kind,
                    episode.source_id,
                    episode.message_ids[-1] if episode.message_ids else None,
                    episode.started_at,
                    episode.ended_at,
                    episode.title,
                    episode.summary,
                    list(episode.message_ids),
                    episode.trust,
                    episode.provenance,
                    now,
                    batch.evidence[-1].message_id,
                )
                await self._jobs.enqueue(
                    JobDraft(
                        "interactive",
                        EMBED_MEMORY,
                        now,
                        f"memory.embed:episode:{episode.id}",
                        ctx.user_id,
                        {"episode_id": str(episode.id)},
                    ),
                    now,
                    work=unit,
                )
                if writes_eligible and episode.message_ids:
                    await self._jobs.enqueue(memory_write_job(episode, now), now, work=unit)
                await self._events.append(
                    ctx,
                    EventDraft(
                        episode.owner,
                        EventActor("system", None, "internal"),
                        "episode.closed",
                        {
                            "episode_id": str(episode.id),
                            "source_kind": episode.source_kind,
                            "source_id": str(episode.source_id),
                        },
                        scope_id=episode.scope_id,
                        trust=episode.trust,
                        provenance=episode.provenance,
                    ),
                    uow=unit,
                )
            boundary = batch.evidence[-1].message_id
            if batch.target.kind != "conversation" and boundary is not None:
                remaining = replace(batch.target, revision=batch.revision, after_id=boundary)
                if await self._batch(conn, ctx, remaining, idle_before) is not None:
                    await self._jobs.enqueue(
                        close_episode_job(ctx.user_id, remaining, now), now, work=unit
                    )
        return built

    @tenant_query
    async def get(
        self, ctx: TenantContext, episode_id: UUID, *, include_archived: bool = False
    ) -> Episode | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, episode_id, include_archived)
            return None if row is None else _episode(row)

    @tenant_query
    async def page(
        self,
        ctx: TenantContext,
        *,
        scope: str | None = None,
        query: str | None = None,
        before: EpisodeCursor | None = None,
        limit: int = 20,
        scope_patterns: tuple[str, ...] | None = None,
        blocked_patterns: tuple[str, ...] = (),
    ) -> list[Episode]:
        async with self._database.tenant_transaction(ctx) as conn:
            at, episode_id = (None, None) if before is None else before
            rows = await conn.fetch(
                _PAGE, scope, query, at, episode_id, limit, scope_patterns, blocked_patterns
            )
            return [_episode(row) for row in rows]

    @tenant_query
    async def evidence(self, ctx: TenantContext, episode_id: UUID) -> tuple[EpisodeEvidence, ...]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_EVIDENCE, episode_id)
            return tuple(_evidence(row, ctx.user_id) for row in rows)

    @tenant_query
    async def waiting_embeddings(self, ctx: TenantContext, model: str) -> int:
        async with self._database.tenant_transaction(ctx) as conn:
            return int(await conn.fetchval(_WAITING, ctx.user_id, model))

    @tenant_query
    async def store_embedding(
        self, ctx: TenantContext, episode_id: UUID, embedding: Embedding, now: datetime
    ) -> bool:
        async with self._database.tenant_transaction(ctx) as conn:
            return (
                await conn.fetchval(
                    _EMBED,
                    episode_id,
                    embedding.model,
                    len(embedding.vector),
                    embedding.literal(),
                    now,
                    ctx.user_id,
                )
                is not None
            )


class PostgresEpisodeDiscovery:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def due(self, before: datetime, limit: int) -> list[tuple[UUID, EpisodeTarget]]:
        async with self._database.unscoped_transaction() as conn:
            rows = await conn.fetch(
                "SELECT * FROM admin.due_conversation_episodes($1, $2)", before, limit
            )
        return [
            (
                row["owner_id"],
                EpisodeTarget(
                    "conversation",
                    row["conversation_id"],
                    row["revision"],
                    row["after_id"],
                    row["through_id"],
                ),
            )
            for row in rows
        ]
