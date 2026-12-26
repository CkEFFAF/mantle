"""PostgreSQL memory items with full-text and vector recall."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from mantle.core.ids import UUID7Source
from mantle.core.protocol import IdSource, JsonObject
from mantle.core.tenancy import GLOBAL_OWNER_ID, TenantContext
from mantle.core.trust import ORIGIN_REF_PATTERN, REUSABLE_ORIGIN_KINDS

from .actions import bot_origin, record_action
from .database import Connection, Database, DatabaseUnitOfWork
from .evaluations import capture_case
from .events import PostgresEventLog
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft
from .memory_access_record import record_access, record_reads
from .memory_lineage import append_lineage, snapshot
from .memory_protocol import (
    CANDIDATES,
    EMBED_MEMORY,
    Embedding,
    InvalidMemory,
    MemoryBrowse,
    MemoryChanges,
    MemoryConflict,
    MemoryDraft,
    MemoryForbidden,
    MemoryItem,
    MemoryKind,
    MemoryNotFound,
    MemoryStatus,
    MemoryTier,
    Readers,
    RecallQuery,
    ScoredMemory,
    Sensitivity,
    Signal,
    Trust,
    apply_signal,
    memory_event,
    score,
    tombstone,
    validate_draft,
)
from .memory_writer_protocol import LineageOperation
from .protocol import Owner, OwnerKind, UnitOfWork
from .registry import tenant_query
from .scopes_protocol import can_write

_SCOPE = "SELECT owner_kind, owner_id, status FROM public.scopes WHERE id = $1"
_MEMORY_IDS = UUID7Source()
_INSERT = """
    INSERT INTO public.memory_items (
      id, owner_kind, owner_id, scope_id, kind, content, summary, importance, confidence,
      trust, provenance, authority_bot_id, valid_until, created_at, updated_at, tier, episode_id,
      statement_at,sensitivity,readers
    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $14, $15, $16, $17,$18,$19)
    RETURNING id, owner_kind, owner_id, scope_id, kind, content, summary, importance,
      confidence, trust, provenance, status, superseded_by, authority_bot_id, valid_until,
      last_used_at, use_count, feedback, version, created_at, updated_at, tier, episode_id, statement_at,
      sensitivity,readers
"""
_GET = """
    SELECT id, owner_kind, owner_id, scope_id, kind, content, summary, importance, confidence,
      trust, provenance, status, superseded_by, authority_bot_id, valid_until, last_used_at,
      use_count, feedback, version, created_at, updated_at, tier, episode_id, statement_at,
      sensitivity,readers
    FROM public.memory_items WHERE id = $1
"""
_GET_VISIBLE = _GET + " AND public.memory_bot_readable(memory_items,$2::uuid,$3::uuid)"
_GET_LOCKED = _GET + " FOR NO KEY UPDATE"
_READER_BOTS = """
    SELECT count(*) FROM public.bots
    WHERE owner_kind='user' AND owner_id=$1 AND id=ANY($2::uuid[])
"""
_WAITING_EMBEDDINGS = """
    SELECT count(*) FROM public.memory_items m
    WHERE m.owner_kind='user' AND m.owner_id=$1 AND m.status='active' AND m.kind<>'knowledge'
      AND (m.valid_until IS NULL OR m.valid_until > $3)
      AND NOT EXISTS (
          SELECT 1 FROM public.memory_embeddings e
          WHERE e.owner_id=m.owner_id AND e.owner_kind=m.owner_kind
            AND e.memory_id=m.id AND e.model=$2
      )
"""
_ACTIVE_COUNT = """
    SELECT count(*) FROM public.memory_items
    WHERE owner_kind='user' AND owner_id=$1 AND scope_id=$2 AND status='active'
      AND (valid_until IS NULL OR valid_until > $3)
"""
_BROWSE = """
    SELECT id, owner_kind, owner_id, scope_id, kind, content, summary, importance, confidence,
      trust, provenance, status, superseded_by, authority_bot_id, valid_until, last_used_at,
      use_count, feedback, version, created_at, updated_at, tier, episode_id, statement_at,
      sensitivity,readers
    FROM public.memory_items
    WHERE owner_kind = 'user' AND owner_id = $1
      AND public.memory_bot_readable(memory_items,$14::uuid,NULL::uuid)
      AND ($15::text[] IS NULL OR EXISTS (
          SELECT FROM unnest($15::text[]) AS root(path)
          WHERE scope_id = root.path OR starts_with(scope_id, root.path || '/')
      ))
      AND (CASE WHEN status = 'active' AND valid_until <= $10::timestamptz
                THEN 'expired' ELSE status END) = $2
      AND ($3::text IS NULL OR kind = $3)
      AND ($4::text IS NULL OR scope_id = $4)
      AND ($5::timestamptz IS NULL OR created_at >= $5)
      AND ($6::timestamptz IS NULL OR (updated_at, id) < ($6, $7::uuid))
      AND ($8::text = '' OR strpos(lower(content), lower($8)) > 0
           OR strpos(lower(summary), lower($8)) > 0)
      -- Match MemoryItem.visible_tier before the cursor limit, even for legacy records.
      AND ($11::text IS NULL OR
           (CASE WHEN trust <> 'untrusted' AND provenance->>'kind' = ANY($12::text[])
              AND jsonb_typeof(provenance->'ref') = 'string'
              AND (provenance->>'ref') COLLATE "C" ~ $13::text
              AND (provenance->>'kind' <> 'user' OR provenance->>'ref' = 'user:' || owner_id::text)
            THEN tier ELSE 'tentative' END) = $11)
    ORDER BY updated_at DESC, id DESC LIMIT $9
"""
_LIST = """
    SELECT id, owner_kind, owner_id, scope_id, kind, content, summary, importance, confidence,
      trust, provenance, status, superseded_by, authority_bot_id, valid_until, last_used_at,
      use_count, feedback, version, created_at, updated_at, tier, episode_id, statement_at,
      sensitivity,readers
    FROM public.memory_items
    WHERE scope_id = $1 AND status = $2
      AND public.memory_bot_readable(memory_items,$12::uuid,$13::uuid)
      AND (cardinality($3::text[]) = 0 OR kind = ANY($3::text[]))
      AND ($4::timestamptz IS NULL OR (updated_at, id) < ($4::timestamptz, $5::uuid))
      AND ($7::text = '' OR strpos(lower(content), lower($7)) > 0
           OR strpos(lower(summary),lower($7)) > 0)
      AND ($8::text IS NULL OR
           (CASE WHEN trust <> 'untrusted' AND provenance->>'kind' = ANY($9::text[])
              AND jsonb_typeof(provenance->'ref') = 'string'
              AND (provenance->>'ref') COLLATE "C" ~ $10::text
              AND (provenance->>'kind' <> 'user' OR provenance->>'ref' = 'user:' || $11::uuid::text)
            THEN tier ELSE 'tentative' END) = $8)
    ORDER BY updated_at DESC, id DESC
    LIMIT $6
"""
_UPDATE = """
    UPDATE public.memory_items
    SET content = $2, summary = $3, kind = $4, importance = $5, valid_until = $6,
        status = $7, feedback = $8, version = version + 1, updated_at = $9,
        trust = $10, provenance = $11, tier = $12, episode_id = $13,
        superseded_by = $14, confidence = $15, statement_at = $16, sensitivity=$17, readers=$18,
        recalled_runs = CASE WHEN content = $2 THEN recalled_runs ELSE 0 END,
        used_runs = CASE WHEN content = $2 THEN used_runs ELSE 0 END,
        nightly_demoted = CASE WHEN content = $2 THEN nightly_demoted ELSE false END
    WHERE id = $1
    RETURNING id, owner_kind, owner_id, scope_id, kind, content, summary, importance,
      confidence, trust, provenance, status, superseded_by, authority_bot_id, valid_until,
      last_used_at, use_count, feedback, version, created_at, updated_at, tier, episode_id, statement_at,
      sensitivity,readers
"""
_LINEAGE: dict[Signal, LineageOperation] = {
    "useful": "reinforce",
    "wrong": "archive",
    "stale": "expire",
    "archive": "archive",
    "restore": "edit",
}
_DROP_EMBEDDINGS = "DELETE FROM public.memory_embeddings WHERE memory_id = $1"
_STORE_EMBEDDING = """
    INSERT INTO public.memory_embeddings
      (owner_kind, owner_id, memory_id, model, dim, embedding, created_at)
    VALUES ($1, $2, $3, $4, $5, $6::text::public.vector, $7)
    ON CONFLICT (owner_id, memory_id, model)
    DO UPDATE SET dim = EXCLUDED.dim, embedding = EXCLUDED.embedding,
      created_at = EXCLUDED.created_at
"""
# RLS prevents pushing @@ into the GIN scan. Probe the tenant's 0038 index for
# one required lexeme, then apply the original visibility, phrase and rank tests.
# Never truncate a posting list: broad or ambiguous terms use the exact scan.
_TEXT_CANDIDATES = r"""
    WITH query AS MATERIALIZED (
      SELECT public.mantle_search_query($2) AS text
    ), lexical AS MATERIALIZED (
      SELECT q.text, CASE WHEN q.text::text !~ $syntax$[|!*\\]|''$syntax$ THEN (
        SELECT word[1] FROM pg_catalog.regexp_matches(q.text::text, '''([^'']+)''', 'g') AS word
        ORDER BY pg_catalog.char_length(word[1]) DESC, word[1] COLLATE "C" LIMIT 1
      ) END AS term FROM query AS q
    ), postings AS MATERIALIZED (
      SELECT p.memory_id, p.owner_id, p.owner_kind
      FROM lexical AS q
      CROSS JOIN pg_catalog.unnest($7::uuid[]) AS u(id)
      CROSS JOIN pg_catalog.unnest(pg_catalog.enum_range(NULL::public.owner_kind)) AS k(kind)
      CROSS JOIN LATERAL (
        SELECT memory_id, owner_id, owner_kind FROM public.memory_search_terms
        WHERE owner_id=u.id AND owner_kind=k.kind AND term=q.term OFFSET 0
      ) AS p LIMIT 4097
    ), strategy AS MATERIALIZED (
      SELECT pg_catalog.numnode(text) > 0 AS searchable,
        term IS NULL OR (SELECT count(*) FROM postings) > 4096 AS scan FROM lexical
    ), visible AS NOT MATERIALIZED (
      SELECT id, owner_id, owner_kind, search FROM public.memory_items
      WHERE status = 'active' AND (valid_until IS NULL OR valid_until > $4)
        AND owner_id = ANY($7)
        AND CASE WHEN owner_kind<>'group' AND ($8::uuid IS NULL OR
                     (readers IS NULL AND kind<>'knowledge' AND sensitivity<>'sensitive'))
                 THEN true ELSE public.memory_bot_readable(memory_items,$8::uuid,$9::uuid) END
        AND (cardinality($3::text[]) = 0 OR kind = ANY($3::text[]))
        AND EXISTS (SELECT 1 FROM unnest($1::text[]) AS s(scope)
                    WHERE scope_id = s.scope OR ($5 AND starts_with(scope_id, s.scope || '/')))
    ), matches AS (
      SELECT m.id, m.search FROM postings AS p
      CROSS JOIN LATERAL (
        SELECT id, search FROM visible
        WHERE (id, owner_id, owner_kind) = (p.memory_id, p.owner_id, p.owner_kind)
        OFFSET 0
      ) AS m
      WHERE NOT (SELECT scan FROM strategy)
      UNION ALL
      SELECT id, search FROM visible WHERE (SELECT searchable AND scan FROM strategy)
    )
    SELECT m.id FROM matches AS m CROSS JOIN lexical AS q
    WHERE m.search @@ q.text
    ORDER BY pg_catalog.ts_rank_cd(m.search, q.text) DESC, m.id
    LIMIT $6
"""
_VECTOR_CANDIDATES = """
    SELECT m.id FROM public.memory_embeddings AS e
    JOIN public.memory_items AS m
      ON m.id = e.memory_id AND m.owner_id = e.owner_id AND m.owner_kind = e.owner_kind
    WHERE e.model = $2 AND e.dim = $7
      AND CASE WHEN m.owner_kind<>'group' AND ($9::uuid IS NULL OR
                   (m.readers IS NULL AND m.kind<>'knowledge' AND m.sensitivity<>'sensitive'))
               THEN true ELSE public.memory_bot_readable(m,$9::uuid,$10::uuid) END
      AND m.status = 'active' AND (m.valid_until IS NULL OR m.valid_until > $4)
      AND (cardinality($3::text[]) = 0 OR m.kind = ANY($3::text[]))
      AND EXISTS (SELECT 1 FROM unnest($1::text[]) AS s(scope)
                  WHERE m.scope_id = s.scope OR ($5 AND starts_with(m.scope_id, s.scope || '/')))
    ORDER BY e.embedding OPERATOR(public.<=>) $8::text::public.vector, m.id
    LIMIT $6
"""
_BY_IDS = """
    SELECT id, owner_kind, owner_id, scope_id, kind, content, summary, importance, confidence,
      trust, provenance, status, superseded_by, authority_bot_id, valid_until, last_used_at,
      use_count, feedback, version, created_at, updated_at, tier, episode_id, statement_at,
      sensitivity,readers
    FROM public.memory_items WHERE id = ANY($1::uuid[])
      AND public.memory_bot_readable(memory_items,$2::uuid,$3::uuid)
"""
_SEARCH = """
    SELECT id, owner_kind, owner_id, scope_id, kind, content, summary, importance, confidence,
      trust, provenance, status, superseded_by, authority_bot_id, valid_until, last_used_at,
      use_count, feedback, version, created_at, updated_at, tier, episode_id, statement_at,
      sensitivity,readers
    FROM public.memory_items
    WHERE status = 'active' AND search @@ public.mantle_search_query($1)
      AND public.memory_bot_readable(memory_items,$4::uuid,NULL::uuid)
      AND ($3::timestamptz IS NULL OR valid_until IS NULL OR valid_until > $3)
    ORDER BY pg_catalog.ts_rank_cd(search, public.mantle_search_query($1)) DESC,
             updated_at DESC, id DESC
    LIMIT $2
"""
_TOUCH = """
    UPDATE public.memory_items SET last_used_at = $2, use_count = use_count + 1
    WHERE id = ANY($1::uuid[])
"""


def _item(row: asyncpg.Record) -> MemoryItem:
    provenance = row["provenance"]
    raw = row["readers"]
    if isinstance(raw, str):
        raw = json.loads(raw)
    readers = None
    if raw is not None:
        readers = Readers(raw["mode"], tuple(UUID(v) for v in raw.get("bot_ids", ())))
    return MemoryItem(
        id=row["id"],
        owner=Owner(cast(OwnerKind, row["owner_kind"]), row["owner_id"]),
        scope_id=row["scope_id"],
        kind=cast(MemoryKind, row["kind"]),
        content=row["content"],
        summary=row["summary"],
        importance=float(row["importance"]),
        confidence=float(row["confidence"]),
        trust=cast(Trust, row["trust"]),
        provenance=cast(
            JsonObject, json.loads(provenance) if isinstance(provenance, str) else provenance
        ),
        status=cast(MemoryStatus, row["status"]),
        superseded_by=row["superseded_by"],
        authority_bot_id=row["authority_bot_id"],
        valid_until=row["valid_until"],
        last_used_at=row["last_used_at"],
        use_count=row["use_count"],
        feedback=row["feedback"],
        version=row["version"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        tier=cast(MemoryTier, row["tier"]),
        episode_id=row["episode_id"],
        statement_at=row["statement_at"],
        sensitivity=cast(Sensitivity, row["sensitivity"]),
        readers=readers,
    )


class PostgresMemoryStore:
    def __init__(
        self,
        database: Database,
        events: PostgresEventLog,
        *,
        embedding_model: str | None = None,
        ids: IdSource = _MEMORY_IDS,
        token_id: UUID | None = None,
        collect_evaluations: bool = False,
    ) -> None:
        self._database = database
        self._events = events
        self._embedding_model = embedding_model
        self._jobs = PostgresJobQueue(database)
        self._ids = ids
        self._token_id = token_id
        self._collect_evaluations = collect_evaluations

    async def _record_edit(
        self,
        conn: Connection,
        ctx: TenantContext,
        item: MemoryItem,
        op: LineageOperation,
        before: MemoryItem | None,
        now: datetime,
        *,
        bot_id: UUID | None = None,
    ) -> UUID:
        actor: JsonObject = {"kind": "user", "user_id": str(ctx.user_id)}
        if bot_id is not None:
            actor.update(kind="bot", bot_id=str(bot_id))
        import_job = item.provenance.get("import_job_id")
        if op == "add" and item.provenance.get("kind") == "import" and isinstance(import_job, str):
            actor.update(kind="import", import_job_id=import_job)
        lineage_id = self._ids()
        await append_lineage(
            conn,
            lineage_id,
            item,
            op,
            None if before is None else snapshot(before),
            snapshot(item),
            actor,
            now,
        )
        await record_access(
            conn,
            ctx,
            now,
            "write" if op == "add" else "forget" if op == "forget" else "edit",
            (item.id,),
            owner=item.owner,
            scope=item.scope_id,
            bot_id=bot_id,
            run_id=bot_origin(item.provenance)[1] if bot_id else None,
            token_id=self._token_id,
        )
        if actor["kind"] != "import":
            await record_action(
                self._database,
                conn,
                ctx,
                f"memory.{op}",
                item.id,
                item.scope_id,
                now,
                owner=item.owner.id,
                before=before.version if before else 0,
                after=item.version,
                inverse={"lineage_id": str(lineage_id)},
                actor="bot" if bot_id else "user",
                bot_id=bot_id,
                run_id=bot_origin(item.provenance)[1] if bot_id else None,
            )
        return lineage_id

    async def _embed_after_write(
        self, ctx: TenantContext, item: MemoryItem, now: datetime, work: DatabaseUnitOfWork
    ) -> None:
        if self._embedding_model is None:
            return
        await self._jobs.enqueue(
            JobDraft(
                "background",
                EMBED_MEMORY,
                now,
                f"{EMBED_MEMORY}:{item.id}:{item.version}:{self._embedding_model}",
                ctx.user_id,
                {"memory_id": str(item.id)},
            ),
            now,
            work=work,
        )

    @staticmethod
    async def _writable(conn: Connection, ctx: TenantContext, memory_id: UUID) -> MemoryItem:
        row = await conn.fetchrow(_GET, memory_id)
        if row is None or row["status"] == "deleted":
            raise MemoryNotFound
        if not can_write(ctx, _item(row).owner):
            raise MemoryForbidden
        locked = await conn.fetchrow(_GET_LOCKED, memory_id)
        if locked is None or locked["status"] == "deleted":
            raise MemoryNotFound
        return _item(locked)

    @staticmethod
    async def _validate_readers(
        conn: Connection, ctx: TenantContext, owner: Owner, readers: Readers | None
    ) -> None:
        if not readers or not readers.bot_ids:
            return
        if owner != Owner.user(ctx.user_id) or await conn.fetchval(
            _READER_BOTS, ctx.user_id, list(readers.bot_ids)
        ) != len(readers.bot_ids):
            raise MemoryNotFound

    async def _save(
        self,
        conn: Connection,
        current: MemoryItem,
        changed: MemoryItem,
        now: datetime,
    ) -> MemoryItem:
        row = await conn.fetchrow(
            _UPDATE,
            current.id,
            changed.content,
            changed.summary,
            changed.kind,
            changed.importance,
            changed.valid_until,
            changed.status,
            changed.feedback,
            now,
            changed.trust,
            changed.provenance,
            changed.tier,
            changed.episode_id,
            changed.superseded_by,
            changed.confidence,
            changed.statement_at,
            changed.sensitivity,
            changed.readers.as_json() if changed.readers else None,
        )
        assert row is not None
        return _item(row)

    @tenant_query
    async def remember(
        self,
        ctx: TenantContext,
        draft: MemoryDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemoryItem:
        validate_draft(draft)
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            scope = await conn.fetchrow(_SCOPE, draft.scope_id)
            if scope is None:
                raise MemoryNotFound
            owner = Owner(cast(OwnerKind, scope["owner_kind"]), scope["owner_id"])
            if not can_write(ctx, owner):
                raise MemoryForbidden
            if scope["status"] != "active":
                raise InvalidMemory
            await self._validate_readers(conn, ctx, owner, draft.readers)
            row = await conn.fetchrow(
                _INSERT,
                draft.id,
                owner.kind,
                owner.id,
                draft.scope_id,
                draft.kind,
                draft.content,
                draft.summary,
                draft.importance,
                draft.confidence,
                draft.trust,
                draft.provenance,
                draft.authority_bot_id,
                draft.valid_until,
                now,
                draft.tier_for(ctx.user_id),
                draft.episode_id,
                draft.statement_at or now,
                draft.classification(),
                draft.readers.as_json() if draft.readers else None,
            )
            assert row is not None
            if (
                draft.provenance.get("kind") == "import"
                and draft.valid_until is not None
                and draft.valid_until <= now
            ):
                expired = await conn.fetchrow(
                    """UPDATE public.memory_items SET status='expired' WHERE owner_id=$1 AND id=$2
                    RETURNING *""",
                    owner.id,
                    draft.id,
                )
                assert expired is not None
                row = expired
            item = _item(row)
            if draft.episode_id is None:
                await self._record_edit(
                    conn, ctx, item, "add", None, now, bot_id=draft.authority_bot_id
                )
            await self._events.append(ctx, memory_event(ctx, item, "memory.created"), uow=unit)
            await self._embed_after_write(ctx, item, now, unit)
            return item

    @tenant_query
    async def get(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        *,
        include_deleted: bool = False,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> MemoryItem | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET_VISIBLE, memory_id, bot_id, run_id)
            if row is None or (row["status"] == "deleted" and not include_deleted):
                return None
            item = _item(row)
            await self._reads(conn, ctx, [item], bot_id, run_id)
            return item

    async def _reads(
        self,
        conn: Connection,
        ctx: TenantContext,
        items: list[MemoryItem],
        bot_id: UUID | None,
        run_id: UUID | None = None,
        *,
        recall_at: datetime | None = None,
    ) -> None:
        await record_reads(
            self._database,
            conn,
            ctx,
            recall_at or self._events.clock.now(),
            ((i.owner, i.id, i.scope_id, i.sensitivity == "sensitive") for i in items),
            op="recall" if recall_at else "read",
            bot_id=bot_id,
            run_id=run_id,
            token_id=self._token_id,
        )

    @tenant_query
    async def waiting_embeddings(self, ctx: TenantContext, model: str, at: datetime) -> int:
        async with self._database.tenant_transaction(ctx) as conn:
            return int(await conn.fetchval(_WAITING_EMBEDDINGS, ctx.user_id, model, at))

    @tenant_query
    async def active_count(self, ctx: TenantContext, scope_id: str, at: datetime) -> int:
        async with self._database.tenant_transaction(ctx) as conn:
            scope = await conn.fetchrow(_SCOPE, scope_id)
            if not scope or scope["owner_kind"] != "user" or scope["owner_id"] != ctx.user_id:
                raise MemoryNotFound
            return int(await conn.fetchval(_ACTIVE_COUNT, ctx.user_id, scope_id, at))

    @tenant_query
    async def browse(
        self, ctx: TenantContext, filters: MemoryBrowse, *, bot_id: UUID | None = None
    ) -> list[MemoryItem]:
        before_at, before_id = filters.before or (None, None)
        async with self._database.tenant_transaction(ctx) as conn:
            if filters.scope is not None:
                scope = await conn.fetchrow(_SCOPE, filters.scope)
                if (
                    scope is None
                    or scope["owner_kind"] != "user"
                    or scope["owner_id"] != ctx.user_id
                ):
                    raise MemoryNotFound
            rows = await conn.fetch(
                _BROWSE,
                ctx.user_id,
                filters.status,
                filters.kind,
                filters.scope,
                filters.since,
                before_at,
                before_id,
                filters.text,
                filters.limit,
                filters.at,
                filters.tier,
                list(REUSABLE_ORIGIN_KINDS),
                ORIGIN_REF_PATTERN,
                bot_id,
                list(filters.roots) if filters.roots is not None else None,
            )
            items = [_item(row) for row in rows]
            await self._reads(conn, ctx, items, bot_id)
            return items

    @tenant_query
    async def list_items(
        self,
        ctx: TenantContext,
        scope_id: str,
        *,
        kinds: tuple[MemoryKind, ...] = (),
        status: MemoryStatus = "active",
        tier: MemoryTier | None = None,
        text: str = "",
        before: tuple[datetime, UUID] | None = None,
        limit: int = 50,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> list[MemoryItem]:
        if not 1 <= limit <= 201 or status == "deleted" or len(text) > 200 or "\x00" in text:
            raise InvalidMemory
        before_at, before_id = before if before is not None else (None, None)
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_SCOPE, scope_id) is None:
                raise MemoryNotFound
            rows = await conn.fetch(
                _LIST,
                scope_id,
                status,
                list(kinds),
                before_at,
                before_id,
                limit,
                text,
                tier,
                list(REUSABLE_ORIGIN_KINDS),
                ORIGIN_REF_PATTERN,
                ctx.user_id,
                bot_id,
                run_id,
            )
            items = [_item(row) for row in rows]
            await self._reads(conn, ctx, items, bot_id, run_id)
            return items

    @tenant_query
    async def update(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        changes: MemoryChanges,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemoryItem:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            current = await self._writable(conn, ctx, memory_id)
            if current.version != expected_version:
                raise MemoryConflict(current.version)
            changed = changes.apply(current, ctx.user_id, now)
            await self._validate_readers(conn, ctx, current.owner, changes.readers)
            if changed.content != current.content:
                await conn.execute(_DROP_EMBEDDINGS, memory_id)
            item = await self._save(conn, current, changed, now)
            await self._record_edit(conn, ctx, item, "edit", current, now)
            await self._events.append(ctx, memory_event(ctx, item, "memory.updated"), uow=unit)
            if item.content != current.content:
                await self._embed_after_write(ctx, item, now, unit)
            return item

    @tenant_query
    async def retract(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        expected_version: int | None = None,
    ) -> MemoryItem:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            current = await self._writable(conn, ctx, memory_id)
            if expected_version is not None and current.version != expected_version:
                raise MemoryConflict(current.version)
            await conn.execute(_DROP_EMBEDDINGS, memory_id)
            item = await self._save(conn, current, tombstone(current), now)
            await self._record_edit(conn, ctx, item, "forget", current, now)
            await self._events.append(ctx, memory_event(ctx, item, "memory.retracted"), uow=unit)
            return item

    @tenant_query
    async def feedback(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        signal: Signal,
        now: datetime,
        *,
        expected_version: int | None = None,
    ) -> MemoryItem:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            current = await self._writable(conn, ctx, memory_id)
            if expected_version is not None and current.version != expected_version:
                raise MemoryConflict(current.version)
            changed = apply_signal(current, signal, now)
            item = await self._save(conn, current, changed, now)
            line = await self._record_edit(conn, ctx, item, _LINEAGE[signal], current, now)
            if (
                self._collect_evaluations
                and signal == "wrong"
                and item.owner == Owner.user(ctx.user_id)
            ):
                await capture_case(
                    self._database,
                    ctx,
                    unit,
                    self._ids(),
                    item.id,
                    "feedback",
                    None,
                    now,
                    lineage_id=line,
                )
            await self._events.append(
                ctx, memory_event(ctx, item, "memory.feedback", signal=signal), uow=unit
            )
            return item

    @tenant_query
    async def store_embedding(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        embedding: Embedding,
        now: datetime,
        *,
        expected_content: str | None = None,
    ) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            current = await self._writable(conn, ctx, memory_id)
            if expected_content is not None and (
                current.status not in ("active", "archived") or current.content != expected_content
            ):
                return
            await conn.execute(
                _STORE_EMBEDDING,
                current.owner.kind,
                current.owner.id,
                memory_id,
                embedding.model,
                len(embedding.vector),
                embedding.literal(),
                now,
            )

    @tenant_query
    async def recall(
        self, ctx: TenantContext, query: RecallQuery, now: datetime
    ) -> list[ScoredMemory]:
        scopes = list(query.scopes)
        kinds = list(query.kinds)
        roots = {f"user:{ctx.user_id}": ctx.user_id, f"global:{GLOBAL_OWNER_ID}": GLOBAL_OWNER_ID}
        roots.update((f"group:{group}", group) for group in ctx.group_ids)
        owners = {roots[root] for scope in scopes if (root := scope.partition("/")[0]) in roots}
        async with self._database.tenant_transaction(ctx) as conn:
            text_rows = await conn.fetch(
                _TEXT_CANDIDATES,
                scopes,
                query.text,
                kinds,
                now,
                query.descendants,
                CANDIDATES,
                list(owners),
                query.bot_id,
                query.run_id,
            )
            vector_rows: list[asyncpg.Record] = []
            if query.embedding is not None:
                vector_rows = await conn.fetch(
                    _VECTOR_CANDIDATES,
                    scopes,
                    query.embedding.model,
                    kinds,
                    now,
                    query.descendants,
                    CANDIDATES,
                    len(query.embedding.vector),
                    query.embedding.literal(),
                    query.bot_id,
                    query.run_id,
                )
            text_ranks = {row["id"]: rank for rank, row in enumerate(text_rows, start=1)}
            vector_ranks = {row["id"]: rank for rank, row in enumerate(vector_rows, start=1)}
            candidates = list({*text_ranks, *vector_ranks})
            rows = (
                await conn.fetch(_BY_IDS, candidates, query.bot_id, query.run_id)
                if candidates
                else []
            )
            results = score([_item(row) for row in rows], text_ranks, vector_ranks, query, now)
            await self._reads(
                conn, ctx, [r.item for r in results], query.bot_id, query.run_id, recall_at=now
            )
            if query.touch and results:
                await conn.execute(_TOUCH, [entry.item.id for entry in results], now)
        return results

    @tenant_query
    async def search(
        self,
        ctx: TenantContext,
        text: str,
        *,
        limit: int = 20,
        at: datetime | None = None,
        bot_id: UUID | None = None,
    ) -> list[MemoryItem]:
        if not text.strip() or len(text) > 500 or not 1 <= limit <= 100:
            raise InvalidMemory
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_SEARCH, text, limit, at, bot_id)
            items = [_item(row) for row in rows]
            await self._reads(conn, ctx, items, bot_id)
            return items
