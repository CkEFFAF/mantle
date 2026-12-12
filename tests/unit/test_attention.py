"""Routing, quiet hours, priority escalation, suppression and repeat delivery."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from mantle.attention.service import Attention, quiet_until, route
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.tenancy import TenantContext
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.inbox_fakes import InMemoryInboxStore
from mantle.substrate.inbox_protocol import (
    Channels,
    Digest,
    Intent,
    NoticeSource,
    Preferences,
    QuietHours,
)

USER = TenantContext(UUID(int=890))
SAMPLE = Intent(
    kind="task.failed",
    priority="normal",
    title="Failed",
    body="",
    source=NoticeSource(task_id=UUID(int=2)),
)


def test_quiet_boundaries_and_invalid_time_zones():
    hours = QuietHours(enabled=True, time_zone="Asia/Shanghai")
    start = datetime(2026, 1, 1, 14, tzinfo=UTC)
    end = start + timedelta(hours=10)
    assert quiet_until(start - timedelta(seconds=1), hours) is None
    assert quiet_until(start, hours) == quiet_until(end - timedelta(minutes=30), hours) == end
    assert quiet_until(end, hours) is None
    day = QuietHours(enabled=True, start="14:00", end="15:30")
    assert quiet_until(start, day) == start + timedelta(minutes=90)
    dst = QuietHours(enabled=True, end="01:30", time_zone="America/New_York")
    assert quiet_until(datetime(2026, 11, 1, 4, tzinfo=UTC), dst) == datetime(
        2026, 11, 1, 6, 30, tzinfo=UTC
    )
    assert quiet_until(datetime(2026, 11, 1, 5, 45, tzinfo=UTC), dst) == datetime(
        2026, 11, 1, 6, 30, tzinfo=UTC
    )
    assert quiet_until(datetime(2026, 11, 1, 6, 30, tzinfo=UTC), dst) is None
    spring = QuietHours(enabled=True, end="02:30", time_zone="America/New_York")
    assert quiet_until(datetime(2026, 3, 8, 7, 15, tzinfo=UTC), spring) == datetime(
        2026, 3, 8, 7, 30, tzinfo=UTC
    )
    for invalid in (
        {"end": "22:00"},
        {"start": "24:00"},
        {"time_zone": "../bad"},
        {"time_zone": "No/Such_Zone"},
    ):
        with pytest.raises(ValidationError):
            QuietHours(**invalid)


def test_bot_event_and_priority_rules_can_only_narrow_user_channels():
    prefs = Preferences(version=0)
    assert route(SAMPLE, prefs, {}).in_app
    assert route(SAMPLE.model_copy(update={"priority": "low"}), prefs, {}).digest
    assert route(SAMPLE, prefs, {"task.failed": {"normal": []}}) is None
    assert route(SAMPLE, prefs, {"task.failed": {"normal": ["digest"]}}).digest
    assert route(SAMPLE, Preferences(version=0, channels=Channels(minimum="high")), {}).digest
    disabled = Preferences(version=0, channels=Channels(in_app=False), digest=Digest(enabled=False))
    assert route(SAMPLE, disabled, {"task.failed": {"normal": ["in_app"]}}) is None


async def test_quiet_hours_defer_but_never_hide_urgent_or_leak_to_another_account():
    clock = FakeClock()
    store = InMemoryInboxStore(InMemoryEventLog(clock))
    service = Attention(store, clock, UUID7Source(clock))
    await store.save(USER, Preferences(version=0, quiet_hours=QuietHours(enabled=True)))
    normal = await service.notify(USER, SAMPLE)
    assert normal.snoozed_until == clock.now() + timedelta(hours=8)
    assert (await store.page(USER, "inbox", clock.now())) == ([], 0)
    other = await service.notify(TenantContext(UUID(int=891)), SAMPLE)
    assert not other.snoozed_until
    urgent = await service.notify(USER, SAMPLE.model_copy(update={"priority": "urgent"}))
    assert urgent.id == normal.id and urgent.count == 2 and not urgent.snoozed_until
    assert (await store.page(USER, "unread", clock.now())) == ([urgent], 1)
    assert await service.notify(USER, SAMPLE, rules={"task.failed": {"normal": []}}) is None
