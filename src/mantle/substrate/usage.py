"""PostgreSQL usage records, hourly totals, quota windows and usage limits."""

import json
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import cast
from uuid import UUID

import asyncpg
from pydantic import JsonValue

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext

from .channel_queue import count_activity
from .database import Database
from .events import PostgresEventLog
from .registry import tenant_query
from .usage_protocol import (
    HOSTED_DAILY_MICROUSD,
    DailyUsage,
    GroupBy,
    HostedPreference,
    HostedPreferenceConflict,
    HostedQuote,
    HostedTarget,
    HostedTargetUnavailable,
    LimitConflict,
    LimitDraft,
    LimitNotFound,
    LimitUnit,
    QuotaWindow,
    UsageEntry,
    UsageLimit,
    UsageTotal,
    WorkflowBudget,
    limit_event,
)

_RECORD = """
    INSERT INTO public.usage_records (
      ts, owner_kind, owner_id, account_id, account_kind, model, bot_id, scope_id, task_id,
      run_id, input_tokens, cached_tokens, output_tokens, reasoning_tokens, cost_estimate,
      currency, rate_period, latency_ms, first_token_ms, outcome, request_id,
      prompt_adapter, prompt_bytes
    ) VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16,
      $17, $18, $19, $20, $21, $22)
"""
_PROMPT_CALIBRATION = """
    SELECT prompt_adapter, pg_catalog.percentile_disc(0.2) WITHIN GROUP (
      ORDER BY prompt_bytes::double precision / input_tokens
    ) AS ratio
    FROM public.usage_records
    WHERE owner_kind = 'user' AND owner_id = $1 AND ts >= $2 AND ts < $3
      AND prompt_adapter IS NOT NULL AND prompt_bytes IS NOT NULL
      AND outcome = 'ok' AND input_tokens > 0
    GROUP BY prompt_adapter HAVING pg_catalog.count(*) >= 12
"""
_BUCKET = """
    INSERT INTO public.usage_hourly AS h (
      owner_kind, owner_id, hour, account_id, model, bot_id, scope_id, currency,
      input_tokens, cached_tokens, output_tokens, reasoning_tokens, cost, requests, errors
    ) VALUES ('user', $1, pg_catalog.date_trunc('hour', $2::timestamptz, 'UTC'), $3, $4, $5,
      $6, $7, $8, $9, $10, $11, COALESCE($12::numeric, 0), 1, $13)
    ON CONFLICT ON CONSTRAINT usage_hourly_bucket_key DO UPDATE SET
      input_tokens = h.input_tokens + EXCLUDED.input_tokens,
      cached_tokens = h.cached_tokens + EXCLUDED.cached_tokens,
      output_tokens = h.output_tokens + EXCLUDED.output_tokens,
      reasoning_tokens = h.reasoning_tokens + EXCLUDED.reasoning_tokens,
      cost = h.cost + EXCLUDED.cost,
      requests = h.requests + 1,
      errors = h.errors + EXCLUDED.errors
"""
_DAILY_USAGE = """
    SELECT (hour AT TIME ZONE 'UTC')::date AS day, scope_id, bot_id, model, currency,
           pg_catalog.sum(requests)::bigint AS requests,
           (pg_catalog.sum(input_tokens) + pg_catalog.sum(output_tokens))::bigint AS tokens,
           CASE WHEN currency IS NOT NULL THEN pg_catalog.sum(cost) END AS cost
    FROM public.usage_hourly
    WHERE owner_kind = 'user' AND owner_id = $1 AND hour >= $2 AND hour < $3
    GROUP BY 1, scope_id, bot_id, model, currency
"""
_TOTALS = """
    SELECT CASE $3::text
        WHEN 'bot' THEN bot_id::text
        WHEN 'project' THEN scope_id
        WHEN 'model' THEN model
        WHEN 'provider' THEN account_id::text
      END AS key,
      currency,
      pg_catalog.sum(input_tokens)::bigint AS input_tokens,
      pg_catalog.sum(cached_tokens)::bigint AS cached_tokens,
      pg_catalog.sum(output_tokens)::bigint AS output_tokens,
      pg_catalog.sum(reasoning_tokens)::bigint AS reasoning_tokens,
      pg_catalog.sum(requests)::bigint AS requests,
      pg_catalog.sum(errors)::bigint AS errors,
      pg_catalog.sum(cost) AS cost
    FROM public.usage_hourly
    WHERE hour >= $1 AND hour < $2 AND ($4::uuid IS NULL OR account_id = $4)
    GROUP BY 1, currency
"""
_OF_TASKS = """
    SELECT task_id, currency,
      pg_catalog.sum(input_tokens)::bigint AS input_tokens,
      pg_catalog.sum(cached_tokens)::bigint AS cached_tokens,
      pg_catalog.sum(output_tokens)::bigint AS output_tokens,
      pg_catalog.sum(reasoning_tokens)::bigint AS reasoning_tokens,
      pg_catalog.count(*) AS requests,
      pg_catalog.count(*) FILTER (WHERE outcome <> 'ok') AS errors,
      COALESCE(pg_catalog.sum(cost_estimate), 0) AS cost
    FROM public.usage_records
    WHERE owner_id = $1 AND ts >= $3 AND task_id = ANY($2::uuid[])
    GROUP BY task_id, currency
"""
_SPENT = """
    SELECT COALESCE(pg_catalog.sum(CASE $1::text
        WHEN 'tokens' THEN (input_tokens + output_tokens)::numeric
        WHEN 'requests' THEN requests::numeric
        ELSE CASE WHEN currency = $1::text THEN cost ELSE 0 END END), 0)
    FROM public.usage_hourly
    WHERE hour >= $2 AND hour < $3
      AND ($4::uuid IS NULL OR bot_id = $4)
      AND ($5::text IS NULL OR scope_id = $5)
      AND ($6::uuid IS NULL OR account_id = $6)
      AND ($7::text IS NULL OR model = $7)
"""
_WINDOWS = """
    SELECT account_id, kind, source, limit_value, used_value, unit, status, resets_at,
      observed_at, details
    FROM public.quota_windows ORDER BY account_id, kind, source
"""
_OBSERVE = """
    INSERT INTO public.quota_windows AS w (
      owner_kind, owner_id, account_id, kind, source, limit_value, used_value, unit, status,
      resets_at, observed_at, details
    ) VALUES ('user', $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
    ON CONFLICT (owner_id, account_id, kind, source) DO UPDATE SET
      limit_value = EXCLUDED.limit_value, used_value = EXCLUDED.used_value,
      unit = EXCLUDED.unit, status = EXCLUDED.status, resets_at = EXCLUDED.resets_at,
      observed_at = EXCLUDED.observed_at, details = EXCLUDED.details
    WHERE w.observed_at <= EXCLUDED.observed_at
"""
_LIMIT_COLUMNS = (
    "id, label, target, period, amount, unit, action, switch_profile, version, updated_at"
)
_LIMITS = f"SELECT {_LIMIT_COLUMNS} FROM public.usage_limits ORDER BY label, id"
_LIMIT_INSERT = f"""
    INSERT INTO public.usage_limits (
      id, owner_kind, owner_id, label, target, period, amount, unit, action, switch_profile,
      created_at, updated_at
    ) VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $10)
    RETURNING {_LIMIT_COLUMNS}
"""
_LIMIT_UPDATE = f"""
    UPDATE public.usage_limits SET label = $3, target = $4, period = $5, amount = $6,
      unit = $7, action = $8, switch_profile = $9, version = version + 1, updated_at = $10
    WHERE id = $1 AND version = $2
    RETURNING {_LIMIT_COLUMNS}
"""
_LIMIT_VERSION = "SELECT version FROM public.usage_limits WHERE id = $1"
_LIMIT_DELETE = "DELETE FROM public.usage_limits WHERE id = $1 RETURNING id"

_HOSTED_PREFERENCE = """
    SELECT account_id, model, version FROM public.hosted_model_preferences WHERE owner_id = $1
"""
_HOSTED_LOCK = """
    SELECT account_id, model, version FROM public.hosted_model_preferences
    WHERE owner_id = $1 FOR UPDATE
"""
_HOSTED_CREATE = """
    INSERT INTO public.hosted_model_preferences (owner_kind, owner_id, account_id, model, updated_at)
    VALUES ('user', $1, $2, $3, $4) ON CONFLICT (owner_id) DO NOTHING
    RETURNING version
"""
_HOSTED_UPDATE = """
    UPDATE public.hosted_model_preferences SET account_id = $2, model = $3,
      updated_at = $4
    WHERE owner_id = $1 AND version = $5 RETURNING version
"""
_HOSTED_SPENT = """
    SELECT COALESCE(pg_catalog.sum(COALESCE(settled_microusd, reserved_microusd)), 0)
    FROM public.hosted_model_reservations WHERE owner_id = $1 AND day = $2
"""
_HOSTED_RESERVE = """
    INSERT INTO public.hosted_model_reservations (owner_kind, owner_id, id, day, reserved_microusd)
    SELECT 'user'::public.owner_kind, $1, $2, $3, $4 FROM public.provider_accounts AS account
    WHERE account.owner_id = $1 AND account.id = $5 AND account.version = $6
      AND account.adapter = 'openai' AND account.status <> 'invalid'
      AND NOT EXISTS (
        SELECT FROM public.model_enablement
        WHERE owner_id = $1 AND account_id = $5 AND model = $7 AND NOT enabled
      )
      AND EXISTS (
        SELECT FROM admin.list_models() AS catalog
        WHERE catalog.adapter = account.adapter AND catalog.model = $7
          AND catalog.info->'json' = 'true'::jsonb AND catalog.info->'hosted_fallback' = $8::jsonb
      )
    ON CONFLICT (owner_id, id) DO NOTHING RETURNING id
"""
_HOSTED_SETTLE = """
    UPDATE public.hosted_model_reservations SET settled_microusd = $3
    WHERE owner_id = $1 AND id = $2 AND settled_microusd IS NULL
      AND $3 BETWEEN 0 AND reserved_microusd RETURNING id
"""


def _json(value: object) -> object:
    return json.loads(value) if isinstance(value, str) else value


def _limit(row: asyncpg.Record) -> UsageLimit:
    return UsageLimit(
        id=row["id"],
        label=row["label"],
        target=cast(dict[str, str], _json(row["target"])),
        period=row["period"],
        amount=row["amount"],
        unit=row["unit"],
        action=row["action"],
        switch_profile=row["switch_profile"],
        version=row["version"],
        updated_at=row["updated_at"],
    )


def _uuid(value: str | None) -> UUID | None:
    return None if value is None else UUID(value)


def _hosted_preference(row: asyncpg.Record | None) -> HostedPreference:
    if row is None:
        return HostedPreference()
    target = None if row["account_id"] is None else HostedTarget(row["account_id"], row["model"])
    return HostedPreference(target, row["version"])


def _merged(rows: Iterable[tuple[str | None, asyncpg.Record]]) -> list[UsageTotal]:
    """One total per key; the rows of a key differ in their currency."""
    merged: dict[str | None, UsageTotal] = {}
    for key, row in rows:
        before = merged.get(key)
        cost = dict(before.cost) if before else {}
        if row["currency"] is not None:
            cost[row["currency"]] = cost.get(row["currency"], Decimal(0)) + row["cost"]
        merged[key] = UsageTotal(
            key,
            (before.input_tokens if before else 0) + row["input_tokens"],
            (before.cached_tokens if before else 0) + row["cached_tokens"],
            (before.output_tokens if before else 0) + row["output_tokens"],
            (before.reasoning_tokens if before else 0) + row["reasoning_tokens"],
            (before.requests if before else 0) + row["requests"],
            (before.errors if before else 0) + row["errors"],
            cost,
        )
    return sorted(merged.values(), key=lambda total: total.key or "")


class PostgresUsageStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    @tenant_query
    async def hosted_preference(self, ctx: TenantContext) -> HostedPreference:
        async with self._database.tenant_transaction(ctx) as conn:
            return _hosted_preference(await conn.fetchrow(_HOSTED_PREFERENCE, ctx.user_id))

    @tenant_query
    async def set_hosted_preference(
        self, ctx: TenantContext, target: HostedTarget | None, version: int, now: datetime
    ) -> HostedPreference:
        account_id, model = (None, None) if target is None else (target.account_id, target.model)
        try:
            async with self._database.tenant_transaction(ctx) as conn:
                if version == 0:
                    changed = await conn.fetchval(
                        _HOSTED_CREATE, ctx.user_id, account_id, model, now
                    )
                else:
                    changed = await conn.fetchval(
                        _HOSTED_UPDATE, ctx.user_id, account_id, model, now, version
                    )
                if changed is None:
                    current = await conn.fetchrow(_HOSTED_PREFERENCE, ctx.user_id)
                    raise HostedPreferenceConflict(_hosted_preference(current).version)
                return HostedPreference(target, changed)
        except asyncpg.ForeignKeyViolationError:
            raise HostedTargetUnavailable from None

    @tenant_query
    async def hosted_spent(self, ctx: TenantContext, day: date) -> int:
        async with self._database.tenant_transaction(ctx) as conn:
            return int(await conn.fetchval(_HOSTED_SPENT, ctx.user_id, day))

    @tenant_query
    async def reserve_hosted(
        self,
        ctx: TenantContext,
        preference: HostedPreference,
        call_id: UUID,
        quote: HostedQuote,
        clock: Clock,
    ) -> datetime | None:
        target = preference.target
        if target is None or not 1 <= quote.maximum_microusd <= HOSTED_DAILY_MICROUSD:
            return None
        async with self._database.tenant_transaction(ctx) as conn:
            # Lock this user's preference through commit. Every process must see the same
            # reservations, and disabling or changing the target uses this row's lock too.
            row = await conn.fetchrow(_HOSTED_LOCK, ctx.user_id)
            if _hosted_preference(row) != preference:
                return None
            admitted_at = clock.now()
            day = admitted_at.astimezone(UTC).date()
            spent = await conn.fetchval(_HOSTED_SPENT, ctx.user_id, day)
            if spent + quote.maximum_microusd > HOSTED_DAILY_MICROUSD:
                return None
            saved = await conn.fetchval(
                _HOSTED_RESERVE,
                ctx.user_id,
                call_id,
                day,
                quote.maximum_microusd,
                target.account_id,
                quote.account_version,
                target.model,
                quote.catalog_price,
            )
            return admitted_at if saved is not None else None

    @tenant_query
    async def settle_hosted(self, ctx: TenantContext, call_id: UUID, micros: int) -> bool:
        if not 0 <= micros <= HOSTED_DAILY_MICROUSD:
            return False
        async with self._database.tenant_transaction(ctx) as conn:
            return await conn.fetchval(_HOSTED_SETTLE, ctx.user_id, call_id, micros) is not None

    @tenant_query
    async def workflow_budget(self, ctx: TenantContext, task_id: UUID) -> WorkflowBudget | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                """
                SELECT r.id, CASE WHEN r.budget_blocked OR r.ended_at IS NOT NULL THEN 0
                                 ELSE greatest(0,r.max_tokens-r.spent_tokens) END AS remaining
                FROM public.tasks t JOIN public.workflow_runs r
                  ON r.id=t.workflow_run_id AND r.owner_id=t.owner_id
                WHERE t.owner_id=$1 AND t.id=$2 AND r.max_tokens IS NOT NULL
            """,
                ctx.user_id,
                task_id,
            )
            return WorkflowBudget(row["id"], row["remaining"]) if row else None

    @tenant_query
    async def block_workflow_budget(self, ctx: TenantContext, run_id: UUID) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            await conn.execute(
                """
                UPDATE public.workflow_runs SET budget_blocked=true
                WHERE owner_id=$1 AND id=$2 AND ended_at IS NULL AND max_tokens IS NOT NULL
                  AND NOT budget_blocked
            """,
                ctx.user_id,
                run_id,
            )

    @tenant_query
    async def record(self, ctx: TenantContext, entry: UsageEntry) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            await conn.execute(
                _RECORD,
                entry.ts,
                ctx.user_id,
                entry.account_id,
                entry.account_kind,
                entry.model,
                entry.bot_id,
                entry.scope_id,
                entry.task_id,
                entry.run_id,
                entry.input_tokens,
                entry.cached_tokens,
                entry.output_tokens,
                entry.reasoning_tokens,
                entry.cost,
                entry.currency,
                entry.rate_period,
                entry.latency_ms,
                entry.first_token_ms,
                entry.outcome,
                entry.request_id,
                entry.prompt_adapter,
                entry.prompt_bytes,
            )
            if self._database.channels_enabled:
                await count_activity(
                    conn, ctx.user_id, requests=1, tokens=entry.input_tokens + entry.output_tokens
                )
            if entry.task_id and (tokens := entry.input_tokens + entry.output_tokens):
                await conn.execute(
                    """
                    UPDATE public.workflow_runs r SET spent_tokens=r.spent_tokens+$3
                    FROM public.tasks t WHERE t.owner_id=$1 AND t.id=$2
                      AND r.owner_id=t.owner_id AND r.id=t.workflow_run_id
                      AND r.max_tokens IS NOT NULL
                """,
                    ctx.user_id,
                    entry.task_id,
                    tokens,
                )
            await conn.execute(
                _BUCKET,
                ctx.user_id,
                entry.ts,
                entry.account_id,
                entry.model,
                entry.bot_id,
                entry.scope_id,
                entry.currency,
                entry.input_tokens,
                entry.cached_tokens,
                entry.output_tokens,
                entry.reasoning_tokens,
                entry.cost,
                0 if entry.outcome == "ok" else 1,
            )

    @tenant_query
    async def prompt_calibration(
        self, ctx: TenantContext, start: datetime, end: datetime
    ) -> dict[str, float]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_PROMPT_CALIBRATION, ctx.user_id, start, end)
        return {row["prompt_adapter"]: row["ratio"] for row in rows}

    @tenant_query
    async def daily_usage(
        self, ctx: TenantContext, start: datetime, end: datetime
    ) -> list[DailyUsage]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_DAILY_USAGE, ctx.user_id, start, end)
        return [
            DailyUsage(
                row["day"],
                row["scope_id"],
                row["bot_id"],
                row["model"],
                row["currency"],
                row["requests"],
                row["tokens"],
                row["cost"],
            )
            for row in rows
        ]

    @tenant_query
    async def totals(
        self,
        ctx: TenantContext,
        group_by: GroupBy | None,
        start: datetime,
        end: datetime,
        *,
        account_id: UUID | None = None,
    ) -> list[UsageTotal]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_TOTALS, start, end, group_by, account_id)
        return _merged((row["key"], row) for row in rows)

    @tenant_query
    async def of_tasks(
        self, ctx: TenantContext, task_ids: Sequence[UUID], since: datetime
    ) -> dict[UUID, UsageTotal]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_OF_TASKS, ctx.user_id, list(task_ids), since)
        found = _merged((str(row["task_id"]), row) for row in rows)
        return {UUID(total.key): total for total in found if total.key}

    @tenant_query
    async def spent(
        self,
        ctx: TenantContext,
        target: dict[str, str],
        unit: LimitUnit,
        start: datetime,
        end: datetime,
    ) -> Decimal:
        async with self._database.tenant_transaction(ctx) as conn:
            value = await conn.fetchval(
                _SPENT,
                unit,
                start,
                end,
                _uuid(target.get("bot")),
                target.get("project"),
                _uuid(target.get("account")),
                target.get("model"),
            )
        return Decimal(value)

    @tenant_query
    async def windows(self, ctx: TenantContext) -> list[QuotaWindow]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_WINDOWS)
        return [
            QuotaWindow(
                row["account_id"],
                row["kind"],
                row["source"],
                row["limit_value"],
                row["used_value"],
                row["unit"],
                row["status"],
                row["resets_at"],
                row["observed_at"],
                cast(dict[str, JsonValue], _json(row["details"])),
            )
            for row in rows
        ]

    @tenant_query
    async def observe(self, ctx: TenantContext, windows: list[QuotaWindow]) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            for window in windows:
                await conn.execute(
                    _OBSERVE,
                    ctx.user_id,
                    window.account_id,
                    window.kind,
                    window.source,
                    window.limit_value,
                    window.used_value,
                    window.unit,
                    window.status,
                    window.resets_at,
                    window.observed_at.astimezone(UTC),
                    window.details,
                )

    @tenant_query
    async def limits(self, ctx: TenantContext) -> list[UsageLimit]:
        async with self._database.tenant_transaction(ctx) as conn:
            return [_limit(row) for row in await conn.fetch(_LIMITS)]

    @tenant_query
    async def create_limit(
        self, ctx: TenantContext, draft: LimitDraft, now: datetime
    ) -> UsageLimit:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(
                _LIMIT_INSERT,
                draft.id,
                ctx.user_id,
                draft.label,
                draft.target,
                draft.period,
                draft.amount,
                draft.unit,
                draft.action,
                draft.switch_profile,
                now,
            )
            assert row is not None
            await self._events.append(
                ctx, limit_event(ctx, draft.id, "usage.limit_created"), uow=unit
            )
            return _limit(row)

    @tenant_query
    async def update_limit(
        self,
        ctx: TenantContext,
        limit_id: UUID,
        draft: LimitDraft,
        expected_version: int,
        now: datetime,
    ) -> UsageLimit:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(
                _LIMIT_UPDATE,
                limit_id,
                expected_version,
                draft.label,
                draft.target,
                draft.period,
                draft.amount,
                draft.unit,
                draft.action,
                draft.switch_profile,
                now,
            )
            if row is None:
                current = await conn.fetchval(_LIMIT_VERSION, limit_id)
                if current is None:
                    raise LimitNotFound
                raise LimitConflict(int(current))
            await self._events.append(
                ctx, limit_event(ctx, limit_id, "usage.limit_updated"), uow=unit
            )
            return _limit(row)

    @tenant_query
    async def delete_limit(self, ctx: TenantContext, limit_id: UUID) -> None:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            if await conn.fetchval(_LIMIT_DELETE, limit_id) is None:
                raise LimitNotFound
            await self._events.append(
                ctx, limit_event(ctx, limit_id, "usage.limit_deleted"), uow=unit
            )
