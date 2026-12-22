"""Automatic handling store (0071). Fixed statements only."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .inbox_delivery import schedule_notice
from .registry import tenant_query
from .research_audit import audit_change
from .research_auto_protocol import (
    AutoConflict,
    AutoNotFound,
    AutoNotice,
    AutoRule,
    Firing,
    StopRequest,
    StopState,
    check_rule,
    notice_baseline,
)
from .research_changes import ResearchChanges

_R = "id,scope_id,name,trigger,actions,template,cooldown_s,max_per_day,enabled,version"
_R_LIST = (
    "SELECT "
    + _R
    + " FROM public.research_auto_rules WHERE owner_id=$1 AND scope_id=$2 ORDER BY created_at, id LIMIT 100"
)
_R_NEW = (
    "INSERT INTO public.research_auto_rules(owner_kind,owner_id,id,scope_id,name,trigger,actions,template,"
    "cooldown_s,max_per_day,enabled,created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$11)"
    " RETURNING " + _R
)
_R_SET = (
    "UPDATE public.research_auto_rules SET name=$3,trigger=$4,actions=$5,cooldown_s=$6,max_per_day=$7,enabled=$8,"
    "updated_at=$9,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$10 RETURNING " + _R
)
_R_SCOPE = "SELECT scope_id FROM public.research_auto_rules WHERE owner_id=$1 AND id=$2"
_R_VER = "SELECT version FROM public.research_auto_rules WHERE owner_id=$1 AND id=$2"
_R_DEL = (
    "DELETE FROM public.research_auto_rules WHERE owner_id=$1 AND id=$2"
    " AND ($3::integer IS NULL OR version=$3) RETURNING scope_id,version"
)

_F = "id,rule_id,event_id,dedupe_key,outcome,actions,run_id,created_at"
_F_NEW = (
    "INSERT INTO public.research_auto_firings(owner_kind,owner_id,id,rule_id,event_id,dedupe_key,outcome,actions,"
    "run_id,created_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT DO NOTHING RETURNING "
    + _F
)
_F_FINISH = (
    "UPDATE public.research_auto_firings SET outcome=$3,actions=$4"
    " WHERE owner_id=$1 AND id=$2 AND outcome='failed' AND actions=$5::jsonb RETURNING " + _F
)
_F_LIST = (
    "SELECT " + _F + " FROM public.research_auto_firings WHERE owner_id=$1"
    " AND ($2::uuid IS NULL OR rule_id=$2) AND ($3::uuid IS NULL OR run_id=$3)"
    " AND ($4::timestamptz IS NULL OR created_at>=$4) ORDER BY created_at DESC LIMIT $5"
)

# Keep the action filter in step with notice_baseline. Only expose a run link when
# the full run -> variant -> idea path proves that it belongs to the rule's project.
_NOTICES = """
    SELECT f.id AS firing_id, f.rule_id, r.scope_id, f.created_at, n.baseline,
           CASE WHEN i.id IS NOT NULL THEN f.run_id END AS run_id
      FROM public.research_auto_firings f
      JOIN public.research_auto_rules r
        ON r.owner_id=f.owner_id AND r.owner_kind=f.owner_kind AND r.id=f.rule_id
      JOIN public.scopes s
        ON s.owner_id=r.owner_id AND s.owner_kind=r.owner_kind AND s.id=r.scope_id
       AND s.kind='project' AND s.status='active'
      JOIN LATERAL (
        SELECT bool_or(a->>'do'='propose_baseline') AS baseline
          FROM jsonb_array_elements(f.actions) a
         WHERE a->>'do' IN ('notify','propose_baseline')
           AND a->'ok'='true'::jsonb AND NOT (a ? 'skipped')
      ) n ON n.baseline IS NOT NULL
      LEFT JOIN public.research_runs u
        ON u.owner_id=f.owner_id AND u.owner_kind=f.owner_kind AND u.experiment_id=f.run_id
      LEFT JOIN public.research_variants v
        ON v.owner_id=u.owner_id AND v.owner_kind=u.owner_kind AND v.id=u.variant_id
      LEFT JOIN public.research_ideas i
        ON i.owner_id=v.owner_id AND i.owner_kind=v.owner_kind AND i.id=v.idea_id
       AND i.scope_id=r.scope_id
     WHERE f.owner_id=$1 AND ($2::text IS NULL OR r.scope_id=$2)
       AND f.created_at >= $3 AND f.outcome IN ('done','needs_approval')
     ORDER BY f.created_at DESC, f.id DESC LIMIT $4
"""

_S = "id,scope_id,run_id,queue_item_id,reason,requested_by,state,device_id,version,created_at"
_S_NEW = (
    "INSERT INTO public.research_stop_requests(owner_kind,owner_id,id,scope_id,run_id,queue_item_id,device_id,"
    "reason,requested_by,state,created_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING "
    + _S
)
_S_LIST = (
    "SELECT " + _S + " FROM public.research_stop_requests WHERE owner_id=$1"
    " AND ($2::text IS NULL OR scope_id=$2) AND state=ANY($3::text[]) ORDER BY created_at DESC LIMIT 200"
)
_S_SET = (
    "UPDATE public.research_stop_requests SET state=$3,version=version+1 WHERE owner_id=$1 AND id=$2"
    " AND version=$4 AND ((state='requested' AND $3 IN ('approved','rejected'))"
    " OR (state='approved' AND $3='delivered')) RETURNING " + _S
)
_S_VER = "SELECT version FROM public.research_stop_requests WHERE owner_id=$1 AND id=$2"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _rule(r: asyncpg.Record) -> AutoRule:
    return AutoRule(
        r["id"],
        r["scope_id"],
        r["name"],
        _json(r["trigger"]) or {},
        tuple(_json(r["actions"]) or ()),
        r["template"],
        r["cooldown_s"],
        r["max_per_day"],
        r["enabled"],
        r["version"],
    )


def _firing(r: asyncpg.Record) -> Firing:
    return Firing(
        r["id"],
        r["rule_id"],
        r["event_id"],
        r["dedupe_key"],
        r["outcome"],
        tuple(_json(r["actions"]) or ()),
        r["run_id"],
        r["created_at"],
    )


def _stop(r: asyncpg.Record) -> StopRequest:
    return StopRequest(
        r["id"],
        r["scope_id"],
        r["run_id"],
        r["queue_item_id"],
        r["reason"],
        _json(r["requested_by"]) or {},
        r["state"],
        r["device_id"],
        r["version"],
        r["created_at"],
    )


async def _conflict(conn: Any, sql: str, owner: UUID, key: UUID) -> Exception:
    current = await conn.fetchval(sql, owner, key)
    return AutoNotFound() if current is None else AutoConflict(current)


class PostgresAutoStore(ResearchChanges):
    @tenant_query
    async def rules(self, ctx: TenantContext, scope_id: str) -> list[AutoRule]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_rule(r) for r in await conn.fetch(_R_LIST, ctx.user_id, scope_id)]

    @tenant_query
    async def save_rule(
        self, ctx: TenantContext, rule: AutoRule, now: datetime, *, expected: int | None = None
    ) -> AutoRule:
        check_rule(rule)
        actions = [dict(a) for a in rule.actions]
        async with self._db.tenant_transaction(ctx) as conn:
            if expected is None:
                row = await conn.fetchrow(
                    _R_NEW,
                    ctx.user_id,
                    rule.id,
                    rule.scope_id,
                    rule.name,
                    dict(rule.trigger),
                    actions,
                    rule.template,
                    rule.cooldown_s,
                    rule.max_per_day,
                    rule.enabled,
                    now,
                )
            else:
                row = await conn.fetchrow(
                    _R_SET,
                    ctx.user_id,
                    rule.id,
                    rule.name,
                    dict(rule.trigger),
                    actions,
                    rule.cooldown_s,
                    rule.max_per_day,
                    rule.enabled,
                    now,
                    expected,
                )
                if row is None:
                    raise await _conflict(conn, _R_VER, ctx.user_id, rule.id)
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.auto_rule.write",
                row["id"],
                row["scope_id"],
                before=row["version"] - 1,
                after=row["version"],
            )
        return _rule(row)

    @tenant_query
    async def delete_rule(
        self, ctx: TenantContext, rule_id: UUID, *, expected: int | None = None
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_R_DEL, ctx.user_id, rule_id, expected)
            if row is None:
                raise await _conflict(conn, _R_VER, ctx.user_id, rule_id)
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.auto_rule.delete",
                rule_id,
                row["scope_id"],
                before=row["version"],
                after=0,
            )

    @tenant_query
    async def record(self, ctx: TenantContext, firing: Firing, now: datetime) -> Firing | None:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                row = await conn.fetchrow(
                    _F_NEW,
                    ctx.user_id,
                    firing.id,
                    firing.rule_id,
                    firing.event_id,
                    firing.dedupe_key[:300],
                    firing.outcome,
                    [dict(a) for a in firing.actions],
                    firing.run_id,
                    now,
                )
            except asyncpg.ForeignKeyViolationError:
                raise AutoNotFound from None
        return _firing(row) if row else None

    @tenant_query
    async def finish_firing(self, ctx: TenantContext, result: Firing) -> Firing:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(
                _F_FINISH,
                ctx.user_id,
                result.id,
                result.outcome,
                [dict(a) for a in result.actions],
                [{"interrupted": True}],
            )
            if row is None:
                raise AutoNotFound
            saved = _firing(row)
            scope = await conn.fetchval(_R_SCOPE, ctx.user_id, saved.rule_id)
            if scope is None:
                raise AutoNotFound
            await audit_change(self._db, conn, ctx, "research.auto.fired", saved.id, scope)
            await self._changed(ctx, unit, scope, "research.auto.fired", saved.id)
            if notice_baseline(saved) is not None:
                assert saved.created_at is not None
                await schedule_notice(self._db, unit, saved.created_at, "research", saved.id)
            return saved

    @tenant_query
    async def firings(
        self,
        ctx: TenantContext,
        *,
        rule_id: UUID | None = None,
        run_id: UUID | None = None,
        since: datetime | None = None,
        limit: int = 200,
    ) -> list[Firing]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _F_LIST, ctx.user_id, rule_id, run_id, since, max(1, min(limit, 1000))
            )
        return [_firing(r) for r in rows]

    @tenant_query
    async def notices(
        self, ctx: TenantContext, *, scope_id: str | None, since: datetime, limit: int = 1000
    ) -> list[AutoNotice]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _NOTICES, ctx.user_id, scope_id, since, max(1, min(limit, 1000))
            )
        return [
            AutoNotice(
                r["scope_id"],
                r["firing_id"],
                r["rule_id"],
                r["created_at"],
                r["run_id"],
                r["baseline"],
            )
            for r in rows
        ]

    @tenant_query
    async def request_stop(
        self, ctx: TenantContext, stop: StopRequest, now: datetime
    ) -> StopRequest:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                row = await conn.fetchrow(
                    _S_NEW,
                    ctx.user_id,
                    stop.id,
                    stop.scope_id,
                    stop.run_id,
                    stop.queue_item_id,
                    stop.device_id,
                    stop.reason[:1000],
                    dict(stop.requested_by),
                    stop.state,
                    now,
                )
            except asyncpg.ForeignKeyViolationError:
                raise AutoNotFound from None
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.stop.request",
                row["id"],
                row["scope_id"],
                after=row["version"],
            )
        return _stop(row)

    @tenant_query
    async def stops(
        self,
        ctx: TenantContext,
        *,
        scope_id: str | None = None,
        states: tuple[str, ...] = ("requested", "approved"),
    ) -> list[StopRequest]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [
                _stop(r) for r in await conn.fetch(_S_LIST, ctx.user_id, scope_id, list(states))
            ]

    @tenant_query
    async def set_stop(
        self, ctx: TenantContext, stop_id: UUID, state: StopState, expected: int
    ) -> StopRequest:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_S_SET, ctx.user_id, stop_id, state, expected)
            if row is None:
                raise await _conflict(conn, _S_VER, ctx.user_id, stop_id)
            action = {
                "approved": "research.stop.approve",
                "rejected": "research.stop.reject",
                "delivered": "research.stop.deliver",
            }[row["state"]]
            await audit_change(
                self._db,
                conn,
                ctx,
                action,
                row["id"],
                row["scope_id"],
                before=expected,
                after=row["version"],
            )
        return _stop(row)
