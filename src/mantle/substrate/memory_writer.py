"""Commit leased episode writes and resolve their questions in tenant transactions."""

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

from pydantic import TypeAdapter

from mantle.core.protocol import IdSource, JsonObject
from mantle.core.sensitivity import classify
from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust, origin

from .actions import acknowledge_memory_undo, record_action
from .conversations import PostgresConversationStore
from .conversations_protocol import ConversationNotFound, MessageDraft, validate_content
from .database import Connection, Database, DatabaseUnitOfWork
from .episodes import _GET as _GET_EPISODE
from .episodes import _SPEAKERS, _SPOKEN, _episode, _evidence
from .episodes_protocol import Episode, EpisodeEvidence
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .inbox_delivery import schedule_notice
from .jobs_protocol import Job
from .memory import _DROP_EMBEDDINGS, PostgresMemoryStore, _item
from .memory import _GET as _GET_MEMORY
from .memory_access_record import record_access
from .memory_lineage import append_lineage, load_snapshot, snapshot
from .memory_policy import policy_for_work
from .memory_protocol import (
    IMPORTANT,
    MemoryDraft,
    MemoryForbidden,
    MemoryItem,
    MemoryNotFound,
    memory_event,
    tombstone,
)
from .memory_writer_protocol import (
    WRITE_MEMORY,
    AnswerResult,
    LineageEntry,
    MemoryAnswer,
    MemoryQuestion,
    UndoTarget,
    WriteDecision,
    WriterCommit,
    WrittenMemory,
    writable_scopes,
)
from .protocol import Owner, UnitOfWork
from .registry import tenant_query

_SETTLE = "SELECT admin.settle_memory_write($1, $2, $3, $4, $5)"
_CONVERSATION = """
    SELECT c.id FROM public.conversations AS c WHERE c.owner_kind = 'user' AND c.owner_id = $1
      AND c.id = (SELECT m.conversation_id FROM public.messages AS m
        WHERE m.owner_kind = 'user' AND m.owner_id = $1 AND m.id = $2)
      AND c.archived_at IS NULL FOR NO KEY UPDATE
"""
_EVIDENCE = f"""
    SELECT {_SPOKEN} FROM public.messages AS m {_SPEAKERS}
    WHERE m.owner_kind = 'user' AND m.owner_id = $1 AND m.id = ANY($2::uuid[])
      AND m.status = 'complete' AND m.conversation_id = $3
    ORDER BY m.id FOR SHARE OF m
"""
_EPISODE = """
    SELECT id FROM public.episodes
    WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2 AND scope_id = $3
      AND message_ids = $4::uuid[] AND updated_at = $5 AND status = 'active'
    FOR NO KEY UPDATE
"""
_ACTIVE_SCOPE = "SELECT 1 FROM public.scopes WHERE id = $1 AND status = 'active'"
_LIST_LINEAGE = """
    SELECT l.* FROM public.memory_lineage AS l JOIN public.memory_items AS m
      ON (m.owner_id, m.owner_kind) = (l.owner_id, l.owner_kind)
    WHERE m.id = $1 AND (l.memory_id = m.id OR
      (l.op='supersede' AND l.actor->>'kind'='maintenance' AND l.undone_by IS NULL
       AND l.after->>'superseded_by'=m.id::text) OR
      (l.op IN ('supersede', 'undo') AND l.after->'replacement'->>'id' = m.id::text))
    -- UUIDv7 order within a clock tick is local to one writer. Compare the
    -- requested memory's numeric JSONB version before applying the page limit.
    ORDER BY l.created_at DESC,
        CASE WHEN l.memory_id = m.id THEN l.after->'version'
             WHEN l.after->'replacement'->>'id' = m.id::text
             THEN l.after->'replacement'->'version'
        END DESC NULLS LAST,
        l.id DESC LIMIT $2
"""
# Changes made by the background writer from this chat, and by its bots while working in it.
# Text stays out: opening an entry reads the memory itself, which is authorized and audited.
_WRITTEN_IN = """
    WITH chat AS (
      SELECT id, owner_id, owner_kind, scope_id, bot_ids FROM public.conversations
      WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2
    ), work AS (
      SELECT r.id, r.started_at FROM public.runs AS r
      JOIN public.tasks AS t ON (t.owner_id, t.owner_kind, t.id) = (r.owner_id, r.owner_kind, r.task_id)
      JOIN chat AS c ON (c.owner_id, c.owner_kind, c.id) = (t.owner_id, t.owner_kind, t.conversation_id)
      ORDER BY r.started_at DESC, r.id DESC LIMIT 200
    ), changes AS (
      (SELECT l.id FROM public.episodes AS e JOIN public.memory_lineage AS l
         ON (l.owner_id, l.owner_kind, l.episode_id) = (e.owner_id, e.owner_kind, e.id)
       WHERE e.owner_kind = 'user' AND e.owner_id = $1 AND l.actor->>'kind' = 'writer'
         AND l.op <> 'reinforce'
         AND ((e.source_kind = 'conversation' AND e.source_id = $2)
           OR (e.source_kind IN ('run', 'agent_session') AND e.source_id IN (SELECT id FROM work)))
       ORDER BY l.created_at DESC, l.id DESC LIMIT $3)
      UNION
      (SELECT l.id FROM public.memory_items AS i JOIN public.memory_lineage AS l
         ON (l.owner_id, l.owner_kind, l.memory_id) = (i.owner_id, i.owner_kind, i.id)
       WHERE i.owner_kind = 'user' AND i.owner_id = $1 AND l.op = 'add'
         AND l.actor->>'kind' = 'bot'
         AND i.created_at >= (SELECT pg_catalog.min(started_at) FROM work)
         AND i.scope_id = ANY(ARRAY(SELECT scope_id FROM chat UNION SELECT b.scope_id
           FROM public.bots AS b JOIN chat AS c ON b.owner_id = c.owner_id AND b.id = ANY(c.bot_ids)))
         AND l.after->'provenance'->>'ref' IN (SELECT 'run:' || id::text FROM work)
       ORDER BY l.created_at DESC, l.id DESC LIMIT $3)
    )
    SELECT l.id, l.op, l.episode_id, l.created_at, l.undone_by IS NOT NULL AS undone,
      COALESCE((l.after->'replacement'->>'id')::uuid, l.memory_id) AS memory_id, m.scope_id,
      m.kind, m.importance, m.status, m.tier, m.trust, m.provenance,
      own.id AS bot_id, (l.actor->>'bot_id')::uuid AS by_bot_id,
      l.after->'provenance'->>'ref' AS ref
    FROM changes JOIN public.memory_lineage AS l ON l.id = changes.id
    JOIN public.memory_items AS m ON (m.owner_id, m.owner_kind, m.id) = (l.owner_id, l.owner_kind, l.memory_id)
    LEFT JOIN public.bots AS own ON (own.owner_id, own.owner_kind, own.scope_id) = (m.owner_id, m.owner_kind, m.scope_id)
    WHERE l.owner_kind = 'user' AND l.owner_id = $1
    ORDER BY l.created_at DESC, l.id DESC LIMIT $3
"""
# A chat and the agent session or run inside it hold the same messages. Whichever is distilled
# first speaks for them, also when the user has undone what came of it.
_READ_ELSEWHERE = """
    SELECT DISTINCT m.id FROM public.episodes AS e, pg_catalog.unnest(e.message_ids) AS m(id)
    WHERE e.owner_kind = 'user' AND e.owner_id = $1 AND e.id <> $2 AND e.message_ids && $3::uuid[]
      AND m.id = ANY($3::uuid[]) AND EXISTS (
        SELECT 1 FROM public.memory_lineage AS l
        WHERE (l.owner_id, l.owner_kind, l.episode_id) = (e.owner_id, e.owner_kind, e.id)
          AND l.actor->>'kind' = 'writer')
"""
_LOCK_LINEAGES: dict[UndoTarget, str] = {
    "change": """
        SELECT * FROM public.memory_lineage WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2
        FOR NO KEY UPDATE
    """,
    "episode": """
        SELECT * FROM public.memory_lineage WHERE owner_kind = 'user' AND owner_id = $1
          AND (episode_id = $2 OR actor->>'episode_id' = $2::uuid::text) AND op <> 'undo'
        ORDER BY created_at DESC, id DESC FOR NO KEY UPDATE
    """,
    "import": """
        SELECT * FROM public.memory_lineage WHERE owner_kind = 'user' AND owner_id = $1
          AND actor->>'kind' = 'import' AND actor->>'import_job_id' = $2::uuid::text
          AND op <> 'undo' ORDER BY created_at DESC, id DESC FOR NO KEY UPDATE
    """,
}
_UNDO_LINEAGE = """
    UPDATE public.memory_lineage SET undone_by = $4 WHERE owner_id = $1 AND owner_kind = $2 AND id = $3
"""
_LOCK_MEMORY = _GET_MEMORY + " AND owner_kind = 'user' AND owner_id = $2 FOR NO KEY UPDATE"
_LOCK_TARGETS = """
    SELECT id FROM public.memory_items WHERE owner_kind = 'user' AND owner_id = $1
      AND id = ANY($2::uuid[]) ORDER BY id FOR NO KEY UPDATE
"""
_AVAILABLE_EPISODE = """
    SELECT id FROM public.episodes WHERE id = $1 AND owner_id = $2 AND owner_kind = $3
    FOR KEY SHARE SKIP LOCKED
"""
_QUESTION = """
    INSERT INTO public.memory_questions
      (owner_kind, owner_id, id, existing_memory_id, episode_id, reason, original_text, proposal,
       message_id, created_at)
    VALUES ('user', $1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9)
"""
_GET_QUESTION = "SELECT * FROM public.memory_questions WHERE owner_id = $1 AND id = $2"
_LOCK_QUESTION = _GET_QUESTION + " FOR NO KEY UPDATE"
_LOCK_CHOICE = """
    SELECT content -> 0 ->> 'answered' AS answered FROM public.messages
    WHERE owner_kind = 'user' AND owner_id = $1 AND id = $2 AND status = 'complete'
      AND author_kind = 'system' AND provenance ->> 'memory_question' = $3::uuid::text
      AND content -> 0 ->> 'type' = 'choice'
      AND content -> 0 -> 'options' @> pg_catalog.jsonb_build_array(
          pg_catalog.jsonb_build_object('id', $4::text)
      )
    FOR NO KEY UPDATE
"""
_ANSWER_QUESTION = """
    UPDATE public.memory_questions SET status = 'answered', answer = $3, answered_at = $4,
      new_memory_id = $5 WHERE owner_id = $1 AND id = $2
"""
_EXPIRE_QUESTIONS = """
    UPDATE public.memory_questions SET status = 'expired'
    WHERE owner_id = $1 AND status = 'open' AND created_at <= $2
"""
_LIST_QUESTIONS = """
    SELECT q.* FROM public.memory_questions AS q
    JOIN public.memory_items AS m ON (m.owner_id, m.owner_kind, m.id) =
      (q.owner_id, q.owner_kind, q.existing_memory_id)
    JOIN public.episodes AS e ON (e.owner_id, e.owner_kind, e.id) =
      (q.owner_id, q.owner_kind, q.episode_id)
    WHERE q.owner_id = $1 AND q.status = 'open' AND e.status = 'active'
      AND m.status = 'active' AND m.version::text = q.proposal->>'target_version'
      AND ($3::uuid[] IS NULL OR q.message_id = ANY($3::uuid[]))
      AND ($4::uuid IS NULL OR q.id=$4)
    ORDER BY q.created_at DESC, q.id DESC LIMIT $2
"""
_LOCK_QUESTIONS = "SELECT pg_catalog.pg_advisory_xact_lock(319039, pg_catalog.hashtext($1::text))"
_QUESTIONS_TODAY = """
    SELECT pg_catalog.count(*) FROM public.memory_questions WHERE owner_id = $1
      AND created_at >= $2 AND created_at < $3 AND message_id IS NOT NULL
"""
_IMPORTANCE = {None: 0.5, 1: 0.2, 2: 0.5, 3: IMPORTANT}
_DECISION = TypeAdapter(WriteDecision)
_QUESTION_REASON = "Changing this confirmed memory requires your decision."
_QUESTION_LIFETIME = timedelta(days=14)


def _matches_job(ctx: TenantContext, job: Job, episode_id: UUID) -> bool:
    return (
        job.kind == WRITE_MEMORY
        and job.owner_id == ctx.user_id
        and job.payload.get("episode_id") == str(episode_id)
    )


def _decision(raw: object) -> WriteDecision:
    return _DECISION.validate_json(raw if isinstance(raw, str) else json.dumps(raw))


def _object(raw: object) -> JsonObject:
    return cast(JsonObject, json.loads(raw) if isinstance(raw, str) else raw)


def _statement_at(decision: WriteDecision, evidence: tuple[EpisodeEvidence, ...]) -> datetime:
    proposal = decision.proposal
    if proposal.quoted_id is not None:
        return next(row.at for row in evidence if row.message_id == proposal.quoted_id)
    return max(row.at for row in evidence if row.message_id in proposal.evidence_ids)


def _source(ctx: TenantContext, episode: Episode, user: bool) -> JsonObject:
    return (
        origin("user", f"user:{ctx.user_id}")
        if user
        else origin("provider", f"episode:{episode.id}")
    )


@dataclass(frozen=True, slots=True)
class _UndoStep:
    id: UUID
    episode_id: UUID | None
    expected: MemoryItem
    before: MemoryItem | None
    replacement: MemoryItem | None


class PostgresMemoryWriterStore:
    def __init__(
        self,
        database: Database,
        events: PostgresEventLog,
        ids: IdSource,
        *,
        embedding_model: str | None = None,
    ) -> None:
        self._database = database
        self._events = events
        self._ids = ids
        self._memory = PostgresMemoryStore(database, events, embedding_model=embedding_model)
        self._conversations = PostgresConversationStore(database, events)

    @tenant_query
    async def finish(self, ctx: TenantContext, batch: WriterCommit, now: datetime) -> bool:
        job, episode = batch.job, batch.episode
        if not _matches_job(ctx, job, episode.id) or (
            episode.owner.kind != "user" or episode.owner.id != ctx.user_id
        ):
            return False
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            policy = await policy_for_work(conn, ctx.user_id)
            if not await conn.fetchval(_SETTLE, job.id, job.attempts, episode.id, now, None):
                return False
            if not policy.automatic_extraction or not batch.decisions or not episode.message_ids:
                return True
            live = await self._live_evidence(conn, ctx, episode)
            if live is None or live[1] != batch.evidence:
                return True
            if any(decision.disposition == "ask" for decision in batch.decisions):
                await conn.fetchval(_LOCK_QUESTIONS, str(ctx.user_id))
            targets = {
                decision.proposal.target_id
                for decision in batch.decisions
                if decision.proposal.target_id is not None
            }
            if targets:
                await conn.fetch(_LOCK_TARGETS, ctx.user_id, list(targets))
            for decision in batch.decisions:
                await self._apply(ctx, unit, conn, episode, decision, batch.evidence, live[0], now)
        return True

    @tenant_query
    async def read_elsewhere(self, ctx: TenantContext, episode: Episode) -> frozenset[UUID]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _READ_ELSEWHERE, ctx.user_id, episode.id, list(episode.message_ids)
            )
        return frozenset(row["id"] for row in rows)

    @tenant_query
    async def postpone(
        self, ctx: TenantContext, job: Job, episode_id: UUID, now: datetime, run_after: datetime
    ) -> bool:
        if not _matches_job(ctx, job, episode_id):
            return False
        async with self._database.tenant_transaction(ctx) as conn:
            return bool(
                await conn.fetchval(_SETTLE, job.id, job.attempts, episode_id, now, run_after)
            )

    @tenant_query
    async def questions(
        self,
        ctx: TenantContext,
        now: datetime,
        limit: int = 30,
        *,
        message_ids: tuple[UUID, ...] | None = None,
        question_id: UUID | None = None,
    ) -> tuple[MemoryQuestion, ...]:
        async with self._database.tenant_transaction(ctx) as conn:
            await conn.execute(_EXPIRE_QUESTIONS, ctx.user_id, now - _QUESTION_LIFETIME)
            rows = await conn.fetch(_LIST_QUESTIONS, ctx.user_id, limit, message_ids, question_id)
        result = []
        for row in rows:
            proposal = _decision(row["proposal"]).proposal
            result.append(
                MemoryQuestion(
                    row["id"],
                    row["existing_memory_id"],
                    row["episode_id"],
                    row["reason"],
                    row["original_text"],
                    proposal.text,
                    proposal.action,
                    row["message_id"],
                    row["created_at"],
                )
            )
        return tuple(result)

    @tenant_query
    async def lineage(
        self, ctx: TenantContext, memory_id: UUID, limit: int = 50
    ) -> tuple[LineageEntry, ...]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LIST_LINEAGE, memory_id, limit)
        return tuple(
            LineageEntry(
                row["id"],
                row["memory_id"],
                row["op"],
                None if row["before"] is None else _object(row["before"]),
                _object(row["after"]),
                _object(row["actor"]),
                row["episode_id"],
                cast(list[JsonObject], row["evidence"]),
                row["undone_by"],
                row["created_at"],
            )
            for row in rows
        )

    @tenant_query
    async def written_in(
        self, ctx: TenantContext, conversation_id: UUID, limit: int = 100
    ) -> tuple[WrittenMemory, ...]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_WRITTEN_IN, ctx.user_id, conversation_id, limit)
        return tuple(
            WrittenMemory(
                row["id"],
                row["memory_id"],
                row["op"],
                # One line in the chat for everything learned from the same source.
                str(row["episode_id"] or row["ref"] or row["id"]),
                row["bot_id"],
                row["by_bot_id"],
                row["scope_id"] == f"user:{ctx.user_id}",
                row["kind"],
                "tentative"
                if content_trust(row["trust"], _object(row["provenance"]), reader=ctx.user_id)
                == "untrusted"
                else row["tier"],
                round(row["importance"], 3),  # single precision in the database
                row["status"],
                row["undone"],
                row["created_at"],
            )
            for row in rows
        )

    @tenant_query
    async def undo(
        self,
        ctx: TenantContext,
        lineage_id: UUID,
        now: datetime,
        *,
        target: UndoTarget = "change",
        work: UnitOfWork | None = None,
        require_pending: bool = False,
    ) -> AnswerResult:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            # Restoring a historical snapshot must not republish group content
            # outside the current sharing policy.
            rows = await conn.fetch(_LOCK_LINEAGES[target], ctx.user_id, lineage_id)
            if not rows:
                return "not_found"
            if any(line["op"] == "undo" for line in rows):
                return "conflict"
            steps = []
            touched: dict[UUID, MemoryItem] = {}
            for line in rows:
                if line["undone_by"] is not None:
                    if require_pending:
                        return "conflict"
                    continue
                expected = load_snapshot(line["after"])
                before = line["before"]
                extra = _object(line["after"]).get("replacement")
                replacement = load_snapshot(extra) if extra is not None else None
                steps.append(
                    _UndoStep(
                        line["id"],
                        line["episode_id"],
                        expected,
                        None if before is None else load_snapshot(before),
                        replacement,
                    )
                )
                touched[expected.id] = expected
                if replacement is not None:
                    touched[replacement.id] = replacement
            current: dict[UUID, MemoryItem] = {}
            for version in sorted(touched.values(), key=lambda item: item.id):
                locked = await conn.fetchrow(_LOCK_MEMORY, version.id, ctx.user_id)
                if locked is None:
                    return "conflict"
                item = _item(locked)
                # Per-change/episode undo must not discard other archives' evidence.
                if item.provenance.get("kind") == "import" and await conn.fetchval(
                    """SELECT EXISTS (SELECT 1 FROM public.import_memory_sources
                       WHERE owner_id=$1 AND memory_id=$2 AND job_id::text<>$3)""",
                    item.owner.id,
                    item.id,
                    item.provenance.get("import_job_id"),
                ):
                    return "conflict"
                current[item.id] = item
            expected_states = current.copy()
            # Validate the whole revision chain before writing. Restores increase the
            # stored version, while the snapshots retain the original version numbers.
            for step in steps:
                if not self._matches_revision(expected_states[step.expected.id], step.expected):
                    return "conflict"
                active = expected_states[step.expected.id]
                # Undo is a content operation, never a permission editor. In particular
                # an old snapshot must not reopen a memory or revive a withdrawn node.
                if active.kind == "knowledge" or (
                    step.before is not None
                    and (
                        step.before.kind == "knowledge"
                        or step.before.readers != active.readers
                        or step.before.sensitivity != active.sensitivity
                    )
                ):
                    return "conflict"
                expected_states[step.expected.id] = step.before or tombstone(step.expected)
                if step.replacement is not None:
                    if not self._matches_revision(
                        expected_states[step.replacement.id], step.replacement
                    ):
                        return "conflict"
                    expected_states[step.replacement.id] = tombstone(step.replacement)
            for step in steps:
                previous = current[step.expected.id]
                restored = await self._restore(
                    ctx, unit, conn, previous, step.before or tombstone(previous), now
                )
                current[previous.id] = restored
                extra_previous = None if step.replacement is None else current[step.replacement.id]
                removed = None
                if extra_previous is not None:
                    removed = await self._restore(
                        ctx, unit, conn, extra_previous, tombstone(extra_previous), now
                    )
                    current[removed.id] = removed
                undo_id = self._ids()
                actor: JsonObject = {
                    "kind": "user",
                    "user_id": str(ctx.user_id),
                    "undoes": str(step.id),
                }
                if step.episode_id is not None:
                    actor["episode_id"] = str(step.episode_id)
                await append_lineage(
                    conn,
                    undo_id,
                    restored,
                    "undo",
                    snapshot(previous, extra_previous),
                    snapshot(restored, removed),
                    actor,
                    now,
                    episode_id=await self._available_episode(conn, restored.owner, step.episode_id),
                )
                await record_access(
                    conn,
                    ctx,
                    now,
                    "forget" if restored.status == "deleted" else "edit",
                    (restored.id,),
                    scope=restored.scope_id,
                    owner=restored.owner,
                )
                if removed is not None:
                    await record_access(
                        conn,
                        ctx,
                        now,
                        "forget",
                        (removed.id,),
                        scope=removed.scope_id,
                        owner=removed.owner,
                    )
                await conn.execute(
                    _UNDO_LINEAGE, previous.owner.id, previous.owner.kind, step.id, undo_id
                )
            await acknowledge_memory_undo(conn, ctx, [step.id for step in steps], now)
        return "accepted"

    @staticmethod
    def _matches_revision(actual: MemoryItem, expected: MemoryItem) -> bool:
        return (
            actual.owner == expected.owner
            and actual.scope_id == expected.scope_id
            and actual.version == expected.version
            and actual.status == expected.status
        )

    async def _restore(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        conn: Connection,
        current: MemoryItem,
        target: MemoryItem,
        now: datetime,
    ) -> MemoryItem:
        available = await self._available_episode(conn, target.owner, target.episode_id)
        # Pre-0084 snapshots do not carry a classification. Recheck restored
        # text with today's rules before exposing it to another reader.
        if classify(target.content, target.summary) == "sensitive":
            target = replace(target, sensitivity="sensitive")
        target = replace(target, episode_id=available)
        renewed = target.content != current.content or target.status == "deleted"
        if renewed:
            await conn.execute(_DROP_EMBEDDINGS, current.id)
        item = await self._memory._save(conn, current, target, now)
        event = "memory.retracted" if item.status == "deleted" else "memory.updated"
        await self._events.append(ctx, memory_event(ctx, item, event), uow=unit)
        if item.status == "active" and renewed:
            await self._memory._embed_after_write(ctx, item, now, unit)
        return item

    @staticmethod
    async def _available_episode(
        conn: Connection, owner: Owner, episode_id: UUID | None
    ) -> UUID | None:
        # Evidence invalidation updates related lineage and memory rows after locking the episode.
        # Since undo already holds those rows, leave an episode being withdrawn unattached.
        if episode_id is None:
            return None
        return cast(
            UUID | None, await conn.fetchval(_AVAILABLE_EPISODE, episode_id, owner.id, owner.kind)
        )

    @tenant_query
    async def answer(
        self,
        ctx: TenantContext,
        question_id: UUID,
        answer: MemoryAnswer,
        now: datetime,
        *,
        message_id: UUID | None = None,
    ) -> AnswerResult:
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            first = await conn.fetchrow(_GET_QUESTION, ctx.user_id, question_id)
            if first is None or (message_id is not None and first["message_id"] != message_id):
                return "not_found"
            episode = None
            live = None
            if answer != "keep_old" and first["episode_id"] is not None:
                row = await conn.fetchrow(_GET_EPISODE, first["episode_id"], False)
                if row is not None:
                    episode = _episode(row)
                    live = await self._live_evidence(conn, ctx, episode)
            await conn.execute(_EXPIRE_QUESTIONS, ctx.user_id, now - _QUESTION_LIFETIME)
            question = await conn.fetchrow(_LOCK_QUESTION, ctx.user_id, question_id)
            if question is None or (
                message_id is not None and question["message_id"] != message_id
            ):
                return "not_found"
            if message_id is not None:
                choice = await conn.fetchrow(
                    _LOCK_CHOICE, ctx.user_id, message_id, question_id, answer
                )
                if choice is None or choice["answered"] not in (None, answer):
                    return "conflict"
            if question["status"] == "answered":
                return "accepted" if question["answer"] == answer else "conflict"
            if question["status"] != "open":
                return "conflict"
            replacement_id = None
            if answer != "keep_old":
                if live is None or episode is None or episode.id != question["episode_id"]:
                    return "conflict"
                approved = await self._approve(
                    ctx,
                    unit,
                    conn,
                    question["existing_memory_id"],
                    episode,
                    _decision(question["proposal"]),
                    answer,
                    live[1],
                    now,
                )
                if approved is None:
                    return "conflict"
                replacement_id = approved.id
            await conn.execute(
                _ANSWER_QUESTION, ctx.user_id, question_id, answer, now, replacement_id
            )
            if question["message_id"] is not None:
                await schedule_notice(self._database, unit, now, "memory", question_id, closed=True)
                marked = await self._conversations.mark_answered(
                    ctx, question["message_id"], answer, work=unit
                )
                if message_id is not None and not marked:
                    raise RuntimeError("Locked memory choice changed during confirmation")
        return "accepted"

    async def _live_evidence(
        self, conn: Connection, ctx: TenantContext, episode: Episode
    ) -> tuple[UUID, tuple[EpisodeEvidence, ...]] | None:
        if (
            not episode.message_ids
            or episode.owner.kind != "user"
            or episode.owner.id != ctx.user_id
        ):
            return None
        # Edits lock the conversation before changing messages and removing episodes.
        conversation_id = await conn.fetchval(_CONVERSATION, ctx.user_id, episode.message_ids[0])
        if conversation_id is None:
            return None
        rows = await conn.fetch(_EVIDENCE, ctx.user_id, list(episode.message_ids), conversation_id)
        if (
            len(rows) != len(episode.message_ids)
            or not await conn.fetchval(
                _EPISODE,
                ctx.user_id,
                episode.id,
                episode.scope_id,
                list(episode.message_ids),
                episode.updated_at,
            )
            or not await conn.fetchval(_ACTIVE_SCOPE, episode.scope_id)
        ):
            return None
        return conversation_id, tuple(_evidence(row, ctx.user_id) for row in rows)

    async def _approve(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        conn: Connection,
        target_id: UUID,
        episode: Episode,
        decision: WriteDecision,
        answer: MemoryAnswer,
        evidence: tuple[EpisodeEvidence, ...],
        now: datetime,
    ) -> MemoryItem | None:
        try:
            target = await self._memory._writable(conn, ctx, target_id)
        except (MemoryNotFound, MemoryForbidden):
            return None
        proposal = decision.proposal
        if (
            target.owner != episode.owner
            or decision.scope_id not in writable_scopes(episode, evidence)
            or target.scope_id != decision.scope_id
            or target.version != decision.target_version
            or target.status != "active"
            or target.kind == "knowledge"
            or target.readers is not None
            or target.sensitivity == "sensitive"
            or proposal.target_id != target.id
            or not set(proposal.evidence_ids) <= {row.message_id for row in evidence}
        ):
            return None
        confirmed = replace(decision, disposition="commit", tier="confirmed", trust="trusted")
        if answer == "keep_both":
            if proposal.text is None:
                return None
            added = replace(
                confirmed, proposal=proposal.model_copy(update={"action": "add", "target_id": None})
            )
            item = await self._add(ctx, unit, episode, added, now, now, user=True)
            await self._record(
                ctx, unit, conn, episode, added, evidence, None, item, None, now, user=True
            )
            return item
        return await self._change(
            ctx, unit, conn, episode, target, confirmed, evidence, now, user=True
        )

    async def _apply(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        conn: Connection,
        episode: Episode,
        decision: WriteDecision,
        evidence: tuple[EpisodeEvidence, ...],
        conversation_id: UUID,
        now: datetime,
    ) -> None:
        action = decision.proposal.action
        target_id = decision.proposal.target_id
        if decision.scope_id != episode.scope_id and (
            decision.scope_id not in writable_scopes(episode, evidence)
            or not await conn.fetchval(_ACTIVE_SCOPE, decision.scope_id)
        ):
            return
        if action == "add":
            item = await self._add(
                ctx, unit, episode, decision, _statement_at(decision, evidence), now
            )
            await self._record(ctx, unit, conn, episode, decision, evidence, None, item, None, now)
            return
        if target_id is None:
            return
        try:
            current = await self._memory._writable(conn, ctx, target_id)
        except (MemoryNotFound, MemoryForbidden):
            return
        if (
            current.owner != episode.owner
            or current.scope_id != decision.scope_id
            or current.version != decision.target_version
            or current.status != "active"
            or current.kind == "knowledge"
            or current.readers is not None
            or current.sensitivity == "sensitive"
        ):
            return
        if decision.disposition == "ask":
            await self._ask(ctx, unit, conn, episode, current, decision, conversation_id, now)
            return
        await self._change(ctx, unit, conn, episode, current, decision, evidence, now)

    async def _add(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        episode: Episode,
        decision: WriteDecision,
        statement_at: datetime,
        now: datetime,
        *,
        user: bool = False,
    ) -> MemoryItem:
        proposal = decision.proposal
        assert proposal.text is not None
        return await self._memory.remember(
            ctx,
            MemoryDraft(
                self._ids(),
                decision.scope_id,
                decision.kind,
                proposal.text.strip(),
                trust=decision.trust,
                provenance=_source(ctx, episode, user),
                importance=_IMPORTANCE[proposal.importance],
                confidence=proposal.confidence,
                valid_until=proposal.valid_until,
                tier=decision.tier,
                episode_id=episode.id,
                statement_at=statement_at,
            ),
            now,
            work=unit,
        )

    async def _change(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        conn: Connection,
        episode: Episode,
        current: MemoryItem,
        decision: WriteDecision,
        evidence: tuple[EpisodeEvidence, ...],
        now: datetime,
        *,
        user: bool = False,
    ) -> MemoryItem:
        proposal = decision.proposal
        replacement = None
        match proposal.action:
            case "supersede":
                statement_at = now if user else _statement_at(decision, evidence)
                replacement = await self._add(
                    ctx, unit, episode, decision, statement_at, now, user=user
                )
                changed = replace(current, status="superseded", superseded_by=replacement.id)
            case "update":
                assert proposal.text is not None
                changed = replace(
                    current,
                    content=proposal.text.strip(),
                    summary=None,
                    sensitivity="sensitive"
                    if classify(proposal.text) == "sensitive"
                    else current.sensitivity,
                    tier=decision.tier,
                    trust=decision.trust,
                    provenance=_source(ctx, episode, user),
                    importance=max(current.importance, _IMPORTANCE[proposal.importance]),
                    confidence=proposal.confidence,
                    episode_id=episode.id,
                    valid_until=proposal.valid_until or current.valid_until,
                    statement_at=now if user else _statement_at(decision, evidence),
                )
            case "expire":
                changed = replace(current, status="expired", valid_until=now)
            case "reinforce":
                changed = current
            case _:
                raise ValueError("Expected an existing memory operation")
        if current.content != changed.content:
            await conn.execute(_DROP_EMBEDDINGS, current.id)
        item = await self._memory._save(conn, current, changed, now)
        if current.content != changed.content:
            await self._memory._embed_after_write(ctx, item, now, unit)
        await self._record(
            ctx, unit, conn, episode, decision, evidence, current, item, replacement, now, user=user
        )
        return replacement or item

    async def _record(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        conn: Connection,
        episode: Episode,
        decision: WriteDecision,
        evidence: tuple[EpisodeEvidence, ...],
        before: MemoryItem | None,
        item: MemoryItem,
        replacement: MemoryItem | None,
        now: datetime,
        *,
        user: bool = False,
    ) -> None:
        action = decision.proposal.action
        lineage_id = self._ids()
        await record_access(
            conn,
            ctx,
            now,
            "write" if before is None else "edit",
            (item.id,) if replacement is None else (item.id, replacement.id),
            scope=item.scope_id,
            owner=item.owner,
            system=not user and item.owner.kind == "user",
        )
        refs = frozenset(decision.proposal.evidence_ids)
        citations: tuple[JsonObject, ...] = tuple(
            {"message_id": str(row.message_id), "at": row.at.isoformat(), "trust": row.trust}
            for row in evidence
            if row.message_id in refs
        )
        await append_lineage(
            conn,
            lineage_id,
            item,
            action,
            None if before is None else snapshot(before),
            snapshot(item, replacement),
            {
                "kind": "user" if user else "writer",
                "user_id": str(ctx.user_id),
                "episode_id": str(episode.id),
            },
            now,
            episode_id=episode.id,
            evidence=citations,
        )
        await record_action(
            self._database,
            conn,
            ctx,
            f"memory.{action}",
            item.id,
            item.scope_id,
            now,
            owner=item.owner.id,
            before=before.version if before else 0,
            after=item.version,
            inverse={"lineage_id": str(lineage_id)},
            actor="user" if user else "writer",
        )
        event: JsonObject = {
            "user_id": str(ctx.user_id),
            "memory_id": str(item.id),
            "lineage_id": str(lineage_id),
            "episode_id": str(episode.id),
            "action": action,
        }
        if replacement is not None:
            event["replacement_id"] = str(replacement.id)
        actor = (
            EventActor("user", ctx.user_id, "session")
            if user
            else EventActor("system", None, "internal")
        )
        await self._events.append(
            ctx,
            EventDraft(
                item.owner,
                actor,
                "memory.written",
                event,
                scope_id=item.scope_id,
                trust=decision.trust,
                provenance=_source(ctx, episode, user),
            ),
            uow=unit,
        )

    async def _ask(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        conn: Connection,
        episode: Episode,
        current: MemoryItem,
        decision: WriteDecision,
        conversation_id: UUID,
        now: datetime,
    ) -> None:
        question_id = self._ids()
        message_id = None
        day = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        if await conn.fetchval(_QUESTIONS_TODAY, ctx.user_id, day, day + timedelta(days=1)) < 3:
            message_id = await self._post_question(
                ctx,
                unit,
                question_id,
                conversation_id,
                decision,
                now,
            )
        await conn.execute(
            _QUESTION,
            ctx.user_id,
            question_id,
            current.id,
            episode.id,
            _QUESTION_REASON,
            current.content,
            _DECISION.dump_python(decision, mode="json"),
            message_id,
            now,
        )
        if message_id is not None:
            await schedule_notice(self._database, unit, now, "memory", question_id)
            await schedule_notice(
                self._database,
                unit,
                now,
                "memory",
                question_id,
                closed=True,
                run_after=now + _QUESTION_LIFETIME,
            )

    async def _post_question(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        question_id: UUID,
        conversation_id: UUID,
        decision: WriteDecision,
        now: datetime,
    ) -> UUID | None:
        proposal = decision.proposal
        options = [
            {"id": "use_new", "label": "Use the new version"},
            {"id": "keep_old", "label": "Keep the existing version"},
        ]
        if proposal.action != "expire":
            options.append({"id": "keep_both", "label": "Keep both"})
        content, text = validate_content(
            [
                {
                    "type": "choice",
                    "question_id": str(question_id),
                    "prompt": _QUESTION_REASON,
                    "options": options,
                }
            ]
        )
        try:
            posted = await self._conversations.post(
                ctx,
                MessageDraft(
                    self._ids(),
                    conversation_id,
                    "system",
                    None,
                    "system",
                    content,
                    text,
                    provenance={"memory_question": str(question_id)},
                    trust="internal",
                ),
                now,
                work=unit,
            )
        except ConversationNotFound:
            return None
        return posted.id
