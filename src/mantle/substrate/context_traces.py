"""Persist context selection metadata under the owning run's lease and tenant."""

from datetime import datetime, timedelta
from uuid import UUID

from pydantic import TypeAdapter

from mantle.core.tenancy import TenantContext

from .context_protocol import ContextTrace, ContextTraceItem, MemoryUse
from .database import Database
from .registry import tenant_query
from .tasks_protocol import Run

_ITEMS = TypeAdapter(tuple[ContextTraceItem, ...])
_TTL = timedelta(days=30)
_LATEST_USE = """
    SELECT run_id, piece, created_at FROM public.context_traces
    CROSS JOIN LATERAL jsonb_array_elements(blocks) AS entry(piece)
    WHERE owner_kind = 'user' AND owner_id = $1 AND created_at > $2
      AND $3::uuid = ANY(used_item_ids) AND piece->>'id' = $3::uuid::text
      AND piece->>'kind' NOT IN ('episode', 'message', 'pin', 'plugin')
    ORDER BY created_at DESC, run_id DESC LIMIT 1
"""
_GET = """
    SELECT run_id, blocks, prefix_hash, tokens, created_at
    FROM public.context_traces WHERE owner_id = $1 AND run_id = $2 AND created_at > $3
"""
_SAVE = """
    INSERT INTO public.context_traces (owner_kind, owner_id, run_id, blocks, prefix_hash, tokens, created_at)
    SELECT owner_kind, owner_id, id, $4, $5, $6, $7 FROM public.runs
    WHERE owner_id = $1 AND id = $2 AND lease_epoch = $3 AND status = 'running'
      AND (($8::boolean AND lease_expires_at > $7) OR (NOT $8 AND lease_expires_at IS NULL))
    FOR NO KEY UPDATE
    ON CONFLICT (owner_id, run_id) DO UPDATE SET blocks = EXCLUDED.blocks,
      prefix_hash = EXCLUDED.prefix_hash, tokens = EXCLUDED.tokens, created_at = EXCLUDED.created_at
    RETURNING recalled_item_ids
"""
_RECALLED = """
    UPDATE public.memory_items SET recalled_runs = recalled_runs + 1
    WHERE owner_id=$1 AND owner_kind='user' AND id=ANY($2::uuid[]) AND status='active'
"""
_ACK_RECALL = """
    UPDATE public.context_traces SET recalled_item_ids = recalled_item_ids || $3::uuid[]
    WHERE owner_id=$1 AND run_id=$2
"""
_LOCK_USAGE = """
    SELECT c.blocks, c.used_item_ids, c.recalled_item_ids FROM public.context_traces AS c JOIN public.runs AS r
      ON (c.owner_kind, c.owner_id, c.run_id) = (r.owner_kind, r.owner_id, r.id)
    WHERE r.owner_id = $1 AND r.id = $2 AND r.lease_epoch = $3
      AND r.status = 'running' AND (r.lease_expires_at IS NULL OR r.lease_expires_at > $4)
    FOR NO KEY UPDATE OF r, c
"""
_MARK_MEMORIES = """
    UPDATE public.memory_items SET use_count = use_count + 1, last_used_at = GREATEST(last_used_at, $3),
      used_runs = used_runs + CASE WHEN id = ANY($4::uuid[]) THEN 1 ELSE 0 END
    WHERE owner_id = $1 AND owner_kind = 'user' AND id = ANY($2::uuid[])
      AND status IN ('active', 'archived')
"""
_MARK_EPISODES = """
    UPDATE public.episodes SET last_used_at = GREATEST(last_used_at, $3)
    WHERE owner_id = $1 AND owner_kind = 'user' AND id = ANY($2::uuid[])
      AND status IN ('active', 'archived')
"""
_ACK_USAGE = """
    UPDATE public.context_traces SET used_item_ids = used_item_ids || $3::uuid[]
    WHERE owner_id = $1 AND run_id = $2
"""


def _items(raw: object) -> tuple[ContextTraceItem, ...]:
    return _ITEMS.validate_json(raw) if isinstance(raw, str) else _ITEMS.validate_python(raw)


class PostgresContextTraceStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    @tenant_query
    async def get(self, ctx: TenantContext, run_id: UUID, now: datetime) -> ContextTrace | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, run_id, now - _TTL)
        if row is None:
            return None
        return ContextTrace(
            row["run_id"],
            _items(row["blocks"]),
            row["prefix_hash"],
            row["tokens"],
            row["created_at"],
        )

    @tenant_query
    async def latest_use(
        self, ctx: TenantContext, memory_id: UUID, now: datetime
    ) -> MemoryUse | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_LATEST_USE, ctx.user_id, now - _TTL, memory_id)
        if row is None:
            return None
        piece = TypeAdapter(ContextTraceItem).validate_python(row["piece"])
        return MemoryUse(row["run_id"], piece.block, piece.tokens, piece.score, row["created_at"])

    @tenant_query
    async def save(self, ctx: TenantContext, run: Run, trace: ContextTrace) -> bool:
        if trace.run_id != run.id:
            return False
        async with self._database.tenant_transaction(ctx) as conn:
            saved = await conn.fetchval(
                _SAVE,
                ctx.user_id,
                run.id,
                run.lease_epoch,
                _ITEMS.dump_python(trace.blocks, mode="json"),
                trace.prefix_hash,
                trace.tokens,
                trace.created_at,
                run.lease_expires_at is not None,
            )
            if saved is None:
                return False
            # The upsert has locked this run, including previously acknowledged blocks.
            recalled = {
                piece.id
                for piece in trace.blocks
                if piece.block == "recalled"
                and piece.kind not in ("episode", "message", "pin", "plugin")
            }
            fresh = sorted(recalled.difference(saved))
            if fresh:
                await conn.execute(_RECALLED, ctx.user_id, fresh)
                await conn.execute(_ACK_RECALL, ctx.user_id, run.id, fresh)
        return True

    @tenant_query
    async def mark_used(
        self, ctx: TenantContext, run: Run, item_ids: frozenset[UUID], now: datetime
    ) -> None:
        if not item_ids:
            return
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_LOCK_USAGE, ctx.user_id, run.id, run.lease_epoch, now)
            if row is None:
                return
            unseen = item_ids.difference(row["used_item_ids"])
            pieces = [item for item in _items(row["blocks"]) if item.id in unseen]
            memory_ids = sorted(
                {
                    item.id
                    for item in pieces
                    if item.kind not in ("episode", "message", "pin", "plugin")
                }
            )
            episode_ids = sorted({item.id for item in pieces if item.kind == "episode"})
            if memory_ids:
                await conn.execute(
                    _MARK_MEMORIES, ctx.user_id, memory_ids, now, row["recalled_item_ids"]
                )
            if episode_ids:
                await conn.execute(_MARK_EPISODES, ctx.user_id, episode_ids, now)
            if memory_ids or episode_ids:
                await conn.execute(_ACK_USAGE, ctx.user_id, run.id, memory_ids + episode_ids)


class PostgresContextRetention:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def purge(self, now: datetime) -> int:
        async with self._database.unscoped_transaction() as conn:
            return int(await conn.fetchval("SELECT admin.purge_context_traces($1)", now))
