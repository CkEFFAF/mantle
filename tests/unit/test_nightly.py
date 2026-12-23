"""Nightly decision boundaries, worker dispatch and timer recovery."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.memory.nightly import decide, maintain, schedule_nights
from mantle.ops.timers import Timers
from mantle.substrate.episodes_fakes import InMemoryEpisodeStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.jobs_fakes import InMemoryJobQueue
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.memory_protocol import MemoryItem
from mantle.substrate.nightly_fakes import InMemoryNightStore
from mantle.substrate.nightly_protocol import (
    NIGHTLY,
    PAGE,
    SCHEDULE,
    Night,
    Signals,
    archive_episode,
    transition,
)
from mantle.substrate.protocol import Owner
from mantle.substrate.scopes_fakes import InMemoryScopeStore

NOW = datetime(2026, 3, 14, 3, tzinfo=UTC)
DAY = timedelta(days=1)
USER = UUID(int=101)
CTX = TenantContext(USER)
ITEM = MemoryItem(
    UUID(int=501),
    Owner.user(USER),
    f"user:{USER}",
    "fact",
    "Memory",
    None,
    0.5,
    1.0,
    "internal",
    origin("bot", "bot:test"),
    "active",
    None,
    None,
    None,
    None,
    0,
    0,
    1,
    NOW,
    NOW,
    tier="tentative",
)


def test_distinct_support_and_corrections() -> None:
    assert decide(ITEM, Signals(used=2, episodes=1), NOW) is None
    for support in (Signals(episodes=2), Signals(used=3)):
        assert decide(ITEM, support, NOW) == "promote"
        assert (
            decide(
                replace(ITEM, trust="untrusted", provenance=origin("import", "file:test")),
                support,
                NOW,
            )
            is None
        )
        assert decide(replace(ITEM, feedback=-1), support, NOW) is None
        assert decide(replace(ITEM, tier="observed"), support, NOW) is None
        assert decide(ITEM, replace(support, pending_question=True), NOW) is None
        assert decide(ITEM, replace(support, reverted="promote"), NOW) is None
    assert decide(ITEM, Signals(recalled=5), NOW) == "demote"
    assert decide(ITEM, Signals(recalled=10, demoted=True), NOW) is None
    assert decide(ITEM, Signals(recalled=10, used=1), NOW) is None


def test_unused_outside_statements_from_a_chat_leave_after_a_month() -> None:
    late = ITEM.created_at + timedelta(days=30)
    noted = replace(
        ITEM,
        kind="result",
        tier="tentative",
        trust="untrusted",
        episode_id=UUID(int=7),
        provenance=origin("provider", "episode:test"),
        last_used_at=None,
        statement_at=None,
        use_count=0,
    )
    assert decide(noted, Signals(), late) == "archive"
    assert decide(noted, Signals(reverted="archive"), late) is None
    for kept in (
        replace(noted, use_count=1),
        replace(noted, statement_at=late),
        replace(noted, episode_id=None),
        replace(noted, provenance=origin("import", "file:test")),
        replace(noted, trust="internal"),
        replace(noted, tier="confirmed"),
    ):
        assert decide(kept, Signals(), late) != "archive"


def test_age_boundaries_and_manual_confirmation() -> None:
    item = replace(ITEM, created_at=NOW - 180 * DAY)
    assert decide(item, Signals(), NOW) == "archive"
    assert decide(replace(item, last_used_at=NOW - DAY), Signals(), NOW) is None
    assert decide(replace(item, statement_at=NOW), Signals(), NOW) is None
    fixed = replace(item, tier="confirmed")
    assert decide(fixed, Signals(recalled=9, successor=USER), NOW) is None
    assert decide(replace(fixed, valid_until=NOW), Signals(), NOW) == "expire"
    assert decide(replace(item, kind="todo"), Signals(), NOW) == "expire"
    assert decide(replace(item, kind="todo", last_used_at=NOW - 29 * DAY), Signals(), NOW) is None
    assert archive_episode(NOW - 365 * DAY, None, NOW)
    assert not archive_episode(NOW - 370 * DAY, NOW - 364 * DAY, NOW)
    deleted = replace(item, status="deleted", updated_at=NOW - 30 * DAY)
    assert decide(deleted, Signals(), NOW) == "purge"
    assert decide(deleted, Signals(), NOW - timedelta(seconds=1)) is None
    assert decide(replace(item, status="archived"), Signals(used=4), NOW) is None


def test_observation_decay_is_opt_in_and_respects_evidence_and_undo() -> None:
    observation = replace(ITEM, tier="observed", created_at=NOW - 30 * DAY)
    enabled = Signals(decay_observation=True)
    assert decide(observation, Signals(), NOW) is None
    assert decide(observation, enabled, NOW) == "demote"
    changed = transition(observation, "demote", enabled, NOW)
    assert changed.tier == "tentative"
    assert changed.importance == observation.importance
    assert decide(observation, enabled, NOW - timedelta(seconds=1)) is None
    for protected in (
        replace(enabled, used=1),
        replace(enabled, episodes=2),
        replace(enabled, pending_question=True),
        replace(enabled, reverted="demote"),
    ):
        assert decide(observation, protected, NOW) is None
    assert decide(replace(observation, last_used_at=NOW - DAY), enabled, NOW) is None
    assert decide(replace(observation, tier="confirmed"), enabled, NOW) is None


def test_maintenance_jobs_distinguish_schedule_changes_from_default_and_housekeeping() -> None:
    default, questions = Night(USER, NOW.date()).jobs(NOW)
    later, later_questions = Night(USER, NOW.date(), 5).jobs(NOW + timedelta(hours=2))
    cleanup, cleanup_questions = Night(USER, NOW.date(), None).jobs(NOW)
    assert default.payload == {"day": NOW.date().isoformat()}
    assert later.payload["maintenance_hour"] == "5"
    assert cleanup.payload["maintenance_hour"] == "off"
    assert len({job.idempotency_key for job in (default, later, cleanup)}) == 3
    assert (
        questions.idempotency_key
        == later_questions.idempotency_key
        == cleanup_questions.idempotency_key
    )


class Directory:
    def __init__(self) -> None:
        self.calls: list[tuple[UUID | None, bool]] = []

    async def due(
        self, hour: datetime, after: UUID | None, catch_up: bool
    ) -> list[tuple[Night, datetime]]:
        self.calls.append((after, catch_up))
        start = 1 if after is None else after.int + 1
        return [
            (Night(UUID(int=i), hour.date()), hour)
            for i in range(start, min(start + PAGE, PAGE + 2))
        ]

    async def active(self, user: UUID) -> bool:
        return True


async def test_hourly_tick_recovery_pagination_and_job_ownership() -> None:
    queue = InMemoryJobQueue()
    clock = FakeClock(NOW)
    dispatcher = Timers(queue, clock, context_enabled=True)
    await dispatcher.tick()
    await dispatcher.tick()
    await Timers(queue, clock, context_enabled=True).tick()
    (first,) = [j for j in await queue.claim("background", 10, 3600, NOW) if j.kind == SCHEDULE]
    directory = Directory()
    with pytest.raises(ValueError):
        await schedule_nights(directory, queue, replace(first, owner_id=USER), clock)
    for _ in range(2):
        await schedule_nights(directory, queue, first, clock)
    assert directory.calls == [(None, True), (UUID(int=PAGE), True)] * 2
    jobs = []
    while batch := await queue.claim("background", 100, 3600, NOW):
        jobs.extend(batch)
    assert len(jobs) == 2 * (PAGE + 1)
    events = InMemoryEventLog(clock)
    store = InMemoryNightStore(
        InMemoryMemoryStore(events, InMemoryScopeStore(events)), InMemoryEpisodeStore(), queue
    )
    store.questions[(USER, USER)] = NOW - 14 * DAY
    store.questions[(UUID(int=92), USER)] = NOW - 15 * DAY
    with pytest.raises(ValueError):
        await maintain(store, CTX, replace(first, owner_id=USER), clock, None)
    with pytest.raises(ValueError):
        await maintain(store, CTX, next(j for j in jobs if j.owner_id != USER), clock, None)
    for j in jobs:
        if j.owner_id == USER:
            await maintain(store, CTX, j, clock, None)
            if j.kind == NIGHTLY:
                assert store.progress[USER].phase == "done"
    assert list(store.questions) == [(UUID(int=92), USER)]


async def test_catch_up_only_on_start_and_after_missed_intervals() -> None:
    queue = InMemoryJobQueue()
    clock = FakeClock(NOW)
    dispatcher = Timers(queue, clock, context_enabled=True)
    for elapsed, recover in [(0, True), (1, False), (3, True)]:
        clock.advance(timedelta(hours=elapsed))
        await dispatcher.tick()
        jobs = await queue.claim("background", 10, 60, clock.now())
        (current,) = [j for j in jobs if j.kind == SCHEDULE and j.run_after == clock.now()]
        assert (current.payload.get("catch_up") == "yes") is recover


def test_a_confirmation_that_rests_on_a_machine_message_is_lowered_once() -> None:
    confirmed = replace(ITEM, tier="confirmed")
    signals = Signals(machine_confirmed=True)
    assert decide(confirmed, Signals(), NOW) is None
    assert decide(confirmed, signals, NOW) == "demote"
    lowered = transition(confirmed, "demote", signals, NOW)
    assert (lowered.tier, lowered.importance) == ("observed", confirmed.importance)
    assert decide(lowered, signals, NOW) is None
    assert decide(confirmed, replace(signals, reverted="demote"), NOW) is None
    assert decide(replace(confirmed, status="archived"), signals, NOW) is None
