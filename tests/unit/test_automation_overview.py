"""Automation timestamps, visibility and attribution across workspaces (W-03)."""

from datetime import timedelta
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.automation_overview_fakes import InMemoryAutomationOverviewStore
from mantle.substrate.automation_overview_protocol import (
    AutomationItem,
    AutomationKind,
    AutomationSource,
)
from mantle.substrate.workspaces_protocol import InvalidSetting, NotFound
from mantle.workspaces.automation import Activity, AutomationOverviewService, BotActivity

ME = TenantContext(UUID(int=1))
OTHER = TenantContext(UUID(int=2))
LAB = UUID(int=1002)
DAILY = UUID(int=1003)
BOT = UUID(int=9)
SECOND = UUID(int=8)
NOW = FakeClock().now()


def _item(
    n: int,
    kind: AutomationKind,
    source: AutomationSource = "trigger",
    *,
    bot: UUID | None = BOT,
    enabled: bool = True,
    upcoming: int | None = None,
    fired: int | None = None,
    result: str | None = None,
    failures: int = 0,
) -> AutomationItem:
    return AutomationItem(
        UUID(int=n),
        bot,
        source,
        kind,
        f"Item {n}",
        enabled,
        NOW + timedelta(minutes=upcoming) if upcoming is not None else None,
        NOW - timedelta(minutes=fired) if fired is not None else None,
        result,
        failures,
    )


def _service(*items: AutomationItem) -> AutomationOverviewService:
    user = ME.user_id
    store = InMemoryAutomationOverviewStore(
        spaces={(user, LAB): "research", (user, DAILY): "daily"},
        bots={(user, BOT), (user, SECOND)},
        memberships={(user, LAB, BOT), (user, LAB, SECOND), (user, DAILY, BOT)},
        positions={(user, LAB, SECOND): 1},
    )
    for item in items:
        store.items.append((user, item))
        store.scopes[(user, item.id)] = f"user:{user}/domain:research/project:lab"
    return AutomationOverviewService(store)


async def test_same_bot_in_two_workspaces_does_not_duplicate_or_inherit_unrelated_items():
    service = _service(
        _item(1, "schedule", upcoming=90, fired=5, result="failed", failures=2),
        _item(2, "schedule", "routine", upcoming=45),
        _item(3, "remind", "reminder", upcoming=15),
        _item(4, "event", "research_rule", bot=None, fired=0, result="failed", failures=3),
        _item(5, "webhook", fired=2, result="done"),
        _item(6, "absence", bot=SECOND, upcoming=60),
        _item(7, "event", bot=SECOND),
    )
    lab = await service.overview(ME, "research")
    assert lab == await service.overview(ME, str(LAB).upper())
    assert lab.summary == Activity(1, 1, 4, NOW + timedelta(minutes=15), NOW, "failed", 3)
    assert lab.bots == (
        BotActivity(
            1, 1, 1, NOW + timedelta(minutes=15), NOW - timedelta(minutes=2), "done", 2, BOT
        ),
        BotActivity(0, 0, 2, NOW + timedelta(minutes=60), None, None, 0, SECOND),
    )
    daily = await service.overview(ME, "daily")
    assert daily.summary == Activity(
        2, 0, 1, NOW + timedelta(minutes=45), NOW - timedelta(minutes=2), "done", 2
    )
    assert len(daily.bots) == 1 and daily.bots[0].bot_id == BOT
    assert {item.source for item in daily.items} == {"trigger", "routine"}
    account = await service.overview(ME, None)
    assert account.workspace is None and account.key is None
    assert len(account.items) == 7
    assert account.summary == Activity(2, 1, 4, NOW + timedelta(minutes=15), NOW, "failed", 3)


async def test_disabled_failures_remain_visible_and_latest_ties_are_stable():
    failed = _item(20, "schedule", enabled=False, upcoming=1, fired=1, result="failed", failures=5)
    success = _item(10, "event", fired=1, result="done")
    for items in ((failed, success), (success, failed)):
        row = await _service(*items).overview(ME, "research")
        assert row.summary == Activity(0, 0, 1, None, NOW - timedelta(minutes=1), "failed", 5)
        assert row.bots[1] == BotActivity(0, 0, 0, None, None, None, 0, SECOND)


async def test_due_now_and_overdue_are_not_silently_rescheduled():
    service = _service(
        _item(1, "schedule", upcoming=0), _item(2, "remind", "reminder", upcoming=-1)
    )
    assert (await service.overview(ME, "daily")).summary.next_fire_at == NOW
    assert (await service.overview(ME, "research")).summary.next_fire_at == NOW - timedelta(
        minutes=1
    )


async def test_project_rules_without_bot_are_not_assigned_to_first_bot():
    row = await _service(_item(1, "event", "research_rule", bot=None)).overview(ME, "research")
    assert row.summary.event == 1 and all(b.event == 0 for b in row.bots)


async def test_empty_account_and_denied_workspace():
    service = _service(_item(1, "schedule", upcoming=1))
    row = await service.overview(OTHER, None)
    assert row.items == row.bots == ()
    assert row.summary == Activity(0, 0, 0, None, None, None, 0)
    for key in ("research", str(LAB), "c-missing"):
        with pytest.raises(NotFound):
            await service.overview(OTHER, key)


@pytest.mark.parametrize("key", ["", "c-", "c-z-", "c-" + ("x" * 25), "not-a-key", LAB.hex])
async def test_malformed_selectors_never_fall_back_to_account(key):
    with pytest.raises(InvalidSetting):
        await _service().overview(ME, key)
