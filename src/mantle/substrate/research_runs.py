"""Run extension store (0066). Every statement is fixed; values are parameters."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .registry import tenant_query
from .research_audit import audit_change
from .research_changes import ResearchChanges
from .research_runs_protocol import RunInfo, RunNotFound, check_run_change

_R = (
    "experiment_id,variant_id,queue_item_id,launched_by,snapshot,end_reason,end_note,outcome,"
    "outcome_note,stop_rule_id,updated_at,xmin::text::bigint AS stamp"
)
_LOCK_RUN = "SELECT id FROM public.experiments WHERE owner_id=$1 AND id=$2 FOR UPDATE"
_QUEUE_LINK = """
    SELECT q.id FROM public.research_queue_items q
    JOIN public.research_variants v ON v.owner_id=q.owner_id AND v.id=q.variant_id
    JOIN public.research_ideas i ON i.owner_id=q.owner_id AND i.id=v.idea_id AND i.scope_id=q.scope_id
    WHERE q.owner_id=$1 AND q.id=$2 AND q.variant_id=$3
      AND q.state IN ('dispatching','running') AND (q.run_id=$4 OR (q.run_id IS NULL AND $5::bool))
    FOR SHARE OF q
"""
_QUEUE_SCOPE = "SELECT scope_id FROM public.research_queue_items WHERE owner_id=$1 AND id=$2"
_GET = "SELECT " + _R + " FROM public.research_runs WHERE owner_id=$1 AND experiment_id=$2"
_FOR = (
    "SELECT " + _R + " FROM public.research_runs WHERE owner_id=$1 AND variant_id=$2"
    " ORDER BY updated_at DESC LIMIT 500"
)
_FOR_MANY = (
    "SELECT " + _R + " FROM (SELECT r.*, r.xmin, pg_catalog.row_number() OVER"
    " (PARTITION BY variant_id ORDER BY updated_at DESC) AS place FROM public.research_runs r"
    " WHERE owner_id=$1 AND variant_id=ANY($2::uuid[])) AS ranked"
    " WHERE place<=$3 ORDER BY pg_catalog.array_position($2::uuid[],variant_id),place"
)
_OPEN = (
    "SELECT " + _R + " FROM public.research_runs WHERE owner_id=$1 AND end_reason IS NULL"
    " ORDER BY updated_at, experiment_id LIMIT 500"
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


def _revision(at: datetime | None) -> int:
    if at is None:
        return 0
    delta = at - datetime(1970, 1, 1, tzinfo=UTC)
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def _run_audit(old: RunInfo | None, saved: RunInfo, stamp: int) -> tuple[str, JsonObject | None]:
    previous = old or RunInfo(saved.experiment_id)
    if saved.end_reason is not None and previous.end_reason is None:
        if saved.end_reason.startswith("stopped_by_"):
            return "research.run.stop", None
        return "research.run.finish", None
    if (previous.outcome, previous.outcome_note) != (saved.outcome, saved.outcome_note) and replace(
        saved,
        outcome=previous.outcome,
        outcome_note=previous.outcome_note,
        updated_at=previous.updated_at,
    ) == previous:
        # The run extension has no revision column. Keep the row stamp private
        # and compare it along with the timestamp, including on a frozen clock.
        inverse: JsonObject = {"outcome": previous.outcome, "stamp": stamp}
        if previous.outcome_note:
            inverse["outcome_note"] = previous.outcome_note
        return "research.run.outcome", inverse
    return ("research.run.register" if old is None else "research.run.update"), None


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
    async def for_variants(
        self, ctx: TenantContext, variant_ids: list[UUID], each: int
    ) -> list[RunInfo]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_FOR_MANY, ctx.user_id, variant_ids, each)
        return [_info(r) for r in rows]

    @tenant_query
    async def open_runs(self, ctx: TenantContext) -> list[RunInfo]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_info(r) for r in await conn.fetch(_OPEN, ctx.user_id)]

    @tenant_query
    async def save(self, ctx: TenantContext, info: RunInfo, now: datetime) -> RunInfo:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            # Lock in the same order as undo, including the first annotation
            # when the extension row does not exist yet.
            if not await conn.fetchval(_LOCK_RUN, ctx.user_id, info.experiment_id):
                raise RunNotFound
            before = await conn.fetchrow(_GET, ctx.user_id, info.experiment_id)
            old = _info(before) if before else None
            check_run_change(old, info)
            if info.queue_item_id is not None and (old is None or old.queue_item_id is None):
                if not await conn.fetchval(
                    _QUEUE_LINK,
                    ctx.user_id,
                    info.queue_item_id,
                    info.variant_id,
                    info.experiment_id,
                    old is None,
                ):
                    raise RunNotFound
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
            saved = _info(row)
            action, inverse = _run_audit(old, saved, row["stamp"])
            scope = None
            if info.variant_id is not None:
                scope = await self._variant_scope(ctx, unit, info.variant_id)
            elif info.queue_item_id is not None:
                scope = await conn.fetchval(_QUEUE_SCOPE, ctx.user_id, info.queue_item_id)
            owner_scope = scope or f"user:{ctx.user_id}"
            await audit_change(
                self._db,
                conn,
                ctx,
                action,
                info.experiment_id,
                owner_scope,
                before=_revision(old.updated_at if old else None),
                after=_revision(saved.updated_at),
                inverse=inverse,
            )
            if (
                scope is not None
                and info.end_reason is not None
                and (before is None or before["end_reason"] is None)
            ):
                await self._changed(
                    ctx,
                    unit,
                    scope,
                    "research.run.ended",
                    info.experiment_id,
                    end_reason=info.end_reason,
                )
        return saved
