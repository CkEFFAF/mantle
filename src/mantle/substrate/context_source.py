"""PostgreSQL full-text and vector candidates across memory items and episodes."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, content_trust, external_sources

from .context_protocol import ContextKind, ContextPiece, ContextSearch, Tier
from .database import Connection, Database
from .memory_access_log_protocol import AccessReason
from .memory_access_record import record_reads
from .memory_protocol import MEMORY_KINDS
from .protocol import Owner, OwnerKind
from .registry import tenant_query

_TIERS: dict[TrustLevel, Tier] = {
    "trusted": "confirmed",
    "internal": "observed",
    "untrusted": "tentative",
}

_CANDIDATES = r"""
    WITH visible AS MATERIALIZED (
      SELECT s.id, s.owner_id, s.owner_kind FROM public.scopes AS s
      WHERE s.status = 'active' AND (s.id = $1 OR EXISTS (
        SELECT FROM pg_catalog.unnest($2::text[]) AS root(path)
        WHERE s.id = root.path OR pg_catalog.starts_with(s.id, root.path || '/')
      ))
    ), memory_visible AS NOT MATERIALIZED (
      SELECT m.* FROM public.memory_items AS m
      WHERE ((m.status = 'active' AND (m.valid_until IS NULL OR m.valid_until > $7))
        OR ($8::boolean AND m.status = 'archived'))
        -- The normal, unrestricted case needs no per-row grant lookup. Retain
        -- the policy function for every restricted or knowledge row.
        AND CASE WHEN m.owner_kind<>'group' AND m.readers IS NULL AND m.kind <> 'knowledge'
                      AND m.sensitivity IN ('normal','personal') THEN true
                 ELSE public.memory_bot_readable(m, $13::uuid, $14::uuid) END
        AND (NOT $15::boolean OR m.kind <> 'knowledge')
        AND (pg_catalog.cardinality($9::text[]) = 0 OR m.kind = ANY($9))
        AND ($10::timestamptz IS NULL OR m.updated_at >= $10)
        AND ($11::timestamptz IS NULL OR m.updated_at < $11)
        AND EXISTS (
          SELECT FROM visible AS s
          WHERE (m.scope_id, m.owner_id, m.owner_kind) = (s.id, s.owner_id, s.owner_kind)
          OFFSET 0
        )
    ), episode_open AS NOT MATERIALIZED (
      -- Everything but the reading policy, which costs a millisecond or more for each row.
      SELECT e.*, e AS item FROM public.episodes AS e
      WHERE (e.status = 'active' OR ($8 AND e.status = 'archived'))
        AND (pg_catalog.cardinality($9) = 0 OR 'episode' = ANY($9))
        AND ($10 IS NULL OR e.ended_at >= $10) AND ($11 IS NULL OR e.ended_at < $11)
        AND EXISTS (
          SELECT FROM visible AS s
          WHERE (e.scope_id, e.owner_id, e.owner_kind) = (s.id, s.owner_id, s.owner_kind)
          OFFSET 0
        )
    ), episode_visible AS NOT MATERIALIZED (
      SELECT e.* FROM episode_open AS e WHERE public.memory_episode_readable(e.item,$13,$14)
    ), query AS MATERIALIZED (
      SELECT public.mantle_search_query($3::text) AS text
    ), lexical_query AS MATERIALIZED (
      SELECT q.text, CASE WHEN q.text::text !~ $syntax$[|!*\\]|''$syntax$ THEN (
        SELECT lexeme[1] FROM pg_catalog.regexp_matches(q.text::text, '''([^'']+)''', 'g') AS lexeme
        ORDER BY pg_catalog.char_length(lexeme[1]) DESC, lexeme[1] LIMIT 1
      ) END AS term FROM query AS q
    ), visible_owners AS MATERIALIZED (
      SELECT DISTINCT owner_id, owner_kind FROM visible
    ), postings AS MATERIALIZED (
      SELECT p.memory_id, p.owner_id, p.owner_kind
      FROM lexical_query AS q CROSS JOIN visible_owners AS visible_owner
      -- Parameterize the complete posting key before joining a memory. Without
      -- this boundary PostgreSQL can read every term for a visible owner.
      CROSS JOIN LATERAL (
        SELECT memory_id, owner_id, owner_kind FROM public.memory_search_terms
        WHERE (owner_id, owner_kind, term) =
              (visible_owner.owner_id, visible_owner.owner_kind, q.term)
        OFFSET 0
      ) AS p
      LIMIT 4097
    ), strategy AS MATERIALIZED (
      SELECT pg_catalog.numnode(text) > 0 AS searchable,
        term IS NULL OR (SELECT count(*) FROM postings) > 4096 AS scan FROM lexical_query
    ), memory_text_matches AS (
      SELECT m.id, pg_catalog.ts_rank_cd(m.search, q.text) AS strength
      FROM lexical_query AS q CROSS JOIN postings AS p
      JOIN LATERAL (
        SELECT m.id, m.search FROM memory_visible AS m
        WHERE (m.id, m.owner_id, m.owner_kind) = (p.memory_id, p.owner_id, p.owner_kind)
        OFFSET 0
      ) AS m ON true
      WHERE NOT (SELECT scan FROM strategy) AND m.search @@ q.text
      UNION ALL
      SELECT m.id, pg_catalog.ts_rank_cd(m.search, q.text) AS strength
      FROM lexical_query AS q CROSS JOIN memory_visible AS m
      WHERE (SELECT searchable AND scan FROM strategy)
        AND m.owner_id IN (SELECT owner_id FROM visible_owners) AND m.search @@ q.text
    ), memory_text AS (
      SELECT 'memory' AS domain, id, strength FROM memory_text_matches
      ORDER BY strength DESC, id LIMIT 40
    ), episode_text AS (
      -- Match and rank first: the policy then runs from the best match down until 40 pass.
      SELECT 'episode' AS domain, ranked.id, ranked.strength FROM (
        SELECT e.id, e.item, pg_catalog.ts_rank_cd(e.search, q.text) AS strength
        FROM episode_open AS e CROSS JOIN query AS q WHERE e.search @@ q.text
        ORDER BY strength DESC, e.id OFFSET 0
      ) AS ranked WHERE public.memory_episode_readable(ranked.item,$13,$14)
      ORDER BY ranked.strength DESC, ranked.id LIMIT 40
    ), lexical AS (
      SELECT domain, id, pg_catalog.row_number() OVER (ORDER BY strength DESC, domain, id) AS text_rank
      FROM (SELECT * FROM memory_text UNION ALL SELECT * FROM episode_text) AS raw
      ORDER BY text_rank LIMIT 40
    ), memory_indexed AS MATERIALIZED (
      SELECT 'memory' AS domain, v.memory_id AS id,
        v.embedding::public.vector(1024) OPERATOR(public.<=>) $6::text::public.vector AS distance
      FROM public.memory_embeddings AS v
      WHERE $12::boolean AND v.model = $4 AND v.dim = 1024 AND EXISTS (
        SELECT FROM memory_visible AS m
        WHERE (m.id, m.owner_id, m.owner_kind) = (v.memory_id, v.owner_id, v.owner_kind)
        OFFSET 0
      )
      ORDER BY distance LIMIT 40
    ), episode_indexed AS MATERIALIZED (
      SELECT 'episode' AS domain, v.episode_id AS id,
        v.embedding::public.vector(1024) OPERATOR(public.<=>) $6::text::public.vector AS distance
      FROM public.episode_embeddings AS v
      WHERE $12 AND v.model = $4 AND v.dim = 1024 AND EXISTS (
        SELECT FROM episode_visible AS e
        WHERE (e.id, e.owner_id, e.owner_kind) = (v.episode_id, v.owner_id, v.owner_kind)
        OFFSET 0
      )
      ORDER BY distance LIMIT 40
    ), memory_exact AS (
      SELECT 'memory' AS domain, m.id,
        v.embedding OPERATOR(public.<=>) $6::text::public.vector AS distance
      FROM memory_visible AS m JOIN public.memory_embeddings AS v
        ON (m.id, m.owner_id, m.owner_kind) = (v.memory_id, v.owner_id, v.owner_kind)
      WHERE v.model = $4 AND v.dim = $5 AND (SELECT pg_catalog.count(*) FROM memory_indexed) < 40
      ORDER BY distance, m.id LIMIT 40
    ), episode_exact AS (
      SELECT 'episode' AS domain, e.id,
        v.embedding OPERATOR(public.<=>) $6::text::public.vector AS distance
      FROM episode_visible AS e JOIN public.episode_embeddings AS v
        ON (e.id, e.owner_id, e.owner_kind) = (v.episode_id, v.owner_id, v.owner_kind)
      WHERE v.model = $4 AND v.dim = $5 AND (SELECT pg_catalog.count(*) FROM episode_indexed) < 40
      ORDER BY distance, e.id LIMIT 40
    ), semantic AS (
      SELECT domain, id, 1 - distance AS similarity,
        pg_catalog.row_number() OVER (ORDER BY distance, domain, id) AS vector_rank
      FROM (
        SELECT * FROM memory_indexed UNION SELECT * FROM memory_exact
        UNION SELECT * FROM episode_indexed UNION SELECT * FROM episode_exact
      ) AS raw
      ORDER BY vector_rank LIMIT 40
    ), candidates AS (
      SELECT domain, id, l.text_rank, v.vector_rank, v.similarity FROM lexical AS l
      FULL JOIN semantic AS v USING (domain, id)
    )
    SELECT c.*, m.scope_id, m.kind, m.content AS body, m.trust::text, m.provenance,
      m.updated_at AS observed_at, m.valid_until, m.tier, m.owner_kind, m.owner_id, m.sensitivity
    -- Every candidate passed the policies above in this same snapshot.
    FROM candidates AS c JOIN public.memory_items AS m ON c.domain = 'memory' AND c.id = m.id
    UNION ALL
    SELECT c.*, e.scope_id, 'episode', e.summary, e.trust::text, e.provenance, e.ended_at, NULL, NULL, NULL, NULL, NULL
    FROM candidates AS c JOIN public.episodes AS e ON c.domain = 'episode' AND c.id = e.id
"""


# Only the caller's own, active items can generate an approval. Never fetch
# the body, summary, provenance, scores or embeddings of a withheld memory.
_SENSITIVE = """
    SELECT m.id, m.scope_id
    FROM public.memory_items m JOIN public.scopes s
      ON (s.id, s.owner_id, s.owner_kind) = (m.scope_id, m.owner_id, m.owner_kind)
    WHERE m.owner_kind='user' AND m.owner_id=$1 AND s.status='active'
      AND m.sensitivity='sensitive' AND m.status='active'
      AND (m.valid_until IS NULL OR m.valid_until > $2)
      AND public.memory_bot_allowed(m, $3::uuid)
      AND NOT public.memory_bot_readable(m, $3::uuid, $4::uuid)
      AND (m.scope_id = $5::text OR EXISTS (
        SELECT FROM pg_catalog.unnest($6::text[]) AS root(path)
        WHERE m.scope_id = root.path OR pg_catalog.starts_with(m.scope_id, root.path || '/')
      ))
      AND (pg_catalog.cardinality($7::text[]) = 0 OR m.kind = ANY($7))
      AND ($8::timestamptz IS NULL OR m.updated_at >= $8)
      AND ($9::timestamptz IS NULL OR m.updated_at < $9)
      AND (m.id = ANY($10::uuid[])
        OR ($11::boolean AND m.scope_id = $5 AND m.kind IN ('profile','preference')
            AND m.tier='confirmed' AND m.trust <> 'untrusted')
        OR m.search @@ public.mantle_search_query($12::text)
        OR EXISTS (
          SELECT FROM public.memory_embeddings v
          WHERE (v.memory_id,v.owner_id,v.owner_kind) = (m.id,m.owner_id,m.owner_kind)
            AND v.model=$13 AND v.dim=$14
            AND (v.embedding OPERATOR(public.<=>) $15::text::public.vector) <= 0.65
        ))
    ORDER BY m.id LIMIT 32
"""

_EARLIER = """
    SELECT e.id, e.scope_id, 'episode' AS kind, e.summary AS body, e.trust::text, e.provenance,
      e.ended_at AS observed_at, 'episode' AS domain, NULL AS valid_until,
      NULL AS text_rank, NULL AS vector_rank, NULL AS similarity, NULL::text AS tier
    FROM public.episodes AS e JOIN public.conversations AS c
      ON (e.owner_id, e.owner_kind, e.source_id) = (c.owner_id, c.owner_kind, c.id)
    WHERE c.id = $1 AND e.source_kind = 'conversation' AND e.thread_id IS NULL
      AND e.status = 'active' AND e.ended_at < $2
      AND public.memory_episode_readable(e,$4::uuid,$5::uuid)
      AND ($3::uuid IS NULL OR (
        pg_catalog.cardinality(e.message_ids) > 0 AND NOT EXISTS (
          SELECT FROM pg_catalog.unnest(e.message_ids) AS evidence(id)
          LEFT JOIN public.messages AS m ON (m.owner_kind, m.owner_id, m.id) = (
            e.owner_kind, e.owner_id, evidence.id)
          WHERE m.task_id IS NULL OR NOT (m.task_id = $3 OR m.task_id = ANY($6::uuid[]))
            OR m.status IS DISTINCT FROM 'complete'
        )
      ))
    ORDER BY e.ended_at DESC, e.id DESC LIMIT 20
"""

# The scope is looked up per item, not joined: a join ran the policy once for every pair of
# item and scope, over a second for the few dozen items a run checks before each model call.
_VISIBLE_PIECES = """
    SELECT m.id, m.scope_id, m.kind, m.content AS body, m.trust::text, m.provenance,
      m.updated_at AS observed_at, 'memory' AS domain, m.valid_until,
      NULL AS text_rank, NULL AS vector_rank, NULL AS similarity, m.tier, m.owner_kind, m.owner_id, m.sensitivity
    FROM public.memory_items AS m
    WHERE m.id = ANY($1::uuid[]) AND EXISTS (
        SELECT FROM public.scopes AS s
        WHERE (s.id, s.owner_id, s.owner_kind) = (m.scope_id, m.owner_id, m.owner_kind)
          AND s.status = 'active'
        OFFSET 0
      )
      AND ($7::text IS NULL OR (m.owner_kind='group' AND m.scope_id=$7))
      AND public.memory_bot_readable(m, $5::uuid, $6::uuid)
      AND ((m.status = 'active' AND (m.valid_until IS NULL OR m.valid_until > $3))
        OR ($4::boolean AND m.status = 'archived'))
    UNION ALL
    SELECT e.id, e.scope_id, 'episode', e.summary, e.trust::text, e.provenance,
      e.ended_at, 'episode', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL
    FROM public.episodes AS e
    WHERE e.id = ANY($2::uuid[]) AND EXISTS (
        SELECT FROM public.scopes AS s
        WHERE (s.id, s.owner_id, s.owner_kind) = (e.scope_id, e.owner_id, e.owner_kind)
          AND s.status = 'active'
        OFFSET 0
      )
      AND $7::text IS NULL
      AND public.memory_episode_readable(e,$5,$6)
      AND (e.status = 'active' OR ($4 AND e.status = 'archived'))
"""


def _piece(row: asyncpg.Record, ctx: TenantContext) -> ContextPiece:
    raw = row["provenance"]
    provenance = cast(JsonObject, json.loads(raw) if isinstance(raw, str) else raw)
    trust = content_trust(row["trust"], provenance, reader=ctx.user_id)
    return ContextPiece(
        row["id"],
        row["scope_id"],
        cast(ContextKind, row["kind"]),
        row["body"],
        f"{row['domain']}:{row['id']}",
        trust,
        row["observed_at"],
        external_sources=external_sources(provenance),
        tier="tentative"
        if trust == "untrusted"
        else cast(Tier | None, row["tier"]) or _TIERS[trust],
        valid_until=row["valid_until"],
        text_rank=row["text_rank"],
        vector_rank=row["vector_rank"],
        similarity=row["similarity"],
    )


class PostgresContextSource:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def _audit(
        self,
        conn: Connection,
        ctx: TenantContext,
        rows: list[asyncpg.Record],
        now: datetime,
        bot_id: UUID | None,
        run_id: UUID | None,
        reason: AccessReason,
    ) -> None:
        # Record the actual memories delivered to the compiler. Episodes use a
        # different ID namespace. No snippets or query text enter the ledger.
        await record_reads(
            self._database,
            conn,
            ctx,
            now,
            (
                (
                    Owner(cast(OwnerKind, r["owner_kind"]), r["owner_id"]),
                    r["id"],
                    r["scope_id"],
                    r["sensitivity"] == "sensitive",
                )
                for r in rows
                if r["domain"] == "memory"
            ),
            op="recall",
            reason=reason,
            bot_id=bot_id,
            run_id=run_id,
        )

    @tenant_query
    async def candidates(
        self, ctx: TenantContext, search: ContextSearch
    ) -> tuple[ContextPiece, ...]:
        if not search.text.strip():
            return ()
        embedding = search.embedding
        personal = f"user:{ctx.user_id}"
        # Bind the personal root separately so it can never match unrelated projects.
        roots = tuple(root for root in search.roots if root != personal)
        exact = personal if search.include_personal else None
        kinds = search.kinds
        if search.exact_memory_scope is not None:
            exact = search.exact_memory_scope
            if search.bot_id is None or exact not in {f"group:{group}" for group in ctx.group_ids}:
                return ()
            roots = ()
            kinds = tuple(kind for kind in MEMORY_KINDS if not search.kinds or kind in search.kinds)
            if not kinds:
                return ()
        indexed = embedding is not None and len(embedding.vector) == 1024
        async with self._database.tenant_transaction(ctx) as conn:
            if indexed:
                # Per-model partial indexes require the actual model value in the plan.
                await conn.execute("SET LOCAL plan_cache_mode = force_custom_plan")
                # Semantic ranks are sorted again after the two sources are combined.
                await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                await conn.execute("SET LOCAL hnsw.ef_search = 200")
            rows = await conn.fetch(
                _CANDIDATES,
                exact,
                list(roots),
                search.text,
                None if embedding is None else embedding.model,
                None if embedding is None else len(embedding.vector),
                None if embedding is None else embedding.literal(),
                search.now,
                search.include_archived,
                list(kinds),
                search.since,
                search.until,
                indexed,
                search.bot_id,
                search.run_id,
                search.automatic,
            )
            await self._audit(
                conn, ctx, rows, search.now, search.bot_id, search.run_id, "compiler_candidates"
            )
        return tuple(_piece(row, ctx) for row in rows)

    @tenant_query
    async def sensitive(
        self,
        ctx: TenantContext,
        search: ContextSearch,
        pins: tuple[UUID, ...] = (),
        *,
        profiles: bool = False,
    ) -> tuple[tuple[UUID, str], ...]:
        if search.bot_id is None:
            return ()
        personal = f"user:{ctx.user_id}"
        vector = search.embedding if search.text.strip() else None
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _SENSITIVE,
                ctx.user_id,
                search.now,
                search.bot_id,
                search.run_id,
                personal if search.include_personal else None,
                [root for root in search.roots if root != personal],
                list(search.kinds),
                search.since,
                search.until,
                list(pins),
                profiles,
                search.text,
                vector.model if vector else None,
                len(vector.vector) if vector else None,
                vector.literal() if vector else None,
            )
        return tuple((r["id"], r["scope_id"]) for r in rows)

    @tenant_query
    async def earlier(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        before: datetime,
        *,
        task_id: UUID | None = None,
        also_tasks: tuple[UUID, ...] = (),
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> tuple[ContextPiece, ...]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _EARLIER, conversation_id, before, task_id, bot_id, run_id, list(also_tasks)
            )
        return tuple(_piece(row, ctx) for row in reversed(rows))

    @tenant_query
    async def visible_pieces(
        self,
        ctx: TenantContext,
        memories: tuple[UUID, ...],
        episodes: tuple[UUID, ...],
        now: datetime,
        *,
        include_archived: bool,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
        exact_memory_scope: str | None = None,
    ) -> tuple[ContextPiece, ...]:
        if not memories and not episodes:
            return ()
        if exact_memory_scope is not None and (
            bot_id is None
            or exact_memory_scope not in {f"group:{group}" for group in ctx.group_ids}
        ):
            return ()
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _VISIBLE_PIECES,
                list(memories),
                list(episodes),
                now,
                include_archived,
                bot_id,
                run_id,
                exact_memory_scope,
            )
            if memories:
                await self._audit(conn, ctx, rows, now, bot_id, run_id, "visibility_check")
        return tuple(_piece(row, ctx) for row in rows)
