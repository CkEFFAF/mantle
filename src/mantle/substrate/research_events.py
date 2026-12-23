"""Experiment event store (0067). Every statement is fixed; values are parameters."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .registry import tenant_query
from .research_audit import audit_change
from .research_changes import ResearchChanges
from .research_events_protocol import (
    MERGED_KINDS,
    ClassRule,
    Event,
    EventNotFound,
    check_event,
    check_rule,
)

_E = (
    "id,scope_id,kind,source,run_id,queue_item_id,device_id,seq,err_class,fingerprint,payload,"
    "stderr_ref,sources,created_at"
)
_GET = "SELECT " + _E + " FROM public.research_events WHERE owner_id=$1 AND id=$2"
_LOCK_RUN = "SELECT id FROM public.experiments WHERE owner_id=$1 AND id=$2 FOR NO KEY UPDATE"
_MERGE = (
    "UPDATE public.research_events SET sources=CASE WHEN $6=ANY(sources) THEN sources"
    " ELSE array_append(sources,$6) END, payload=$7::jsonb || payload,"
    " stderr_ref=coalesce(stderr_ref,$8)"
    " WHERE owner_id=$1 AND run_id=$2 AND kind=$3 AND coalesce(fingerprint,'')=coalesce($4,'')"
    " AND id<>$5 RETURNING " + _E
)
_NEW = (
    "INSERT INTO public.research_events(owner_kind,owner_id,id,scope_id,kind,source,run_id,"
    "queue_item_id,device_id,seq,err_class,fingerprint,payload,stderr_ref,sources,created_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,ARRAY[$5],$14)"
    " ON CONFLICT DO NOTHING RETURNING " + _E
)
_BY_RUN = (
    "SELECT " + _E + " FROM public.research_events WHERE owner_id=$1 AND run_id=$2"
    " AND ($3::text IS NULL OR kind=$3) AND ($5::text IS NULL OR scope_id=$5)"
    " ORDER BY CASE WHEN $6::bool THEN created_at END, seq, created_at, id LIMIT $4"
)
_BY_SCOPE = (
    "SELECT " + _E + " FROM public.research_events WHERE owner_id=$1"
    " AND ($2::text IS NULL OR scope_id=$2) AND ($3::text IS NULL OR kind=$3)"
    " ORDER BY created_at DESC, id LIMIT $4"
)
_BY_FP = (
    "SELECT " + _E + " FROM public.research_events WHERE owner_id=$1 AND scope_id=$2"
    " AND fingerprint=$3 AND kind='exp.run.error' ORDER BY created_at DESC LIMIT 50"
)
_PURGE = "DELETE FROM public.research_events WHERE owner_id=$1 AND created_at<$2"

_C = "id,scope_id,class,pattern,field,version"
_RULES = (
    "SELECT " + _C + " FROM public.research_error_classes WHERE owner_id=$1 AND scope_id=$2"
    " ORDER BY created_at, id LIMIT 200"
)
_RULE_SAVE = (
    "INSERT INTO public.research_error_classes(owner_kind,owner_id,id,scope_id,class,pattern,field,"
    "created_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7) ON CONFLICT (owner_id,owner_kind,id)"
    " DO UPDATE SET class=$4,pattern=$5,field=$6,version=public.research_error_classes.version+1"
    " RETURNING " + _C
)
_RULE_DEL = "DELETE FROM public.research_error_classes WHERE owner_id=$1 AND id=$2 RETURNING scope_id,version"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _event(r: asyncpg.Record) -> Event:
    return Event(
        r["id"],
        r["scope_id"],
        r["kind"],
        r["source"],
        r["run_id"],
        r["queue_item_id"],
        r["device_id"],
        r["seq"],
        r["err_class"],
        r["fingerprint"],
        _json(r["payload"]) or {},
        r["stderr_ref"],
        tuple(r["sources"]),
        r["created_at"],
    )


def _rule(r: asyncpg.Record) -> ClassRule:
    return ClassRule(r["id"], r["scope_id"], r["class"], r["pattern"], r["field"], r["version"])


class PostgresEventStore(ResearchChanges):
    @tenant_query
    async def add(self, ctx: TenantContext, event: Event, now: datetime) -> tuple[Event, bool]:
        check_event(event)
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            known = await conn.fetchrow(_GET, ctx.user_id, event.id)
            if known is not None:
                return _event(known), False
            if event.kind in MERGED_KINDS and event.run_id is not None:
                # Serialize merge-or-insert per run, including when no event exists yet.
                if await conn.fetchval(_LOCK_RUN, ctx.user_id, event.run_id) is None:
                    raise EventNotFound
                merged = await conn.fetchrow(
                    _MERGE,
                    ctx.user_id,
                    event.run_id,
                    event.kind,
                    event.fingerprint,
                    event.id,
                    event.source,
                    dict(event.payload),
                    event.stderr_ref,
                )
                if merged is not None:
                    return _event(merged), False
            try:
                row = await conn.fetchrow(
                    _NEW,
                    ctx.user_id,
                    event.id,
                    event.scope_id,
                    event.kind,
                    event.source,
                    event.run_id,
                    event.queue_item_id,
                    event.device_id,
                    event.seq,
                    event.err_class,
                    event.fingerprint,
                    dict(event.payload),
                    event.stderr_ref,
                    event.created_at or now,
                )
            except asyncpg.ForeignKeyViolationError:
                raise EventNotFound from None
            if row is None:
                row = await conn.fetchrow(_GET, ctx.user_id, event.id)
                if row is None:
                    raise EventNotFound
                return _event(row), False
            await self._changed(ctx, unit, row["scope_id"], row["kind"], row["id"])
        return _event(row), True

    @tenant_query
    async def events(
        self,
        ctx: TenantContext,
        *,
        run_id: UUID | None = None,
        scope_id: str | None = None,
        kind: str | None = None,
        limit: int = 200,
        timeline: bool = False,
    ) -> list[Event]:
        limit = max(1, min(limit, 1000))
        async with self._db.tenant_transaction(ctx) as conn:
            if run_id is not None:
                rows = await conn.fetch(
                    _BY_RUN, ctx.user_id, run_id, kind, limit, scope_id, timeline
                )
            else:
                rows = await conn.fetch(_BY_SCOPE, ctx.user_id, scope_id, kind, limit)
        return [_event(r) for r in rows]

    @tenant_query
    async def by_fingerprint(
        self, ctx: TenantContext, scope_id: str, fingerprint: str
    ) -> list[Event]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_event(r) for r in await conn.fetch(_BY_FP, ctx.user_id, scope_id, fingerprint)]

    @tenant_query
    async def purge(self, ctx: TenantContext, before: datetime) -> int:
        async with self._db.tenant_transaction(ctx) as conn:
            status = await conn.execute(_PURGE, ctx.user_id, before)
        return int(status.split()[-1])

    @tenant_query
    async def rules(self, ctx: TenantContext, scope_id: str) -> list[ClassRule]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_rule(r) for r in await conn.fetch(_RULES, ctx.user_id, scope_id)]

    @tenant_query
    async def save_rule(self, ctx: TenantContext, rule: ClassRule, now: datetime) -> ClassRule:
        check_rule(rule)
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _RULE_SAVE,
                ctx.user_id,
                rule.id,
                rule.scope_id,
                rule.err_class,
                rule.pattern,
                rule.field,
                now,
            )
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.error_class.write",
                row["id"],
                row["scope_id"],
                before=row["version"] - 1,
                after=row["version"],
            )
        return _rule(row)

    @tenant_query
    async def delete_rule(self, ctx: TenantContext, rule_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_RULE_DEL, ctx.user_id, rule_id)
            if row is None:
                raise EventNotFound
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.error_class.delete",
                rule_id,
                row["scope_id"],
                before=row["version"],
                after=0,
            )
