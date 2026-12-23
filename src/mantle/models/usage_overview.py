"""Personal usage in Studio, attributed like m35 workspace automation budgets."""

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.usage_protocol import Currency, DailyUsage, UsageStore
from mantle.substrate.workspaces_protocol import NotFound, WorkspaceStore, utc_day

type UsagePeriod = Literal["14d", "month"]


@dataclass(slots=True)
class Figure:
    key: str | None = None
    requests: int = 0
    tokens: int = 0
    unpriced: int = 0
    cost: dict[Currency, Decimal] = field(default_factory=dict)

    def add(self, row: DailyUsage) -> None:
        self.requests += row.requests
        self.tokens += row.tokens
        if row.cost is None or row.currency is None:
            self.unpriced += row.requests
        else:
            self.cost[row.currency] = self.cost.get(row.currency, Decimal(0)) + row.cost


@dataclass(frozen=True, slots=True)
class UsageOverview:
    period: UsagePeriod
    workspace_id: UUID | None
    month: Figure
    total: Figure
    days: list[Figure]
    workspaces: list[Figure]
    bots: list[Figure]
    models: list[Figure]


async def overview(
    ctx: TenantContext,
    usage: UsageStore,
    spaces: WorkspaceStore,
    clock: Clock,
    period: UsagePeriod,
    workspace_id: UUID | None,
) -> UsageOverview:
    """Filter before every aggregate. Membership and scope can overlap, also across spaces."""
    owned = await spaces.list_workspaces(ctx)
    if workspace_id is not None:
        owned = [ws for ws in owned if ws.id == workspace_id]
        if not owned:
            raise NotFound
    scopes = {ws.scope_id: str(ws.id) for ws in owned}
    membership: dict[UUID, set[str]] = {}
    for ws in owned:
        for bot in ws.bots:
            membership.setdefault(bot.bot_id, set()).add(str(ws.id))

    today, _ = utc_day(clock.now())
    month_start = today.replace(day=1)
    start = today - timedelta(days=13) if period == "14d" else month_start
    month, total = Figure(), Figure()
    days = [
        Figure((start.date() + timedelta(days=i)).isoformat())
        for i in range((today - start).days + 1)
    ]
    workspaces: dict[str | None, Figure] = {}
    bots: dict[str | None, Figure] = {}
    models: dict[str, Figure] = {}
    rows = await usage.daily_usage(ctx, min(start, month_start), today + timedelta(days=1))
    for row in rows:
        matches = set() if row.bot_id is None else membership.get(row.bot_id, set()).copy()
        if row.scope_id:
            for scope, space in scopes.items():
                if row.scope_id == scope or row.scope_id.startswith(scope + "/"):
                    matches.add(space)
        if workspace_id is not None and not matches:
            continue
        if row.day >= month_start.date():
            month.add(row)
        if row.day < start.date():
            continue
        total.add(row)
        days[(row.day - start.date()).days].add(row)
        # Only these rows can overlap. Never derive the account total from them.
        if not matches:
            workspaces.setdefault(None, Figure()).add(row)
        for space in sorted(matches):
            workspaces.setdefault(space, Figure(space)).add(row)
        key = str(row.bot_id) if row.bot_id is not None else None
        bots.setdefault(key, Figure(key)).add(row)
        models.setdefault(row.model, Figure(row.model)).add(row)

    return UsageOverview(
        period,
        workspace_id,
        month,
        total,
        days,
        list(workspaces.values()),
        list(bots.values()),
        list(models.values()),
    )
