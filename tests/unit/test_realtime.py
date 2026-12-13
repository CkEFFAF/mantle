"""Event fan-out: owner visibility, channel matching, overflow and backfill."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.auth.principal import _issue_principal
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.core.tenancy import TenantContext
from mantle.gateway.realtime import (
    QUEUE_SIZE,
    EventHub,
    PresenceMessage,
    Subscriber,
    _backfill,
    can_read,
    channel_matches,
    dispatch,
)
from mantle.substrate.events_fakes import InMemoryEventLog, InMemoryOutbox
from mantle.substrate.events_protocol import (
    Event,
    EventActor,
    EventDraft,
    EventPosition,
    StreamEvent,
)
from mantle.substrate.protocol import Owner

ALICE = UUID(int=1)
LAB = UUID(int=9)
PROJECT = f"user:{ALICE}/project:thesis"


def _stream(number: int, owner: Owner, scope: str | None = None) -> StreamEvent:
    event = Event(
        number,
        datetime(2026, 1, 1, tzinfo=UTC),
        owner,
        EventActor("user", ALICE, "session"),
        "record.created",
        {"user_id": str(ALICE)},
        scope,
        None,
        "internal",
    )
    return StreamEvent(EventPosition(7, number), event)


def test_visibility_follows_the_tenant_read_rule() -> None:
    alice = _issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE, group_ids=(LAB,))
    assert can_read(alice, Owner.user(ALICE))
    assert can_read(alice, Owner.group(LAB))
    assert can_read(alice, Owner.global_())
    assert not can_read(alice, Owner.user(UUID(int=2)))
    assert not can_read(alice, Owner.group(UUID(int=10)))


def test_notification_events_are_private_to_the_inbox_channel() -> None:
    row = _stream(1, Owner.user(ALICE))
    event = replace(
        row.event, type="notification.changed", payload={"user_id": str(ALICE), "reason": "updated"}
    )
    changed = replace(row, event=event)
    assert channel_matches("notifications", changed)
    assert not channel_matches("user", changed)
    assert not channel_matches(f"scope:user:{ALICE}", changed)
    assert not channel_matches("notifications", row)
    assert not channel_matches(
        "notifications", replace(row, event=replace(event, owner=Owner.group(LAB)))
    )


def test_scope_channels_cover_descendants_only() -> None:
    inside = _stream(1, Owner.user(ALICE), PROJECT + "/task:a")
    sibling = _stream(2, Owner.user(ALICE), PROJECT + "s")
    assert channel_matches(f"scope:{PROJECT}", inside)
    assert not channel_matches(f"scope:{PROJECT}", sibling)
    assert not channel_matches(f"scope:{PROJECT}", _stream(3, Owner.user(ALICE)))
    assert channel_matches("user", sibling)
    assert not channel_matches("other:x", inside)


def test_hub_publishes_to_matching_channels_and_resyncs_on_overflow() -> None:
    hub = EventHub()
    alice = _issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE)
    subscriber = Subscriber(alice, channels={"user", f"scope:{PROJECT}"})
    hub.add(subscriber)
    hub.publish(_stream(1, Owner.user(ALICE), PROJECT))
    hub.publish(_stream(2, Owner.user(UUID(int=2)), PROJECT))
    frames = [subscriber.queue.get_nowait() for _ in range(subscriber.queue.qsize())]
    assert {frame["ch"] for frame in frames} == {"scope:" + PROJECT, "user"}
    assert {frame["seq"] for frame in frames} == {"7.1"}
    assert hub.position == EventPosition(7, 2)

    for number in range(QUEUE_SIZE + 5):
        hub.publish(_stream(10 + number, Owner.user(ALICE)))
    assert subscriber.channels == {f"scope:{PROJECT}"}
    assert subscriber.queue.qsize() == QUEUE_SIZE
    hub.remove(subscriber)
    assert hub.connections(ALICE) == 0


async def test_dispatch_follows_the_log_and_drops_cached_memberships() -> None:
    clock = FakeClock()
    log = InMemoryEventLog(clock)

    class CountedOutbox(InMemoryOutbox):
        reads = 0

        async def events_since(
            self, position: EventPosition, limit: int = 200
        ) -> list[StreamEvent]:
            self.reads += 1
            return await super().events_since(position, limit)

    outbox = CountedOutbox(log)
    ctx = TenantContext(ALICE)
    draft = EventDraft(Owner.user(ALICE), EventActor("user", ALICE), "user.verified", {})
    await log.append(ctx, draft)
    hub = EventHub()
    subscriber = Subscriber(_issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE))
    subscriber.channels.add("user")
    hub.add(subscriber)
    notices: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()

    class Resolver:
        dropped: list[UUID] = []

        def invalidate(self, *users: UUID) -> None:
            self.dropped.extend(users)

    resolver = Resolver()
    task = asyncio.create_task(dispatch(hub, outbox, notices, resolver))  # type: ignore[arg-type]
    await asyncio.wait_for(hub.ready.wait(), 1)
    assert hub.position == EventPosition(1, 1)  # Older events are not replayed.
    second = await log.append(ctx, draft)
    for _ in range(25):
        notices.put_nowait(("mantle_events", str(second.id)))
    notices.put_nowait(("mantle_cache", f"membership:{ALICE}"))
    message = await asyncio.wait_for(subscriber.queue.get(), 1)
    assert message["seq"] == f"1.{second.id}"
    notices.put_nowait(None)
    await asyncio.wait_for(task, 1)
    assert resolver.dropped == [ALICE]
    assert outbox.reads == 1  # The short batch already reached the visible watermark.


async def test_backfill_stops_at_the_hub_position_and_honours_visibility() -> None:
    clock = FakeClock()
    log = InMemoryEventLog(clock)
    outbox = InMemoryOutbox(log)
    mine = TenantContext(ALICE)
    other = TenantContext(UUID(int=2))
    for ctx in (mine, other, mine, mine):
        owner = Owner.user(ctx.user_id)
        await log.append(
            ctx, EventDraft(owner, EventActor("user", ctx.user_id), "user.verified", {})
        )
    subscriber = Subscriber(_issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE))
    subscriber.channels.add("user")
    complete = await _backfill(subscriber, outbox, "user", EventPosition(1, 0), EventPosition(1, 3))
    assert complete
    seqs = [subscriber.queue.get_nowait()["seq"] for _ in range(subscriber.queue.qsize())]
    assert seqs == ["1.1", "1.3"]


def test_positions_round_trip_and_reject_garbage() -> None:
    position = EventPosition(2**63, 5)
    assert EventPosition.decode(position.encode()) == position
    for bad in ("", "1", "a.b", "1.-2", "1." + "9" * 40):
        try:
            EventPosition.decode(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


async def test_presence_has_a_lease_and_no_durable_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = EventHub()
    clock = FakeClock()
    ch = "conversation:" + str(UUID(int=800))
    alice = _issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE)
    first, second = Subscriber(alice, channels={ch}), Subscriber(alice, channels={ch})
    passive = Subscriber(alice, channels={ch})
    other = Subscriber(
        _issue_principal(kind=PrincipalKind.SESSION, user_id=UUID(int=20)), channels={ch}
    )
    for peer in (first, second, passive, other):
        hub.add(peer)
    state = PresenceMessage(op="presence", ch=ch, activity="typing", cursor=2)
    hub.heartbeat(first, state, clock.now())
    assert "seq" not in await first.next_frame()
    previous = first.visits[ch].expires
    hub.heartbeat(first, state, clock.now())
    assert previous.cancelled()
    await first.next_frame()
    monkeypatch.setattr("mantle.gateway.realtime.PRESENCE_TTL", 0.02)
    hub.heartbeat(second, state, clock.now())
    joined = await first.next_frame()
    assert len(joined["users"]) == 2
    left = await asyncio.wait_for(first.next_frame(), 1)
    assert left["users"] == [{"id": str(ALICE), "activity": "typing", "cursor": 2, "self": True}]
    assert not second.visits and other.queue.empty() and passive.queue.empty()
    assert hub.position == EventPosition(0, 0)
    hub.remove(first)
    assert not first.visits
