"""Usage records, hourly totals, quota windows and user usage limits (m27 §2, §4.4)."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core import context
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext

from .events_protocol import EventActor, EventDraft
from .protocol import Owner

type Currency = Literal["usd", "cny"]
type RatePeriod = Literal["standard", "peak", "off_peak"]
type Outcome = Literal["ok", "error", "rate_limited", "cancelled"]
type WindowKind = Literal["rolling_5h", "daily", "weekly", "monthly", "balance", "rpm", "tpm"]
type WindowUnit = Literal["usd", "cny", "tokens", "requests", "percent"]
type WindowSource = Literal["provider", "mantle", "user"]
type WindowStatus = Literal["ok", "near", "limited"]
type GroupBy = Literal["bot", "project", "model", "provider"]
type LimitPeriod = Literal["day", "week", "month", "task"]
type LimitUnit = Literal["usd", "cny", "tokens", "requests"]
type LimitAction = Literal["warn", "ask", "pause", "switch"]
type TargetKind = Literal["bot", "project", "account", "model"]
TARGET_KINDS: tuple[TargetKind, ...] = ("bot", "project", "account", "model")
HOSTED_DAILY_MICROUSD = 500_000


class LimitNotFound(LookupError):
    """The limit does not exist or belongs to someone else."""


class LimitConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("Usage limit version conflict")
        self.current = current


class InvalidUsage(ValueError):
    """A usage record or limit breaks a documented constraint."""


class HostedPreferenceConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("Hosted fallback preference version conflict")
        self.current = current


class HostedTargetUnavailable(LookupError):
    """The provider account is no longer available to this user."""


@dataclass(frozen=True, slots=True)
class HostedTarget:
    account_id: UUID
    model: str


@dataclass(frozen=True, slots=True)
class HostedPreference:
    target: HostedTarget | None = None
    version: int = 0


@dataclass(frozen=True, slots=True)
class HostedQuote:
    maximum_microusd: int
    account_version: int
    catalog_price: JsonValue


@dataclass(frozen=True, slots=True)
class DailyUsage:
    """One UTC day, scope, Bot, model and currency. None currency means unpriced."""

    day: date
    scope_id: str | None
    bot_id: UUID | None
    model: str
    currency: Currency | None
    requests: int
    tokens: int
    cost: Decimal | None


@dataclass(frozen=True, slots=True)
class UsageEntry:
    """One model call, whatever its outcome. Cost is ``None`` when no price is known."""

    ts: datetime
    account_id: UUID
    account_kind: Literal["user", "instance"]
    model: str
    outcome: Outcome
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cost: Decimal | None = None
    currency: Currency | None = None
    rate_period: RatePeriod = "standard"
    bot_id: UUID | None = None
    scope_id: str | None = None
    task_id: UUID | None = None
    run_id: UUID | None = None
    latency_ms: int | None = None
    first_token_ms: int | None = None
    request_id: str | None = None
    prompt_adapter: str | None = None
    prompt_bytes: int | None = None

    def __post_init__(self) -> None:
        counts = (self.input_tokens, self.cached_tokens, self.output_tokens, self.reasoning_tokens)
        if (
            min(counts) < 0
            or not 1 <= len(self.model) <= 128
            or (self.cost is None) != (self.currency is None)
            or (self.cost is not None and self.cost < 0)
            or (self.scope_id is not None and len(self.scope_id) > 1024)
            or self.ts.utcoffset() is None
        ):
            raise InvalidUsage("Invalid usage record")
        if (self.prompt_adapter is None) != (self.prompt_bytes is None) or (
            self.prompt_bytes is not None
            and (
                not 0 < self.prompt_bytes <= 2_147_483_647
                or not 1 <= len(self.prompt_adapter or "") <= 64
                or self.input_tokens == 0
                or self.outcome != "ok"
            )
        ):
            raise InvalidUsage("Invalid prompt size sample")


@dataclass(frozen=True, slots=True)
class UsageTotal:
    key: str | None
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    reasoning_tokens: int
    requests: int
    errors: int
    cost: dict[str, Decimal]
    """Estimated cost per currency; calls without a known price add no cost."""


@dataclass(frozen=True, slots=True)
class QuotaWindow:
    account_id: UUID
    kind: WindowKind
    source: WindowSource
    limit_value: Decimal | None
    used_value: Decimal | None
    unit: WindowUnit
    status: WindowStatus
    resets_at: datetime | None
    observed_at: datetime
    details: dict[str, JsonValue] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LimitDraft:
    id: UUID
    label: str
    target: dict[str, str]
    period: LimitPeriod
    amount: Decimal
    unit: LimitUnit
    action: LimitAction
    switch_profile: str | None = None

    def __post_init__(self) -> None:
        validate_limit(self.target, self.amount, self.action, self.switch_profile)


@dataclass(frozen=True, slots=True)
class UsageLimit:
    id: UUID
    label: str
    target: dict[str, str]
    period: LimitPeriod
    amount: Decimal
    unit: LimitUnit
    action: LimitAction
    switch_profile: str | None
    version: int
    updated_at: datetime


def _is_uuid(value: str) -> bool:
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def validate_limit(
    target: dict[str, str], amount: Decimal, action: str, switch_profile: str | None
) -> None:
    if (
        len(target) > 1
        or any(
            key not in TARGET_KINDS or not 1 <= len(value) <= 256 for key, value in target.items()
        )
        or any(key in ("bot", "account") and not _is_uuid(value) for key, value in target.items())
        or not amount > 0
        or (action == "switch") != (switch_profile is not None)
    ):
        raise InvalidUsage("Invalid usage limit")


def limit_event(ctx: TenantContext, limit_id: UUID, event_type: str) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("user", ctx.user_id, "session"),
        event_type,
        {"user_id": str(ctx.user_id), "limit_id": str(limit_id)},
        request_id=UUID(request_id) if request_id else None,
    )


@dataclass(frozen=True, slots=True)
class WorkflowBudget:
    id: UUID
    remaining: int


class UsageStore(Protocol):
    async def workflow_budget(self, ctx: TenantContext, task_id: UUID) -> WorkflowBudget | None:
        """Read the shared run balance, or zero when the run is closed."""
        ...

    async def block_workflow_budget(self, ctx: TenantContext, run_id: UUID) -> None:
        """Persist a rejected estimate so the next wake also cancels pending steps."""
        ...

    async def record(self, ctx: TenantContext, entry: UsageEntry) -> None:
        """Store the call and add it to its hourly bucket in one transaction."""
        ...

    async def prompt_calibration(
        self, ctx: TenantContext, start: datetime, end: datetime
    ) -> dict[str, float]:
        """Return the lower-quintile bytes per token for adapters with at least 12 samples."""
        ...

    async def daily_usage(
        self, ctx: TenantContext, start: datetime, end: datetime
    ) -> list[DailyUsage]:
        """Project hourly usage into UTC days for [start, end), with hour-aligned bounds."""
        ...

    async def totals(
        self,
        ctx: TenantContext,
        group_by: GroupBy | None,
        start: datetime,
        end: datetime,
        *,
        account_id: UUID | None = None,
    ) -> list[UsageTotal]:
        """Hourly totals with ``start <= hour < end``, grouped and sorted by key."""
        ...

    async def of_tasks(
        self, ctx: TenantContext, task_ids: Sequence[UUID], since: datetime
    ) -> dict[UUID, UsageTotal]:
        """What each task used from ``since`` on. A task without calls is left out."""
        ...

    async def spent(
        self,
        ctx: TenantContext,
        target: dict[str, str],
        unit: LimitUnit,
        start: datetime,
        end: datetime,
    ) -> Decimal: ...

    async def windows(self, ctx: TenantContext) -> list[QuotaWindow]: ...

    async def observe(self, ctx: TenantContext, windows: list[QuotaWindow]) -> None:
        """Replace the stored windows that share account, kind and source."""
        ...

    async def limits(self, ctx: TenantContext) -> list[UsageLimit]: ...

    async def create_limit(
        self, ctx: TenantContext, draft: LimitDraft, now: datetime
    ) -> UsageLimit: ...

    async def update_limit(
        self,
        ctx: TenantContext,
        limit_id: UUID,
        draft: LimitDraft,
        expected_version: int,
        now: datetime,
    ) -> UsageLimit: ...

    async def delete_limit(self, ctx: TenantContext, limit_id: UUID) -> None: ...

    async def hosted_preference(self, ctx: TenantContext) -> HostedPreference: ...

    async def set_hosted_preference(
        self, ctx: TenantContext, target: HostedTarget | None, version: int, now: datetime
    ) -> HostedPreference: ...

    async def hosted_spent(self, ctx: TenantContext, day: date) -> int:
        """Settled charges plus outstanding or ambiguous reservations in UTC for this user."""
        ...

    async def reserve_hosted(
        self,
        ctx: TenantContext,
        preference: HostedPreference,
        call_id: UUID,
        quote: HostedQuote,
        clock: Clock,
    ) -> datetime | None:
        """Return the locked admission time when consent and its UTC day's budget allow the call."""
        ...

    async def settle_hosted(self, ctx: TenantContext, call_id: UUID, micros: int) -> bool:
        """Once per attempt, replace the reservation with a verified charge no larger than it."""
        ...
