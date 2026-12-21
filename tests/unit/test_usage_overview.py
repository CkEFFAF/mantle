"""Studio usage never derives a personal bill by adding overlapping workspaces."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.models.usage_overview import overview
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.usage_fakes import InMemoryUsageStore
from mantle.substrate.usage_protocol import UsageEntry
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import NotFound, Workspace, WorkspaceBot


@pytest.mark.parametrize("day", [1, 31])
async def test_month_boundary_attribution_and_filter(day: int) -> None:
    now = datetime(2026, 1, day, 0, 10, tzinfo=UTC)
    clock = FakeClock(now)
    ctx = TenantContext(UUID(int=1))
    bot = UUID(int=2)
    spaces = FakeWorkspaceStore({(ctx.user_id, bot)})
    workspaces = tuple(
        Workspace(
            UUID(int=i + 10),
            key,
            f"user:{ctx.user_id}/domain:{key}",
            key,
            key,
            i,
            False,
            {},
            1,
            (WorkspaceBot(bot),) if i < 2 else (),
        )
        for i, key in enumerate(("research", "daily", "learning"))
    )
    await spaces.ensure(ctx, workspaces, now)
    research, daily, learning = workspaces
    usage = InMemoryUsageStore(InMemoryEventLog(clock))
    for entry in (
        UsageEntry(
            now,
            UUID(int=3),
            "user",
            "shared",
            "ok",
            bot_id=bot,
            scope_id=research.scope_id + "/notes",
            cost=Decimal("0.000001"),
            currency="usd",
        ),
        UsageEntry(
            now, UUID(int=3), "user", "unassigned", "error", scope_id=research.scope_id + "-other"
        ),
        UsageEntry(
            now,
            UUID(int=3),
            "user",
            "scope",
            "ok",
            scope_id=research.scope_id,
            cost=Decimal(0),
            currency="usd",
        ),
        UsageEntry(
            now - timedelta(minutes=20),
            UUID(int=3),
            "user",
            "yesterday",
            "ok",
            scope_id=learning.scope_id,
            cost=Decimal("4.50"),
            currency="cny",
        ),
    ):
        await usage.record(ctx, entry)
    all_rows = await overview(ctx, usage, spaces, clock, "14d", None)
    assert len(all_rows.days) == 14
    assert all_rows.total.requests == 4
    assert all_rows.total.cost == {"usd": Decimal("0.000001"), "cny": Decimal("4.50")}
    assert all_rows.days[-1].unpriced == 1
    assert all_rows.month.requests == (3 if day == 1 else 4)
    assert {r.key: r.requests for r in all_rows.workspaces} == {
        str(research.id): 2,
        str(daily.id): 1,
        str(learning.id): 1,
        None: 1,
    }
    scoped = await overview(ctx, usage, spaces, clock, "month", research.id)
    assert len(scoped.days) == day
    assert scoped.total.requests == scoped.month.requests == 2
    assert scoped.total.unpriced == 0
    assert scoped.total.cost == {"usd": Decimal("0.000001")}
    assert {r.key for r in scoped.models} == {"scope", "shared"}
    assert [w.key for w in scoped.workspaces] == [str(research.id)]
    with pytest.raises(NotFound):
        await overview(TenantContext(UUID(int=99)), usage, spaces, clock, "month", research.id)
