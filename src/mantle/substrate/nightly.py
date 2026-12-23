"""PostgreSQL implementation of per-owner, page-atomic memory maintenance."""

from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext

from .actions import record_maintenance
from .database import Database, DatabaseUnitOfWork
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .jobs import PostgresJobQueue
from .memory import _item
from .memory_access_record import record_access
from .memory_lineage import snapshot
from .memory_policy import policy_for_work
from .memory_writer import _EXPIRE_QUESTIONS
from .nightly_protocol import (
    PAGE,
    Decide,
    Night,
    Signals,
    archive_episode,
    observation_decay,
    transition,
)
from .protocol import Owner
from .registry import tenant_query
from .tasks_protocol import MACHINE_PROMPTS

_BEGIN = """
    INSERT INTO public.memory_nights (owner_kind,owner_id,local_day,started_at,phase)
    VALUES ('user',$1,$2,$3,'items')
    ON CONFLICT (owner_id,owner_kind) DO NOTHING
"""
_LOCK = """
    SELECT local_day,started_at,phase,after_id,totals FROM public.memory_nights
      WHERE owner_kind='user' AND owner_id=$1 FOR UPDATE
"""
_COMMIT = """
    UPDATE public.memory_nights SET local_day=$2,started_at=$3,phase=$4,after_id=$5,totals=$6
      WHERE owner_kind='user' AND owner_id=$1
"""
_ITEMS = """
    SELECT m.*, EXISTS(
      SELECT 1 FROM public.memory_questions q WHERE q.owner_id=m.owner_id
        AND q.existing_memory_id=m.id AND q.status='open' AND q.created_at > $4
    ) AS pending, EXISTS(
      SELECT 1 FROM public.memory_embeddings v WHERE v.owner_id=m.owner_id
        AND v.memory_id=m.id AND v.model=$5
    ) AS embedded, (
      SELECT original.op FROM public.memory_lineage reversal
      JOIN public.memory_lineage original ON original.undone_by=reversal.id
        AND original.owner_id=reversal.owner_id AND original.owner_kind=reversal.owner_kind
        AND original.memory_id=reversal.memory_id
      WHERE reversal.owner_id=m.owner_id AND reversal.memory_id=m.id
        AND reversal.op='undo' AND reversal.after->>'version'=m.version::text
        AND original.actor->>'kind'='maintenance' LIMIT 1
    ) AS reverted, m.status='active' AND m.tier='confirmed' AND m.provenance->>'kind'='provider'
      AND COALESCE((
        -- Every message the writer relied on, for the change that produced this text.
        -- One the user wrote, or one that can no longer be read, keeps the confirmation.
        SELECT bool_or(machine) AND bool_and(machine OR role IS NOT DISTINCT FROM 'assistant')
        FROM (
          SELECT msg.role::text AS role, COALESCE(t.created_by->>'message_id'=msg.id::text
            AND t.created_by->>'source'=ANY($6::text[]),false) AS machine
          FROM public.memory_lineage l
          CROSS JOIN LATERAL jsonb_array_elements(l.evidence) cited
          LEFT JOIN public.messages msg ON msg.owner_id=l.owner_id AND msg.owner_kind=l.owner_kind
            AND msg.id=(cited->>'message_id')::uuid AND msg.status='complete'
          LEFT JOIN public.tasks t ON t.owner_id=msg.owner_id AND t.owner_kind=msg.owner_kind
            AND t.id=msg.task_id
          WHERE l.owner_id=m.owner_id AND l.owner_kind=m.owner_kind AND l.undone_by IS NULL
            AND l.actor->>'kind'='writer' AND (l.memory_id=m.id OR (l.episode_id=m.episode_id
              AND l.after->'replacement'->>'id'=m.id::text))
        ) support
      ),false) AS machine_confirmed
    FROM public.memory_items m
    WHERE m.owner_kind='user' AND m.owner_id=$1 AND ($2::uuid IS NULL OR m.id>$2)
      AND m.kind <> 'knowledge'
    ORDER BY m.id LIMIT $3 FOR UPDATE OF m
"""
# Only independent episodes supporting the current assertion count. The same
# episode can be reinforced multiple times and an undone statement must not vote.
_EVIDENCE = """
    SELECT l.memory_id,count(DISTINCT l.episode_id) AS episodes
    FROM public.memory_lineage l JOIN public.memory_items m
      ON (m.owner_id,m.owner_kind,m.id)=(l.owner_id,l.owner_kind,l.memory_id)
    WHERE l.owner_id=$1 AND l.owner_kind='user' AND l.memory_id=ANY($2::uuid[])
      AND l.episode_id IS NOT NULL AND l.undone_by IS NULL AND l.op IN ('add','reinforce','update')
      AND l.after->>'content'=m.content AND l.after->>'kind'=m.kind
    GROUP BY l.memory_id
"""
# A stable lower ID is always the survivor. Restrict by scope, kind, tier,
# trust and validity before merging. Never absorb a reversible import.
_NEIGHBOURS = """
    SELECT a.memory_id AS source, peer.id AS target
    FROM public.memory_embeddings a JOIN public.memory_items m
      ON (m.id,m.owner_kind,m.owner_id)=(a.memory_id,a.owner_kind,a.owner_id)
    CROSS JOIN LATERAL (
      SELECT * FROM (SELECT k.id,v.embedding::public.vector(1024) OPERATOR(public.<=>) a.embedding AS distance
        FROM public.memory_embeddings v CROSS JOIN LATERAL (
          SELECT k.id FROM public.memory_items k WHERE k.id=v.memory_id
            AND k.owner_id=$1 AND k.owner_kind='user'
            AND k.id<m.id AND k.scope_id=m.scope_id AND k.status='active'
            AND k.kind=m.kind AND k.tier=m.tier AND k.trust=m.trust
            AND k.sensitivity=m.sensitivity AND k.readers IS NOT DISTINCT FROM m.readers
            AND k.authority_bot_id IS NOT DISTINCT FROM m.authority_bot_id
            AND k.valid_until IS NOT DISTINCT FROM m.valid_until AND k.feedback>=0
            AND NOT k.provenance ? 'import_job_id'
            AND NOT EXISTS (SELECT 1 FROM public.memory_questions q
               WHERE q.owner_id=$1 AND q.existing_memory_id=k.id AND q.status='open')
          FOR SHARE OF k
        ) k
        WHERE a.dim=1024 AND v.dim=1024 AND v.owner_id=$1 AND v.owner_kind='user' AND v.model=$3
        ORDER BY distance LIMIT 1) AS closest
      UNION ALL
      SELECT * FROM (SELECT k.id,CASE WHEN v.dim=a.dim THEN v.embedding OPERATOR(public.<=>) a.embedding END AS distance
        FROM public.memory_embeddings v JOIN public.memory_items k ON k.id=v.memory_id
        WHERE a.dim<>1024 AND v.dim=a.dim AND v.owner_id=$1 AND v.owner_kind='user' AND v.model=$3
        AND k.owner_id=$1 AND k.owner_kind='user'
        AND k.id<m.id AND k.scope_id=m.scope_id AND k.status='active'
        AND k.kind=m.kind AND k.tier=m.tier AND k.trust=m.trust
            AND k.sensitivity=m.sensitivity AND k.readers IS NOT DISTINCT FROM m.readers
        AND k.authority_bot_id IS NOT DISTINCT FROM m.authority_bot_id
        AND k.valid_until IS NOT DISTINCT FROM m.valid_until AND k.feedback>=0
        AND NOT k.provenance ? 'import_job_id'
        AND NOT EXISTS (SELECT 1 FROM public.memory_questions q
           WHERE q.owner_id=$1 AND q.existing_memory_id=k.id AND q.status='open')
        ORDER BY distance, k.id LIMIT 1 FOR SHARE OF k) AS closest
    ) peer
    WHERE a.owner_id=$1 AND a.owner_kind='user' AND a.memory_id=ANY($2::uuid[])
      AND peer.distance<0.08 AND a.model=$3 AND m.status='active' AND m.tier IN ('observed','tentative')
      AND m.feedback>=0 AND NOT m.provenance ? 'import_job_id'
      AND NOT EXISTS (SELECT 1 FROM public.memory_items dependent
          WHERE dependent.owner_id=$1 AND dependent.superseded_by=m.id)
"""
# The source page is locked. Pipeline both the edit and its undo record without
# rewriting the body (which would also re-index every unchanged search term).
_APPLY = """
    WITH edited AS (
        UPDATE public.memory_items SET status=$3,tier=$4,importance=$5,superseded_by=$6,
          nightly_demoted=nightly_demoted OR ($7::text='demote' AND tier=$4),
          version=version+1,updated_at=$8
        WHERE owner_id=$1 AND owner_kind='user' AND id=$2
        RETURNING owner_kind,owner_id,id,episode_id
    )
    INSERT INTO public.memory_lineage
      (owner_kind,owner_id,id,memory_id,op,before,after,actor,episode_id,evidence,created_at)
    SELECT owner_kind,owner_id,$9,id,$7,$10::jsonb,$11::jsonb,'{"kind":"maintenance"}'::jsonb,
      CASE WHEN $7='supersede' THEN episode_id END,
      CASE WHEN $7='supersede' THEN COALESCE((
        SELECT l.evidence FROM public.memory_lineage l
        WHERE l.owner_id=$1 AND l.owner_kind='user' AND l.memory_id=$2 AND l.undone_by IS NULL
          AND l.episode_id=edited.episode_id AND l.op IN ('add','reinforce','update')
          AND l.after->>'content'=$10::jsonb->>'content' AND l.after->>'kind'=$10::jsonb->>'kind'
        ORDER BY l.created_at DESC,l.id DESC LIMIT 1
      ),'[]'::jsonb) ELSE '[]'::jsonb END,$8
    FROM edited
"""
_PURGE = """
    DELETE FROM public.memory_items
    WHERE owner_id=$1 AND owner_kind='user' AND id=ANY($2::uuid[]) AND status='deleted'
      AND updated_at <= $3 AND updated_at <= statement_timestamp()-interval '30 days'
    RETURNING id
"""
_PURGE_ONLY = """
    WITH due AS (
      SELECT id FROM public.memory_items
      WHERE owner_id=$1 AND owner_kind='user' AND status='deleted' AND content='[deleted]'
        AND updated_at <= $2 AND updated_at <= statement_timestamp()-interval '30 days'
      ORDER BY id LIMIT $3 FOR UPDATE
    )
    DELETE FROM public.memory_items m USING due
    WHERE m.owner_id=$1 AND m.owner_kind='user' AND m.id=due.id
    RETURNING m.id
"""
_EPISODES = """
    SELECT e.id,e.status,e.created_at,e.last_used_at,EXISTS(
      SELECT 1 FROM public.episode_embeddings v WHERE v.owner_id=e.owner_id
        AND v.episode_id=e.id AND v.model=$4
    ) AS embedded
    FROM public.episodes e
    WHERE e.owner_kind='user' AND e.owner_id=$1 AND ($2::uuid IS NULL OR e.id>$2)
    ORDER BY e.id LIMIT $3 FOR UPDATE OF e
"""
_ARCHIVE = """
    UPDATE public.episodes SET status='archived',updated_at=$3
    WHERE owner_id=$1 AND owner_kind='user' AND id=ANY($2::uuid[]) AND status='active'
"""


class PostgresNightStore:
    def __init__(self, database: Database, events: PostgresEventLog, ids: IdSource):
        self.db = database
        self.events = events
        self.ids = ids
        self.queue = PostgresJobQueue(database)

    @tenant_query
    async def expire_questions(self, ctx: TenantContext, night: Night, now: datetime) -> int:
        night.check(ctx)
        async with self.db.tenant_transaction(ctx) as conn:
            result = await conn.execute(_EXPIRE_QUESTIONS, ctx.user_id, now - timedelta(days=14))
            return int(result.split()[-1])

    @tenant_query
    async def step(
        self, ctx: TenantContext, night: Night, now: datetime, decide: Decide, model: str | None
    ) -> bool:
        night.check(ctx)
        async with self.db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self.db, ctx)
            policy = await policy_for_work(conn, ctx.user_id)
            if night.hour != policy.maintenance_hour:
                return True
            if night.hour is None:
                # Turning off automatic editing leaves the existing forget-retention rule active.
                purged = await conn.fetch(_PURGE_ONLY, ctx.user_id, now - timedelta(days=30), PAGE)
                if purged:
                    await record_access(
                        conn, ctx, now, "forget", tuple(r["id"] for r in purged), system=True
                    )
                return len(purged) < PAGE
            await conn.execute(_BEGIN, ctx.user_id, night.day, now)
            row = await conn.fetchrow(_LOCK, ctx.user_id)
            assert row
            if row["local_day"] > night.day or (
                row["local_day"] == night.day and row["phase"] == "done"
            ):
                return True
            same = row["local_day"] == night.day
            phase = row["phase"] if same else "items"
            after = row["after_id"] if same else None
            cutoff = row["started_at"] if same else now
            totals: Counter[str] = Counter(row["totals"] if same else {})
            if phase == "items":
                after = await self._items(
                    ctx,
                    unit,
                    night,
                    after,
                    cutoff,
                    now,
                    decide,
                    model,
                    totals,
                    policy.decay_observations,
                )
                if after is None:
                    phase = "episodes"
            else:
                after = await self._episodes(ctx, unit, night, after, cutoff, now, model, totals)
                if after is None:
                    phase = "done"
                    await self.events.append(
                        ctx,
                        EventDraft(
                            Owner.user(ctx.user_id),
                            EventActor("system", None, "internal"),
                            "memory.maintained",
                            {**totals, "day": night.day.isoformat()},
                        ),
                        uow=unit,
                    )
            await conn.execute(_COMMIT, ctx.user_id, night.day, cutoff, phase, after, dict(totals))
            return phase == "done"

    async def _items(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        night: Night,
        after: UUID | None,
        cutoff: datetime,
        now: datetime,
        decide: Decide,
        model: str | None,
        totals: Counter[str],
        decay_observations: bool,
    ) -> UUID | None:
        conn = unit.connection_for(self.db, ctx)
        rows = await conn.fetch(
            _ITEMS,
            ctx.user_id,
            after,
            PAGE,
            cutoff - timedelta(days=14),
            model,
            list(MACHINE_PROMPTS),
        )
        candidates = [r["id"] for r in rows if r["status"] == "active" and r["tier"] != "confirmed"]
        evidence = (
            {
                r["memory_id"]: r["episodes"]
                for r in await conn.fetch(_EVIDENCE, ctx.user_id, candidates)
            }
            if candidates
            else {}
        )
        proposed = []
        searchable = []
        for row in rows:
            item = _item(row)
            signals = Signals(
                recalled=row["recalled_runs"],
                used=row["used_runs"],
                demoted=row["nightly_demoted"],
                episodes=evidence.get(item.id, 0),
                pending_question=row["pending"],
                reverted=row["reverted"],
                decay_observation=decay_observations,
                machine_confirmed=row["machine_confirmed"],
            )
            signals = replace(signals, decay_observation=observation_decay(item, signals, cutoff))
            action = decide(item, signals, cutoff)
            proposed.append((item, signals, action, row["embedded"]))
            if (
                model
                and row["embedded"]
                and item.status == "active"
                and item.tier != "confirmed"
                and action not in ("expire", "archive")
                and not signals.pending_question
                and signals.reverted != "supersede"
                and item.feedback >= 0
                and "import_job_id" not in item.provenance
            ):
                searchable.append(item.id)

        peers: dict[UUID, UUID] = {}
        if searchable:
            # The model is part of the partial index predicate. Let the planner see
            # its value, and continue past ineligible nearest neighbours.
            await conn.execute("SET LOCAL plan_cache_mode = force_custom_plan")
            await conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
            await conn.execute("SET LOCAL hnsw.ef_search = 48")
            peers = {
                r["source"]: r["target"]
                for r in await conn.fetch(_NEIGHBOURS, ctx.user_id, searchable, model)
            }
        purge = []
        changed = set()
        edits = []
        actions = []
        for item, signals, action, embedded in proposed:
            if (peer := peers.get(item.id)) is not None and peer not in changed:
                signals = replace(signals, successor=peer)
                action = decide(item, signals, cutoff)
            if action == "purge":
                purge.append(item.id)
                continue
            if action:
                current = item
                item = transition(item, action, signals, now)
                lineage_id = self.ids()
                actions.append((item.id, item.scope_id, action, item.version, lineage_id))
                edits.append(
                    (
                        ctx.user_id,
                        item.id,
                        item.status,
                        item.tier,
                        item.importance,
                        item.superseded_by,
                        action,
                        now,
                        lineage_id,
                        snapshot(current),
                        snapshot(item),
                    )
                )
                changed.add(item.id)
                totals[action] += 1
            if model and not embedded and item.status in ("active", "archived"):
                await self.queue.enqueue(night.embed(item.id, False, now), now, work=unit)
                totals["reembed"] += 1
        if edits:
            await conn.executemany(_APPLY, edits)
            await record_access(conn, ctx, now, "edit", tuple(row[1] for row in edits), system=True)
            await record_maintenance(self.db, conn, ctx, actions, now)
        if purge:
            deleted = await conn.fetch(_PURGE, ctx.user_id, purge, cutoff - timedelta(days=30))
            if deleted:
                await record_access(
                    conn, ctx, now, "forget", tuple(r["id"] for r in deleted), system=True
                )
            totals["purge"] += len(deleted)
        return rows[-1]["id"] if len(rows) == PAGE else None

    async def _episodes(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        night: Night,
        after: UUID | None,
        cutoff: datetime,
        now: datetime,
        model: str | None,
        totals: Counter[str],
    ) -> UUID | None:
        conn = unit.connection_for(self.db, ctx)
        rows = await conn.fetch(_EPISODES, ctx.user_id, after, PAGE, model)
        archive = []
        for row in rows:
            if row["status"] == "active" and archive_episode(
                row["created_at"], row["last_used_at"], cutoff
            ):
                archive.append(row["id"])
            if model and not row["embedded"]:
                await self.queue.enqueue(night.embed(row["id"], True, now), now, work=unit)
                totals["reembed"] += 1
        if archive:
            await conn.execute(_ARCHIVE, ctx.user_id, archive, now)
            totals["archive_episodes"] += len(archive)
        return rows[-1]["id"] if len(rows) == PAGE else None
