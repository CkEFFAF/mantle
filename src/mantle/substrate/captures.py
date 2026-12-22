"""PostgreSQL capture store (0054). Every statement is fixed; values are parameters."""

import json
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .captures_protocol import (
    CAPTURE_TTL_DAYS,
    Capture,
    CaptureConflict,
    CaptureKind,
    CaptureNotFound,
    CaptureSource,
    CaptureState,
    Decider,
    InvalidCapture,
    RouteRule,
    RuleMatch,
    check_capture,
    check_rule,
)
from .database import Database
from .registry import tenant_query

_STATE = "CASE WHEN state='pending' AND expires_at<=$2 THEN 'expired' ELSE state END"
_CAPTURE = (
    "id,kind,text,proposal,quote,source,bot_id,trust,explicit," + _STATE + " AS state,"
    "result,decided_by,dedupe_key,expires_at,decided_at,version,created_at"
)
_CAPTURES = (
    "SELECT " + _CAPTURE + " FROM public.daily_captures WHERE owner_id=$1"
    " AND (" + _STATE + ")=ANY($3::text[]) AND (cardinality($4::text[])=0 OR kind=ANY($4::text[]))"
    " AND ($5::uuid IS NULL OR bot_id=$5) ORDER BY created_at DESC, id DESC LIMIT $6"
)
_CAPTURE_GET = "SELECT " + _CAPTURE + " FROM public.daily_captures WHERE owner_id=$1 AND id=$3"
_CAPTURE_EXPIRE = (
    "UPDATE public.daily_captures SET state='expired',version=version+1,updated_at=$2"
    " WHERE owner_id=$1 AND dedupe_key=$3 AND state='pending' AND expires_at<=$2"
)
_CAPTURE_NEW = (
    "INSERT INTO public.daily_captures(owner_kind,owner_id,id,kind,text,proposal,quote,source,"
    "bot_id,trust,explicit,state,dedupe_key,expires_at,created_at,updated_at)"
    " VALUES ('user',$1,$3,$4,$5,$6,$7,$8,$9,$10,$11,'pending',$12,$13,$2,$2)"
    " ON CONFLICT (owner_id,dedupe_key) WHERE state='pending' DO NOTHING RETURNING " + _CAPTURE
)
_CAPTURE_DUPLICATE = (
    "SELECT " + _CAPTURE + " FROM public.daily_captures"
    " WHERE owner_id=$1 AND dedupe_key=$3 AND state='pending'"
)
_CAPTURE_DECIDE = (
    "UPDATE public.daily_captures SET state=$4,decided_by=$5,decided_at=$6,"
    "proposal=coalesce($7,proposal),result=$8,version=version+1,updated_at=$2"
    " WHERE owner_id=$1 AND id=$3 AND version=$9 RETURNING " + _CAPTURE
)
_CAPTURE_VERSION = (
    "SELECT version," + _STATE + " AS state FROM public.daily_captures WHERE owner_id=$1 AND id=$3"
)
_PENDING = (
    "SELECT count(*) FROM public.daily_captures"
    " WHERE owner_id=$1 AND state='pending' AND expires_at>$2"
)

_RULE = "id,match,action,target,builtin,enabled,hits,last_hit_at,version,created_at"
_RULES = (
    "SELECT " + _RULE + " FROM public.daily_route_rules WHERE owner_id=$1"
    " ORDER BY builtin IS NULL, builtin, created_at, id LIMIT 200"
)
_RULE_NEW = (
    "INSERT INTO public.daily_route_rules(owner_kind,owner_id,id,match,action,target,builtin,"
    "enabled,created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$8) RETURNING " + _RULE
)
_RULE_SET = (
    "UPDATE public.daily_route_rules SET match=$3,action=$4,target=$5,enabled=$7,updated_at=$8,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$9"
    " AND builtin IS NOT DISTINCT FROM $6 RETURNING " + _RULE
)
_RULE_CURRENT = "SELECT version,builtin FROM public.daily_route_rules WHERE owner_id=$1 AND id=$2"
_RULE_DEL = (
    "DELETE FROM public.daily_route_rules WHERE owner_id=$1 AND id=$2 AND builtin IS NULL"
    " AND ($3::integer IS NULL OR version=$3) RETURNING id"
)
_RULE_HIT = (
    "UPDATE public.daily_route_rules SET hits=hits+1,last_hit_at=$3"
    " WHERE owner_id=$1 AND id=$2 RETURNING id"
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _capture(row: asyncpg.Record) -> Capture:
    data = dict(row)
    source = _json(data["source"]) or {}
    data["source"] = CaptureSource(
        source.get("kind", "conversation"), source.get("ref"), source.get("label")
    )
    data["proposal"] = _json(data["proposal"])
    data["result"] = _json(data["result"])
    return Capture(**data)


def _source_json(source: CaptureSource) -> dict[str, Any]:
    data: dict[str, Any] = {"kind": source.kind}
    if source.ref:
        data["ref"] = source.ref
    if source.label:
        data["label"] = source.label
    return data


def _match_json(match: RuleMatch) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if match.kind is not None:
        data["kind"] = match.kind
    if match.bot_id is not None:
        data["bot_id"] = str(match.bot_id)
    if match.source_kind is not None:
        data["source_kind"] = match.source_kind
    return data


def _rule(row: asyncpg.Record) -> RouteRule:
    data = dict(row)
    match = _json(data["match"]) or {}
    bot = match.get("bot_id")
    data["match"] = RuleMatch(
        match.get("kind"), UUID(bot) if bot else None, match.get("source_kind")
    )
    data["target"] = _json(data["target"])
    return RouteRule(**data)


class PostgresCaptureStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def captures(
        self,
        ctx: TenantContext,
        now: datetime,
        *,
        states: tuple[CaptureState, ...] = ("pending",),
        kinds: tuple[CaptureKind, ...] = (),
        bot_id: UUID | None = None,
        limit: int = 200,
    ) -> list[Capture]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _CAPTURES,
                ctx.user_id,
                now,
                list(states),
                list(kinds),
                bot_id,
                max(1, min(limit, 500)),
            )
        return [_capture(row) for row in rows]

    @tenant_query
    async def get_capture(self, ctx: TenantContext, capture_id: UUID, now: datetime) -> Capture:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_CAPTURE_GET, ctx.user_id, now, capture_id)
        if row is None:
            raise CaptureNotFound
        return _capture(row)

    @tenant_query
    async def add_capture(self, ctx: TenantContext, capture: Capture, now: datetime) -> Capture:
        check_capture(capture)
        expires = capture.expires_at or now + timedelta(days=CAPTURE_TTL_DAYS)
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(_CAPTURE_EXPIRE, ctx.user_id, now, capture.dedupe_key)
            try:
                row = await conn.fetchrow(
                    _CAPTURE_NEW,
                    ctx.user_id,
                    now,
                    capture.id,
                    capture.kind,
                    capture.text.strip(),
                    capture.proposal,
                    capture.quote.strip() if capture.quote else None,
                    _source_json(capture.source),
                    capture.bot_id,
                    capture.trust,
                    capture.explicit,
                    capture.dedupe_key,
                    expires,
                )
            except asyncpg.UniqueViolationError:
                raise CaptureConflict(1) from None
            except asyncpg.ForeignKeyViolationError:
                raise CaptureNotFound from None
            if row is None:
                row = await conn.fetchrow(_CAPTURE_DUPLICATE, ctx.user_id, now, capture.dedupe_key)
        assert row is not None
        return _capture(row)

    @tenant_query
    async def decide(
        self,
        ctx: TenantContext,
        capture_id: UUID,
        state: CaptureState,
        now: datetime,
        *,
        expected: int,
        decided_by: Decider = "user",
        proposal: JsonObject | None = None,
        result: JsonObject | None = None,
    ) -> Capture:
        reopen = state == "pending"
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                row = await conn.fetchrow(
                    _CAPTURE_DECIDE,
                    ctx.user_id,
                    now,
                    capture_id,
                    state,
                    None if reopen else decided_by,
                    None if reopen else now,
                    proposal,
                    None if reopen else result,
                    expected,
                )
            except asyncpg.UniqueViolationError:
                # Reopening while a newer pending capture holds the same dedupe key.
                raise CaptureConflict(expected) from None
            if row is None:
                current = await conn.fetchrow(_CAPTURE_VERSION, ctx.user_id, now, capture_id)
                if current is None:
                    raise CaptureNotFound
                raise CaptureConflict(current["version"], current["state"])
        return _capture(row)

    @tenant_query
    async def pending_count(self, ctx: TenantContext, now: datetime) -> int:
        async with self._db.tenant_transaction(ctx) as conn:
            return int(await conn.fetchval(_PENDING, ctx.user_id, now))

    @tenant_query
    async def rules(self, ctx: TenantContext) -> list[RouteRule]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_rule(row) for row in await conn.fetch(_RULES, ctx.user_id)]

    @tenant_query
    async def save_rule(
        self, ctx: TenantContext, rule: RouteRule, now: datetime, *, expected: int | None = None
    ) -> RouteRule:
        check_rule(rule)
        values = (_match_json(rule.match), rule.action, rule.target, rule.builtin, rule.enabled)
        async with self._db.tenant_transaction(ctx) as conn:
            if expected is None:
                try:
                    row = await conn.fetchrow(_RULE_NEW, ctx.user_id, rule.id, *values, now)
                except asyncpg.UniqueViolationError:
                    raise CaptureConflict(1) from None
            else:
                row = await conn.fetchrow(_RULE_SET, ctx.user_id, rule.id, *values, now, expected)
                if row is None:
                    current = await conn.fetchrow(_RULE_CURRENT, ctx.user_id, rule.id)
                    if current is None:
                        raise CaptureNotFound
                    if current["builtin"] != rule.builtin:
                        raise InvalidCapture("builtin")
                    raise CaptureConflict(current["version"])
        assert row is not None
        return _rule(row)

    @tenant_query
    async def delete_rule(
        self, ctx: TenantContext, rule_id: UUID, *, expected: int | None = None
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_RULE_DEL, ctx.user_id, rule_id, expected) is None:
                current = await conn.fetchrow(_RULE_CURRENT, ctx.user_id, rule_id)
                if current is None:
                    raise CaptureNotFound
                if current["builtin"] is not None:
                    raise InvalidCapture("builtin")
                raise CaptureConflict(current["version"])

    @tenant_query
    async def hit_rule(self, ctx: TenantContext, rule_id: UUID, now: datetime) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_RULE_HIT, ctx.user_id, rule_id, now) is None:
                raise CaptureNotFound
