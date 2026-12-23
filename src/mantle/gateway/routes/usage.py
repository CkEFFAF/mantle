"""Usage totals, quota windows and user usage limits (M2-10, m27 §4.4)."""

import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, NoReturn, cast
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.models.limits import period_bounds, state
from mantle.models.pricing import hour_bar, next_switch, rate_period
from mantle.models.protocol import ProviderError
from mantle.models.usage_overview import UsageOverview, UsagePeriod, overview
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.providers import PostgresProviderStore
from mantle.substrate.providers_protocol import AccountNotFound, ProviderAccount
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.usage_protocol import (
    GroupBy,
    InvalidUsage,
    LimitAction,
    LimitConflict,
    LimitDraft,
    LimitNotFound,
    LimitPeriod,
    LimitUnit,
    QuotaWindow,
    UsageLimit,
    UsageTotal,
    WindowKind,
    WindowSource,
    WindowStatus,
    WindowUnit,
)
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import NotFound

from ..authentication import BrowserPrincipal, identity_database, require_grant
from .providers import account_adapter

router = APIRouter(prefix="/v1/usage", tags=["usage"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Permission or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Usage limit unavailable"},
    409: {"model": ErrorEnvelope, "description": "The limit changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid usage request"},
    503: {"model": ErrorEnvelope, "description": "Usage storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_PROVIDER_SECONDS = 8
_MAX_RANGE = timedelta(days=400)
_PERIODS: tuple[Literal["day", "week", "month"], ...] = ("day", "week", "month")
UsageReader = Annotated[Principal, Depends(require_grant(GrantOperation.USAGE_READ))]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
TargetValue = Annotated[str, StringConstraints(min_length=1, max_length=256)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]
Profile = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]


class UsageRow(BaseModel):
    key: str | None
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    reasoning_tokens: int
    requests: int
    errors: int
    cost: dict[str, str]
    """Estimated cost per currency as decimal strings."""


class UsageReply(BaseModel):
    group_by: GroupBy | None
    start: datetime
    end: datetime
    source: Literal["mantle"] = "mantle"
    items: list[UsageRow]


class WindowReply(BaseModel):
    account_id: UUID
    kind: WindowKind
    source: WindowSource
    limit_value: str | None
    used_value: str | None
    unit: WindowUnit
    status: WindowStatus
    resets_at: datetime | None
    observed_at: datetime
    details: dict[str, JsonValue]


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bot: UUID | None = None
    project: TargetValue | None = None
    account: UUID | None = None
    model: TargetValue | None = None

    def as_dict(self) -> dict[str, str]:
        return {key: str(value) for key, value in self.model_dump().items() if value is not None}


class LimitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Label
    target: Target = Field(default_factory=Target)
    period: LimitPeriod
    amount: Amount
    unit: LimitUnit
    action: LimitAction
    switch_profile: Profile | None = None


class LimitUpdate(LimitBody):
    version: int = Field(ge=1)


class LimitReply(BaseModel):
    id: UUID
    label: str
    target: dict[str, str]
    period: LimitPeriod
    amount: str
    unit: LimitUnit
    action: LimitAction
    switch_profile: str | None
    version: int
    updated_at: datetime
    spent: str | None
    state: Literal["ok", "near", "reached"] | None
    period_start: datetime | None
    period_end: datetime | None


def _row(total: UsageTotal) -> UsageRow:
    return UsageRow(
        key=total.key,
        input_tokens=total.input_tokens,
        cached_tokens=total.cached_tokens,
        output_tokens=total.output_tokens,
        reasoning_tokens=total.reasoning_tokens,
        requests=total.requests,
        errors=total.errors,
        cost={currency: str(amount) for currency, amount in sorted(total.cost.items())},
    )


def _window(window: QuotaWindow) -> WindowReply:
    return WindowReply(
        account_id=window.account_id,
        kind=window.kind,
        source=window.source,
        limit_value=None if window.limit_value is None else str(window.limit_value),
        used_value=None if window.used_value is None else str(window.used_value),
        unit=window.unit,
        status=window.status,
        resets_at=window.resets_at,
        observed_at=window.observed_at,
        details=window.details,
    )


def _invalid(message: str) -> NoReturn:
    raise MantleError(ErrorCode.VALIDATION_FAILED, message, status_code=422) from None


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, LimitConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The limit changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidUsage):
        _invalid("Invalid usage limit")
    raise MantleError(ErrorCode.NOT_FOUND, "Usage limit unavailable", status_code=404) from None


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        _invalid("Unknown time zone")


def _clock(request: Request) -> Clock:
    clock: Clock = request.app.state.usage_clock
    return clock


async def usage_store(request: Request) -> PostgresUsageStore:
    database = await identity_database(request)
    return PostgresUsageStore(database, PostgresEventLog(database, _clock(request)))


async def provider_store(request: Request) -> PostgresProviderStore:
    database = await identity_database(request)
    return PostgresProviderStore(database, PostgresEventLog(database, _clock(request)))


Store = Annotated[PostgresUsageStore, Depends(usage_store)]
Providers = Annotated[PostgresProviderStore, Depends(provider_store)]
Zone = Annotated[str, Query(min_length=1, max_length=64)]


@router.get("", openapi_extra=_READ, responses=_ERRORS)
async def usage_totals(
    request: Request,
    response: Response,
    principal: UsageReader,
    store: Store,
    group_by: GroupBy | None = None,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
) -> UsageReply:
    response.headers["Cache-Control"] = "no-store"
    end = end or _clock(request).now()
    start = start or end - timedelta(days=30)
    if (
        start.utcoffset() is None
        or end.utcoffset() is None
        or not start < end
        or end - start > _MAX_RANGE
    ):
        _invalid("Use a time range with a zone, at most 400 days long")
    totals = await store.totals(principal.tenant(), group_by, start, end)
    return UsageReply(group_by=group_by, start=start, end=end, items=[_row(t) for t in totals])


@router.get("/overview", openapi_extra=_READ, responses=_ERRORS)
async def usage_overview(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: Store,
    period: UsagePeriod = "14d",
    workspace_id: UUID | None = None,
) -> UsageOverview:
    response.headers["Cache-Control"] = "private, no-store"
    spaces = PostgresWorkspaceStore(await identity_database(request))
    try:
        return await overview(
            principal.tenant(), store, spaces, _clock(request), period, workspace_id
        )
    except NotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Workspace unavailable", status_code=404) from None


@router.get("/windows", openapi_extra=_READ, responses=_ERRORS)
async def quota_windows(
    response: Response, principal: BrowserPrincipal, store: Store
) -> list[WindowReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_window(window) for window in await store.windows(principal.tenant())]


async def _ask_providers(
    request: Request,
    ctx: TenantContext,
    store: PostgresUsageStore,
    providers: PostgresProviderStore,
) -> None:
    now = _clock(request).now()

    async def one(account: ProviderAccount) -> list[QuotaWindow]:
        try:
            found, sealed = await providers.credential(ctx, account.id)
            async with (
                asyncio.timeout(_PROVIDER_SECONDS),
                account_adapter(request.app, found, sealed) as adapter,
            ):
                quotas = await adapter.quotas()
        except (AccountNotFound, ProviderError, TimeoutError):
            return []
        return [
            QuotaWindow(
                account.id,
                quota.kind,
                "provider",
                None if quota.limit is None else Decimal(str(quota.limit)),
                None if quota.used is None else Decimal(str(quota.used)),
                quota.unit,
                quota.status,
                quota.resets_at,
                now,
                quota.details,
            )
            for quota in quotas
        ]

    accounts = [a for a in await providers.list_accounts(ctx) if a.status != "invalid"]
    observed = [w for rows in await asyncio.gather(*map(one, accounts)) for w in rows]
    if observed:
        await store.observe(ctx, observed)


def _asked(request: Request) -> dict[UUID, datetime]:
    state = request.app.state
    if not hasattr(state, "quotas_asked"):
        state.quotas_asked = {}
    return cast(dict[UUID, datetime], state.quotas_asked)


async def _keep_current(
    request: Request,
    ctx: TenantContext,
    store: PostgresUsageStore,
    providers: PostgresProviderStore,
    age: timedelta,
) -> None:
    """Quotas move while nobody looks at them. Ask again once they are old or their window ended,
    and not more often than ``age`` even when the provider does not answer."""
    asked: dict[UUID, datetime] = _asked(request)
    now = _clock(request).now()
    if ctx.user_id in asked and timedelta() <= now - asked[ctx.user_id] < age:
        return
    known: dict[UUID, list[QuotaWindow]] = {}
    for w in await store.windows(ctx):
        if w.source == "provider":
            known.setdefault(w.account_id, []).append(w)
    accounts = [
        a
        for a in await providers.list_accounts(ctx)
        if a.status != "invalid" and a.adapter in ("opencode_go", "deepseek")
    ]
    if all(
        a.id in known
        and all(
            now - w.observed_at < age and not (w.resets_at and w.resets_at <= now)
            for w in known[a.id]
        )
        for a in accounts
    ):
        return
    asked[ctx.user_id] = now
    await _ask_providers(request, ctx, store, providers)


@router.post("/windows/refresh", openapi_extra=_READ, responses=_ERRORS)
async def refresh_windows(
    request: Request, principal: BrowserPrincipal, store: Store, providers: Providers
) -> list[WindowReply]:
    """Ask every usable account's provider for its quota windows now."""
    ctx = principal.tenant()
    await _ask_providers(request, ctx, store, providers)
    return [_window(window) for window in await store.windows(ctx)]


class WindowCard(BaseModel):
    kind: WindowKind
    percent_used: str | None
    status: WindowStatus
    resets_at: datetime | None
    resets_in_s: int | None
    observed_at: datetime


class Budget(BaseModel):
    spent: str
    budget: str | None
    percent: str | None
    source: Literal["mantle"] = "mantle"


class ModelUse(BaseModel):
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    cost: dict[str, str]


class Balance(BaseModel):
    currency: str
    total: str | None
    granted: JsonValue
    topped_up: JsonValue
    observed_at: datetime


class OpenCodeGoCard(BaseModel):
    kind: Literal["opencode_go"] = "opencode_go"
    account_id: UUID
    label: str
    windows: list[WindowCard]
    daily: Budget
    by_model: list[ModelUse]
    extra_usage: bool | None
    time_of_day_pricing: Literal["none"] = "none"


class DeepSeekCard(BaseModel):
    kind: Literal["deepseek"] = "deepseek"
    account_id: UUID
    label: str
    period: Literal["peak", "off_peak", "standard"]
    next_switch_at: datetime | None
    next_switch_in_s: int | None
    hours: list[Literal["peak", "off_peak", "standard"]]
    balances: list[Balance]
    spend: dict[str, Budget]
    days_left: str | None


def _seconds(until: datetime | None, now: datetime) -> int | None:
    return None if until is None else max(0, int((until - now).total_seconds()))


def _percent(spent: Decimal, budget: Decimal | None) -> str | None:
    return None if budget is None else str((spent * 100 / budget).quantize(Decimal("0.1")))


def _budget(limits: list[UsageLimit], account_id: UUID, period: str, unit: str) -> Decimal | None:
    amounts = [
        limit.amount
        for limit in limits
        if limit.period == period
        and limit.unit == unit
        and limit.target in ({}, {"account": str(account_id)})
    ]
    return min(amounts) if amounts else None


@router.get("/cards", openapi_extra=_READ, responses=_ERRORS)
async def usage_cards(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: Store,
    providers: Providers,
    tz: Zone = "UTC",
    fresh: bool = False,
) -> list[OpenCodeGoCard | DeepSeekCard]:
    """Cards for OpenCode Go and DeepSeek accounts (m27 §4.5). Quotas older than five minutes, or
    half a minute with ``fresh``, are asked for first."""
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    zone = _zone(tz)
    now = _clock(request).now()
    await _keep_current(
        request, ctx, store, providers, timedelta(seconds=30) if fresh else timedelta(minutes=5)
    )
    windows = await store.windows(ctx)
    limits = await store.limits(ctx)
    day = period_bounds("day", now, zone)
    assert day is not None
    cards: list[OpenCodeGoCard | DeepSeekCard] = []
    for account in await providers.list_accounts(ctx):
        own = [w for w in windows if w.account_id == account.id and w.source == "provider"]
        target = {"account": str(account.id)}
        if account.adapter == "opencode_go":
            spent = await store.spent(ctx, target, "usd", *day)
            budget = _budget(limits, account.id, "day", "usd")
            week = await store.totals(
                ctx, "model", now - timedelta(days=7), now, account_id=account.id
            )
            extra = next(
                (w.details.get("extra_usage") for w in own if "extra_usage" in w.details), None
            )
            cards.append(
                OpenCodeGoCard(
                    account_id=account.id,
                    label=account.label,
                    windows=[
                        WindowCard(
                            kind=w.kind,
                            percent_used=None if w.used_value is None else str(w.used_value),
                            status=w.status,
                            resets_at=w.resets_at,
                            resets_in_s=_seconds(w.resets_at, now),
                            observed_at=w.observed_at,
                        )
                        for w in own
                        if w.unit == "percent"
                    ],
                    daily=Budget(
                        spent=str(spent), budget=_text(budget), percent=_percent(spent, budget)
                    ),
                    by_model=[
                        ModelUse(
                            model=t.key or "",
                            requests=t.requests,
                            input_tokens=t.input_tokens,
                            output_tokens=t.output_tokens,
                            cost={c: str(v) for c, v in sorted(t.cost.items())},
                        )
                        for t in week
                    ],
                    extra_usage=extra if isinstance(extra, bool) else None,
                )
            )
        elif account.adapter == "deepseek":
            spend: dict[str, Budget] = {}
            for period in _PERIODS:
                bounds = period_bounds(period, now, zone)
                assert bounds is not None
                spent = await store.spent(ctx, target, "cny", *bounds)
                budget = _budget(limits, account.id, period, "cny")
                spend[period] = Budget(
                    spent=str(spent), budget=_text(budget), percent=_percent(spent, budget)
                )
            recent = await store.spent(ctx, target, "cny", now - timedelta(days=7), now)
            balances = [
                Balance(
                    currency=w.unit,
                    total=_text(w.limit_value),
                    granted=w.details.get("granted"),
                    topped_up=w.details.get("topped_up"),
                    observed_at=w.observed_at,
                )
                for w in own
                if w.kind == "balance"
            ]
            cny = next(
                (w.limit_value for w in own if w.kind == "balance" and w.unit == "cny"), None
            )
            days_left = (
                None
                if cny is None or recent <= 0
                else str((cny / (recent / 7)).quantize(Decimal("0.1")))
            )
            switch = next_switch("deepseek", now)
            cards.append(
                DeepSeekCard(
                    account_id=account.id,
                    label=account.label,
                    period=rate_period("deepseek", now),
                    next_switch_at=switch,
                    next_switch_in_s=_seconds(switch, now),
                    hours=hour_bar("deepseek", day[0]),
                    balances=balances,
                    spend=spend,
                    days_left=days_left,
                )
            )
    return cards


def _text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


async def _limit_reply(
    store: PostgresUsageStore, principal: Principal, limit: UsageLimit, now: datetime, zone: str
) -> LimitReply:
    bounds = period_bounds(limit.period, now, _zone(zone))
    spent: Decimal | None = None
    current: Literal["ok", "near", "reached"] | None = None
    if bounds is not None:
        spent = await store.spent(principal.tenant(), limit.target, limit.unit, *bounds)
        current = state(spent, limit.amount).state
    return LimitReply(
        id=limit.id,
        label=limit.label,
        target=limit.target,
        period=limit.period,
        amount=str(limit.amount),
        unit=limit.unit,
        action=limit.action,
        switch_profile=limit.switch_profile,
        version=limit.version,
        updated_at=limit.updated_at,
        spent=None if spent is None else str(spent),
        state=current,
        period_start=None if bounds is None else bounds[0],
        period_end=None if bounds is None else bounds[1],
    )


def _draft(limit_id: UUID, body: LimitBody) -> LimitDraft:
    try:
        return LimitDraft(
            limit_id,
            body.label,
            body.target.as_dict(),
            body.period,
            body.amount,
            body.unit,
            body.action,
            body.switch_profile,
        )
    except InvalidUsage as error:
        _fail(error)


@router.get("/limits", openapi_extra=_READ, responses=_ERRORS)
async def list_limits(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: Store,
    tz: Zone = "UTC",
) -> list[LimitReply]:
    response.headers["Cache-Control"] = "no-store"
    now = _clock(request).now()
    return [
        await _limit_reply(store, principal, limit, now, tz)
        for limit in await store.limits(principal.tenant())
    ]


@router.post("/limits", status_code=201, openapi_extra=_READ, responses=_ERRORS)
async def create_limit(
    body: LimitBody, request: Request, principal: BrowserPrincipal, store: Store
) -> LimitReply:
    ids: IdSource = request.app.state.usage_ids
    now = _clock(request).now()
    limit = await store.create_limit(principal.tenant(), _draft(ids(), body), now)
    return await _limit_reply(store, principal, limit, now, "UTC")


@router.put("/limits/{limit_id}", openapi_extra=_READ, responses=_ERRORS)
async def update_limit(
    limit_id: UUID, body: LimitUpdate, request: Request, principal: BrowserPrincipal, store: Store
) -> LimitReply:
    now = _clock(request).now()
    try:
        limit = await store.update_limit(
            principal.tenant(), limit_id, _draft(limit_id, body), body.version, now
        )
    except (LimitNotFound, LimitConflict) as error:
        _fail(error)
    return await _limit_reply(store, principal, limit, now, "UTC")


@router.delete("/limits/{limit_id}", status_code=204, openapi_extra=_READ, responses=_ERRORS)
async def delete_limit(limit_id: UUID, principal: BrowserPrincipal, store: Store) -> Response:
    try:
        await store.delete_limit(principal.tenant(), limit_id)
    except LimitNotFound as error:
        _fail(error)
    return Response(status_code=204)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.usage_clock = clock
    app.state.usage_ids = ids
    app.include_router(router)
