"""Run extension store (0066). Every statement is fixed; values are parameters."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .registry import tenant_query
from .research_changes import ResearchChanges
from .research_runs_protocol import RunInfo, RunNotFound

_R = (
    "experiment_id,variant_id,queue_item_id,launched_by,snapshot,end_reason,end_note,outcome,"
    "outcome_note,stop_rule_id,updated_at"
)
_LOCK_RUN = "SELECT id FROM public.experiments WHERE owner_id=$1 AND id=$2 FOR UPDATE"
_QUEUE_SCOPE = "SELECT scope_id FROM public.research_queue_items WHERE owner_id=$1 AND id=$2"
_GET = "SELECT " + _R + " FROM public.research_runs WHERE owner_id=$1 AND experiment_id=$2"
_FOR = (
    "SELECT " + _R + " FROM public.research_runs WHERE owner_id=$1 AND variant_id=$2"
    " ORDER BY updated_at DESC LIMIT 500"
)
_SAVE = (
    "INSERT INTO public.research_runs(owner_kind,owner_id,experiment_id,variant_id,queue_item_id,"
    "launched_by,snapshot,end_reason,end_note,outcome,outcome_note,stop_rule_id,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)"
    " ON CONFLICT (owner_id,owner_kind,experiment_id) DO UPDATE SET variant_id=$3,queue_item_id=$4,"
    "launched_by=$5,snapshot=$6,end_reason=$7,end_note=$8,outcome=$9,outcome_note=$10,"
    "stop_rule_id=$11,updated_at=$12 RETURNING " + _R
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _info(r: asyncpg.Record) -> RunInfo:
    return RunInfo(
        r["experiment_id"],
        r["variant_id"],
        r["queue_item_id"],
        _json(r["launched_by"]) or {},
        _json(r["snapshot"]) or {},
        r["end_reason"],
        r["end_note"],
        r["outcome"],
        r["outcome_note"],
        r["stop_rule_id"],
        r["updated_at"],
    )


class PostgresRunInfoStore(ResearchChanges):
    @tenant_query
    async def get(self, ctx: TenantContext, experiment_id: UUID) -> RunInfo:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, experiment_id)
        if row is None:
            raise RunNotFound
        return _info(row)

    @tenant_query
    async def for_variant(self, ctx: TenantContext, variant_id: UUID) -> list[RunInfo]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_info(r) for r in await conn.fetch(_FOR, ctx.user_id, variant_id)]

    @tenant_query
    async def save(self, ctx: TenantContext, info: RunInfo, now: datetime) -> RunInfo:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            before = None
            if info.end_reason is not None:
                # Serialize first completion even if the extension row does not exist yet.
                await conn.fetchval(_LOCK_RUN, ctx.user_id, info.experiment_id)
                before = await conn.fetchrow(_GET, ctx.user_id, info.experiment_id)
            try:
                row = await conn.fetchrow(
                    _SAVE,
                    ctx.user_id,
                    info.experiment_id,
                    info.variant_id,
                    info.queue_item_id,
                    dict(info.launched_by),
                    dict(info.snapshot),
                    info.end_reason,
                    info.end_note,
                    info.outcome,
                    info.outcome_note,
                    info.stop_rule_id,
                    now,
                )
            except asyncpg.ForeignKeyViolationError:
                raise RunNotFound from None
            assert row is not None
            if info.end_reason is not None and (before is None or before["end_reason"] is None):
                scope = None
                if info.variant_id is not None:
                    scope = await self._variant_scope(ctx, unit, info.variant_id)
                elif info.queue_item_id is not None:
                    scope = await conn.fetchval(_QUEUE_SCOPE, ctx.user_id, info.queue_item_id)
                if scope is not None:
                    await self._changed(
                        ctx,
                        unit,
                        scope,
                        "research.run.ended",
                        info.experiment_id,
                        end_reason=info.end_reason,
                    )
        return _info(row)
