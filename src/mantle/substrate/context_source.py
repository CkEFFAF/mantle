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
from .database import Database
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
        AND (pg_catalog.cardinality($9::text[]) = 0 OR m.kind = ANY($9))
        AND ($10::timestamptz IS NULL OR m.updated_at >= $10)
        AND ($11::timestamptz IS NULL OR m.updated_at < $11)
        AND EXISTS (
          SELECT FROM visible AS s
          WHERE (m.scope_id, m.owner_id, m.owner_kind) = (s.id, s.owner_id, s.owner_kind)
          OFFSET 0
        )
    ), episode_visible AS NOT MATERIALIZED (
      SELECT e.* FROM public.episodes AS e
      WHERE (e.status = 'active' OR ($8 AND e.status = 'archived'))
        AND (pg_catalog.cardinality($9) = 0 OR 'episode' = ANY($9))
        AND ($10 IS NULL OR e.ended_at >= $10) AND ($11 IS NULL OR e.ended_at < $11)
        AND EXISTS (
          SELECT FROM visible AS s
          WHERE (e.scope_id, e.owner_id, e.owner_kind) = (s.id, s.owner_id, s.owner_kind)
          OFFSET 0
        )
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
      SELECT 'episode' AS domain, e.id, pg_catalog.ts_rank_cd(e.search, q.text) AS strength
      FROM episode_visible AS e CROSS JOIN query AS q WHERE e.search @@ q.text
      ORDER BY strength DESC, e.id LIMIT 40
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
      m.updated_at AS observed_at, m.valid_until, m.tier
    FROM candidates AS c JOIN public.memory_items AS m ON c.domain = 'memory' AND c.id = m.id
    UNION ALL
    SELECT c.*, e.scope_id, 'episode', e.summary, e.trust::text, e.provenance, e.ended_at, NULL, NULL
    FROM candidates AS c JOIN public.episodes AS e ON c.domain = 'episode' AND c.id = e.id
"""


_EARLIER = """
    SELECT e.id, e.scope_id, 'episode' AS kind, e.summary AS body, e.trust::text, e.provenance,
      e.ended_at AS observed_at, 'episode' AS domain, NULL AS valid_until,
      NULL AS text_rank, NULL AS vector_rank, NULL AS similarity, NULL::text AS tier
    FROM public.episodes AS e JOIN public.conversations AS c
      ON (e.owner_id, e.owner_kind, e.source_id) = (c.owner_id, c.owner_kind, c.id)
    WHERE c.id = $1 AND e.source_kind = 'conversation' AND e.thread_id IS NULL
      AND e.status = 'active' AND e.ended_at < $2
      AND ($3::uuid IS NULL OR (
        pg_catalog.cardinality(e.message_ids) > 0 AND NOT EXISTS (
          SELECT FROM pg_catalog.unnest(e.message_ids) AS evidence(id)
          LEFT JOIN public.messages AS m ON (m.owner_kind, m.owner_id, m.id) = (
            e.owner_kind, e.owner_id, evidence.id)
          WHERE m.task_id IS DISTINCT FROM $3 OR m.status IS DISTINCT FROM 'complete'
        )
      ))
    ORDER BY e.ended_at DESC, e.id DESC LIMIT 20
"""

_VISIBLE_PIECES = """
    SELECT m.id, m.scope_id, m.kind, m.content AS body, m.trust::text, m.provenance,
      m.updated_at AS observed_at, 'memory' AS domain, m.valid_until,
      NULL AS text_rank, NULL AS vector_rank, NULL AS similarity, m.tier
    FROM public.memory_items AS m JOIN public.scopes AS s
      ON (m.scope_id, m.owner_id, m.owner_kind) = (s.id, s.owner_id, s.owner_kind)
    WHERE m.id = ANY($1::uuid[]) AND s.status = 'active'
      AND ((m.status = 'active' AND (m.valid_until IS NULL OR m.valid_until > $3))
        OR ($4::boolean AND m.status = 'archived'))
    UNION ALL
    SELECT e.id, e.scope_id, 'episode', e.summary, e.trust::text, e.provenance,
      e.ended_at, 'episode', NULL, NULL, NULL, NULL, NULL
    FROM public.episodes AS e JOIN public.scopes AS s
      ON (e.scope_id, e.owner_id, e.owner_kind) = (s.id, s.owner_id, s.owner_kind)
    WHERE e.id = ANY($2::uuid[]) AND s.status = 'active'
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
                personal if search.include_personal else None,
                list(roots),
                search.text,
                None if embedding is None else embedding.model,
                None if embedding is None else len(embedding.vector),
                None if embedding is None else embedding.literal(),
                search.now,
                search.include_archived,
                list(search.kinds),
                search.since,
                search.until,
                indexed,
            )
        return tuple(_piece(row, ctx) for row in rows)

    @tenant_query
    async def earlier(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        before: datetime,
        *,
        task_id: UUID | None = None,
    ) -> tuple[ContextPiece, ...]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_EARLIER, conversation_id, before, task_id)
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
    ) -> tuple[ContextPiece, ...]:
        if not memories and not episodes:
            return ()
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _VISIBLE_PIECES, list(memories), list(episodes), now, include_archived
            )
        return tuple(_piece(row, ctx) for row in rows)
