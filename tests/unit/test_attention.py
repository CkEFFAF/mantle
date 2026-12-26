"""Routing, quiet hours, priority escalation, suppression and repeat delivery."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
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
    DELIVER,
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


@pytest.mark.parametrize(
    ("policy", "urgent", "deferred"),
    [
        ("quiet", False, True),
        ("quiet", True, True),
        ("urgent_only", True, False),
        ("urgent_only", False, True),
        ("normal", False, False),
    ],
)
async def test_night_questions_accumulate_unless_urgent_allowed(policy, urgent, deferred):
    clock = FakeClock()
    store = InMemoryInboxStore(InMemoryEventLog(clock))
    service = Attention(store, clock, UUID7Source(clock))
    intent = SAMPLE.model_copy(
        update={"kind": "task.waiting", "priority": "urgent" if urgent else "high"}
    )
    notice = await service.notify(USER, intent, night_policy=policy)
    assert notice.delivered.digest == deferred
    assert bool(notice.snoozed_until) == deferred
    assert (await store.page(USER, "digest", clock.now()))[0] == []
    assert (await store.page(USER, "inbox", clock.now()))[0] == ([] if deferred else [notice])
    clock.advance(timedelta(hours=8))
    assert (await store.page(USER, "digest", clock.now()))[0] == ([notice] if deferred else [])
    assert (await store.page(USER, "inbox", clock.now()))[0] == [notice]


async def test_night_does_not_bypass_disabled_channels():
    clock = FakeClock()
    store = InMemoryInboxStore(InMemoryEventLog(clock))
    service = Attention(store, clock, UUID7Source(clock))
    intent = SAMPLE.model_copy(update={"kind": "task.waiting"})
    rules = {"task.waiting": {"normal": ["in_app"]}}
    item = await service.notify(USER, intent, rules=rules, night_policy="quiet")
    assert item.snoozed_until and not item.delivered.digest
    await store.save(
        USER, Preferences(version=0, channels=Channels(in_app=False), digest=Digest(enabled=False))
    )
    assert await service.notify(USER, intent, night_policy="quiet") is None


async def test_urgent_upgrade_keeps_quiet_snooze_and_digest():
    clock = FakeClock()
    store = InMemoryInboxStore(InMemoryEventLog(clock))
    service = Attention(store, clock, UUID7Source(clock))
    question = SAMPLE.model_copy(update={"kind": "task.waiting", "priority": "high"})
    first = await service.notify(USER, question)
    assert not first.delivered.digest
    clock.advance(timedelta(minutes=2))
    updated = await service.notify(
        USER, question.model_copy(update={"priority": "urgent"}), night_policy="quiet"
    )
    assert updated.id == first.id and updated.priority == "urgent" and updated.count == 2
    assert updated.snoozed_until == first.created_at + timedelta(hours=8)
    assert (await store.page(USER, "inbox", clock.now()))[0] == []
    assert (await store.page(USER, "digest", updated.snoozed_until))[0] == [updated]


@pytest.mark.parametrize(
    ("made", "status", "announced"),
    [
        ({"source": "bot_handoff", "reply_task_id": "t"}, "done", False),
        ({"source": "bot_handoff"}, "done", True),
        ({"source": "bot_handoff", "reply_task_id": "t"}, "failed", True),
        ({"source": "bot_handoff_reply"}, "done", True),
        ({"source": None}, "done", True),
    ],
)
async def test_a_part_done_for_another_bot_is_not_announced(made, status, announced):
    clock = FakeClock()
    store = InMemoryInboxStore(InMemoryEventLog(clock))
    task = SimpleNamespace(
        status=status,
        waiting_on=None,
        bot_id=UUID(int=5),
        conversation_id=UUID(int=6),
        created_by=made,
    )
    job = SimpleNamespace(
        id=1,
        kind=DELIVER,
        owner_id=USER.user_id,
        payload={"source": "task", "target": str(UUID(int=7)), "status": status, "event_id": 9},
    )
    found = await Attention(store, clock, UUID7Source(clock)).consume(
        USER,
        job,
        tasks=SimpleNamespace(get=AsyncMock(return_value=task)),
        bots=SimpleNamespace(get=AsyncMock(return_value=None)),
        conversations=SimpleNamespace(),
        access=SimpleNamespace(),
    )
    assert found is announced
    assert bool(store.items) is announced


@pytest.mark.parametrize(
    ("whose", "status", "others", "announced"),
    [
        ("lead", "done", "running", False),
        ("lead", "failed", "running", True),
        ("lead", "done", None, True),
        ("member", "done", "done", False),
        ("member", "failed", "done", False),
    ],
)
async def test_a_team_is_announced_once_when_the_lead_is_done(whose, status, others, announced):
    clock = FakeClock()
    store = InMemoryInboxStore(InMemoryEventLog(clock))
    lead, member, chat = UUID(int=5), UUID(int=15), UUID(int=6)
    team = {"team": [str(lead), str(member)]}

    def task(key, bot, state, **made):
        return SimpleNamespace(
            id=UUID(int=key),
            status=state,
            waiting_on=None,
            bot_id=bot,
            conversation_id=chat,
            parent_id=None,
            created_at=clock.now() + timedelta(seconds=key),
            updated_at=clock.now(),
            created_by=team | made,
            background=False,
        )

    rows = [task(7, lead, status if whose == "lead" else "done", kind="user")]
    if others:
        made = {"source": "bot_handoff", "id": str(lead), "root": str(UUID(int=7))}
        state = status if whose == "member" else others
        rows.append(task(8, member, state, reply_task_id=str(UUID(int=9)), **made))
    target = rows[-1 if whose == "member" else 0]
    payload = {"source": "task", "target": str(target.id), "status": status, "event_id": 9}
    job = SimpleNamespace(id=1, kind=DELIVER, owner_id=USER.user_id, payload=payload)
    found = await Attention(store, clock, UUID7Source(clock)).consume(
        USER,
        job,
        tasks=SimpleNamespace(
            get=AsyncMock(return_value=target), list_tasks=AsyncMock(return_value=rows)
        ),
        bots=SimpleNamespace(get=AsyncMock(return_value=None)),
        conversations=SimpleNamespace(),
        access=SimpleNamespace(),
    )
    assert found is announced


@pytest.mark.parametrize(
    ("status", "kind", "priority"),
    [("done", "review.redone", "normal"), ("failed", "review.redo_failed", "high")],
)
async def test_what_became_of_returned_work_leads_to_its_council(status, kind, priority):
    clock, council = FakeClock(), UUID(int=8)
    store = InMemoryInboxStore(InMemoryEventLog(clock))
    payload = {"source": "redone", "target": str(UUID(int=7)), "status": status}
    job = SimpleNamespace(
        id=1,
        kind=DELIVER,
        owner_id=USER.user_id,
        payload=payload | {"review": str(council)},
    )
    nothing = SimpleNamespace()
    assert await Attention(store, clock, UUID7Source(clock)).consume(
        USER, job, tasks=nothing, bots=nothing, conversations=nothing, access=nothing
    )
    (notice,) = store.items.values()
    assert (notice.kind, notice.priority, notice.source.review_id) == (kind, priority, council)
