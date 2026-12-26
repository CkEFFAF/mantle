"""In-memory usage records, totals, quota windows and limits."""

from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext

from .events_fakes import InMemoryEventLog
from .usage_protocol import (
    HOSTED_DAILY_MICROUSD,
    Currency,
    DailyUsage,
    GroupBy,
    HostedPreference,
    HostedPreferenceConflict,
    HostedQuote,
    HostedTarget,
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


def _hour(ts: datetime) -> datetime:
    return ts.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _key(entry: UsageEntry, group_by: GroupBy | None) -> str | None:
    if group_by == "bot":
        return None if entry.bot_id is None else str(entry.bot_id)
    if group_by == "project":
        return entry.scope_id
    if group_by == "model":
        return entry.model
    if group_by == "provider":
        return str(entry.account_id)
    return None


def _matches(entry: UsageEntry, target: dict[str, str]) -> bool:
    return all(
        (key == "bot" and entry.bot_id == UUID(value))
        or (key == "project" and entry.scope_id == value)
        or (key == "account" and entry.account_id == UUID(value))
        or (key == "model" and entry.model == value)
        for key, value in target.items()
    )


def _merged(entries: Iterable[tuple[str | None, UsageEntry]]) -> list[UsageTotal]:
    merged: dict[str | None, UsageTotal] = {}
    for key, entry in entries:
        before = merged.get(key) or UsageTotal(key, 0, 0, 0, 0, 0, 0, {})
        cost = dict(before.cost)
        if entry.currency is not None and entry.cost is not None:
            cost[entry.currency] = cost.get(entry.currency, Decimal(0)) + entry.cost
        merged[key] = UsageTotal(
            key,
            before.input_tokens + entry.input_tokens,
            before.cached_tokens + entry.cached_tokens,
            before.output_tokens + entry.output_tokens,
            before.reasoning_tokens + entry.reasoning_tokens,
            before.requests + 1,
            before.errors + (entry.outcome != "ok"),
            cost,
        )
    return sorted(merged.values(), key=lambda total: total.key or "")


class InMemoryUsageStore:
    def __init__(self, events: InMemoryEventLog) -> None:
        self._events = events
        self.workflows: dict[tuple[UUID, UUID], WorkflowBudget] = {}
        self._entries: list[tuple[UUID, UsageEntry]] = []
        self._windows: dict[tuple[UUID, UUID, str, str], QuotaWindow] = {}
        self._limits: dict[UUID, tuple[UUID, UsageLimit]] = {}
        self._hosted_settings: dict[UUID, HostedPreference] = {}
        self._hosted_holds: dict[tuple[UUID, UUID], tuple[date, int, int | None]] = {}

    async def hosted_preference(self, ctx: TenantContext) -> HostedPreference:
        return self._hosted_settings.get(ctx.user_id, HostedPreference())

    async def set_hosted_preference(
        self, ctx: TenantContext, target: HostedTarget | None, version: int, now: datetime
    ) -> HostedPreference:
        current = await self.hosted_preference(ctx)
        if current.version != version:
            raise HostedPreferenceConflict(current.version)
        result = HostedPreference(target, version + 1)
        self._hosted_settings[ctx.user_id] = result
        return result

    async def hosted_spent(self, ctx: TenantContext, day: date) -> int:
        return sum(
            maximum if settled is None else settled
            for (owner, _), (started, maximum, settled) in self._hosted_holds.items()
            if owner == ctx.user_id and started == day
        )

    async def reserve_hosted(
        self,
        ctx: TenantContext,
        preference: HostedPreference,
        call_id: UUID,
        quote: HostedQuote,
        clock: Clock,
    ) -> datetime | None:
        key = ctx.user_id, call_id
        maximum = quote.maximum_microusd
        if (
            preference.target is None
            or preference != await self.hosted_preference(ctx)
            or not 1 <= maximum <= HOSTED_DAILY_MICROUSD
            or key in self._hosted_holds
        ):
            return None
        admitted_at = clock.now()
        day = admitted_at.astimezone(UTC).date()
        if await self.hosted_spent(ctx, day) + maximum > HOSTED_DAILY_MICROUSD:
            return None
        self._hosted_holds[key] = day, maximum, None
        return admitted_at

    async def settle_hosted(self, ctx: TenantContext, call_id: UUID, micros: int) -> bool:
        key = ctx.user_id, call_id
        pending = self._hosted_holds.get(key)
        if pending is None:
            return False
        day, maximum, settled = pending
        if settled is not None or not 0 <= micros <= maximum:
            return False
        self._hosted_holds[key] = day, maximum, micros
        return True

    def _own(self, ctx: TenantContext, start: datetime, end: datetime) -> list[UsageEntry]:
        return [
            entry
            for owner, entry in self._entries
            if owner == ctx.user_id and start <= _hour(entry.ts) < end
        ]

    async def workflow_budget(self, ctx: TenantContext, task_id: UUID) -> WorkflowBudget | None:
        return self.workflows.get((ctx.user_id, task_id))

    def _balance(self, ctx: TenantContext, run_id: UUID, remaining: int) -> None:
        for key, value in self.workflows.items():
            if key[0] == ctx.user_id and value.id == run_id:
                self.workflows[key] = WorkflowBudget(run_id, max(0, remaining))

    async def block_workflow_budget(self, ctx: TenantContext, run_id: UUID) -> None:
        self._balance(ctx, run_id, 0)

    async def record(self, ctx: TenantContext, entry: UsageEntry) -> None:
        self._entries.append((ctx.user_id, entry))
        if entry.task_id and (budget := await self.workflow_budget(ctx, entry.task_id)):
            self._balance(
                ctx, budget.id, budget.remaining - entry.input_tokens - entry.output_tokens
            )

    async def prompt_calibration(
        self, ctx: TenantContext, start: datetime, end: datetime
    ) -> dict[str, float]:
        ratios: dict[str, list[float]] = {}
        for owner, entry in self._entries:
            if (
                owner == ctx.user_id
                and start <= entry.ts < end
                and entry.prompt_adapter is not None
                and entry.prompt_bytes is not None
            ):
                ratios.setdefault(entry.prompt_adapter, []).append(
                    entry.prompt_bytes / entry.input_tokens
                )
        return {
            adapter: sorted(samples)[(len(samples) - 1) // 5]
            for adapter, samples in ratios.items()
            if len(samples) >= 12
        }

    async def daily_usage(
        self, ctx: TenantContext, start: datetime, end: datetime
    ) -> list[DailyUsage]:
        rows: dict[tuple[date, str | None, UUID | None, str, Currency | None], DailyUsage] = {}
        for entry in self._own(ctx, start, end):
            key = (
                _hour(entry.ts).date(),
                entry.scope_id,
                entry.bot_id,
                entry.model,
                entry.currency,
            )
            prev = rows.get(key)
            cost = entry.cost
            if cost is not None and prev is not None and prev.cost is not None:
                cost += prev.cost
            rows[key] = DailyUsage(
                *key,
                (prev.requests if prev else 0) + 1,
                (prev.tokens if prev else 0) + entry.input_tokens + entry.output_tokens,
                cost,
            )
        return list(rows.values())

    async def totals(
        self,
        ctx: TenantContext,
        group_by: GroupBy | None,
        start: datetime,
        end: datetime,
        *,
        account_id: UUID | None = None,
    ) -> list[UsageTotal]:
        return _merged(
            (_key(entry, group_by), entry)
            for entry in self._own(ctx, start, end)
            if account_id is None or entry.account_id == account_id
        )

    async def of_tasks(
        self, ctx: TenantContext, task_ids: Sequence[UUID], since: datetime
    ) -> dict[UUID, UsageTotal]:
        found = _merged(
            (str(entry.task_id), entry)
            for owner, entry in self._entries
            if owner == ctx.user_id and entry.ts >= since and entry.task_id in task_ids
        )
        return {UUID(total.key): total for total in found if total.key}

    async def spent(
        self,
        ctx: TenantContext,
        target: dict[str, str],
        unit: LimitUnit,
        start: datetime,
        end: datetime,
    ) -> Decimal:
        total = Decimal(0)
        for entry in self._own(ctx, start, end):
            if not _matches(entry, target):
                continue
            if unit == "tokens":
                total += entry.input_tokens + entry.output_tokens
            elif unit == "requests":
                total += 1
            elif entry.currency == unit and entry.cost is not None:
                total += entry.cost
        return total

    async def windows(self, ctx: TenantContext) -> list[QuotaWindow]:
        return sorted(
            (window for key, window in self._windows.items() if key[0] == ctx.user_id),
            key=lambda w: (str(w.account_id), w.kind, w.source),
        )

    async def observe(self, ctx: TenantContext, windows: list[QuotaWindow]) -> None:
        for window in windows:
            key = (ctx.user_id, window.account_id, window.kind, window.source)
            before = self._windows.get(key)
            if before is None or before.observed_at <= window.observed_at:
                self._windows[key] = window

    async def limits(self, ctx: TenantContext) -> list[UsageLimit]:
        return sorted(
            (limit for owner, limit in self._limits.values() if owner == ctx.user_id),
            key=lambda limit: (limit.label, str(limit.id)),
        )

    async def create_limit(
        self, ctx: TenantContext, draft: LimitDraft, now: datetime
    ) -> UsageLimit:
        limit = UsageLimit(
            draft.id,
            draft.label,
            dict(draft.target),
            draft.period,
            draft.amount,
            draft.unit,
            draft.action,
            draft.switch_profile,
            1,
            now,
        )
        self._limits[draft.id] = (ctx.user_id, limit)
        await self._events.append(ctx, limit_event(ctx, draft.id, "usage.limit_created"))
        return limit

    def _mine(self, ctx: TenantContext, limit_id: UUID) -> UsageLimit:
        found = self._limits.get(limit_id)
        if found is None or found[0] != ctx.user_id:
            raise LimitNotFound
        return found[1]

    async def update_limit(
        self,
        ctx: TenantContext,
        limit_id: UUID,
        draft: LimitDraft,
        expected_version: int,
        now: datetime,
    ) -> UsageLimit:
        current = self._mine(ctx, limit_id)
        if current.version != expected_version:
            raise LimitConflict(current.version)
        limit = replace(
            current,
            label=draft.label,
            target=dict(draft.target),
            period=draft.period,
            amount=draft.amount,
            unit=draft.unit,
            action=draft.action,
            switch_profile=draft.switch_profile,
            version=current.version + 1,
            updated_at=now,
        )
        self._limits[limit_id] = (ctx.user_id, limit)
        await self._events.append(ctx, limit_event(ctx, limit_id, "usage.limit_updated"))
        return limit

    async def delete_limit(self, ctx: TenantContext, limit_id: UUID) -> None:
        self._mine(ctx, limit_id)
        del self._limits[limit_id]
        await self._events.append(ctx, limit_event(ctx, limit_id, "usage.limit_deleted"))
