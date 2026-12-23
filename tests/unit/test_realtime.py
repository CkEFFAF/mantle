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
    frame,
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


def test_device_channel_carries_only_the_changed_id() -> None:
    row = _stream(1, Owner.user(ALICE))
    device = str(UUID(int=5))
    payload = {"user_id": str(ALICE), "device_id": device, "grantee_id": str(LAB)}
    for kind in ("device.online", "device.offline", "device.inventory_changed", "grant.revoked"):
        changed = replace(row, event=replace(row.event, type=kind, payload=payload))
        assert channel_matches("devices", changed)
        assert frame("devices", changed) == {
            "ch": "devices",
            "seq": changed.position.encode(),
            "type": kind,
            "data": {"device_id": device},
        }
        grouped = replace(changed, event=replace(changed.event, owner=Owner.group(LAB)))
        assert not channel_matches("devices", grouped)
    assert not channel_matches("devices", row)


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


async def test_transfer_hints_are_ephemeral_personal_and_coalesced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("mantle.gateway.realtime.TRANSFER_INTERVAL", 0.001)
    hub = EventHub()
    notices: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()
    outbox = InMemoryOutbox(InMemoryEventLog(FakeClock()))
    session = _issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE)
    alice = Subscriber(session, channels={"transfers"})
    others = [
        Subscriber(session, channels={"user"}),
        Subscriber(
            _issue_principal(kind=PrincipalKind.SESSION, user_id=LAB), channels={"transfers"}
        ),
        Subscriber(_issue_principal(kind=PrincipalKind.PAT, user_id=ALICE), channels={"transfers"}),
    ]
    for peer in [alice, *others]:
        hub.add(peer)
    for _ in range(50):
        notices.put_nowait(("mantle_transfers", str(ALICE)))
    notices.put_nowait(("mantle_transfers", "not-an-id"))
    notices.put_nowait(None)
    await dispatch(hub, outbox, notices, None)
    await asyncio.sleep(0.02)
    assert alice.queue.qsize() == 1
    hub.transfers_changed(ALICE)
    await asyncio.sleep(0.02)
    assert alice.queue.qsize() == 1  # Slow reader, already queued.
    expected = {"ch": "transfers", "type": "transfer.progress"}
    assert await alice.next_frame() == expected
    hub.transfers_changed(ALICE)
    assert await asyncio.wait_for(alice.next_frame(), 1) == expected
    assert all(peer.queue.empty() for peer in others)
    hub.transfers_changed(ALICE)
    hub.remove(alice)
    await asyncio.sleep(0.02)
    assert alice.queue.empty()


async def test_transfer_overflow_resyncs_and_unsubscribe_cancels_pending_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("mantle.gateway.realtime.TRANSFER_INTERVAL", 0.001)
    peer = Subscriber(
        _issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE),
        channels={"transfers"},
        queue=asyncio.Queue(1),
    )
    peer.schedule_transfers()
    peer.channels.clear()
    await asyncio.sleep(0.02)
    assert peer.queue.empty() and peer.transfer_timer is None
    peer.channels.add("transfers")
    peer.offer({"op": "pong"})
    peer.schedule_transfers()
    await asyncio.sleep(0.02)
    assert "transfers" not in peer.channels
    assert await peer.next_frame() == {"op": "pong"}
    assert await asyncio.wait_for(peer.next_frame(), 1) == {"op": "resync", "ch": "transfers"}


async def test_transfer_hints_do_not_delay_polling_for_missed_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("mantle.gateway.realtime.POLL_SECONDS", 0.03)
    log = InMemoryEventLog(FakeClock())
    hub = EventHub()
    peer = Subscriber(
        _issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE), channels={"user"}
    )
    hub.add(peer)
    notices: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()

    async def continuous_hints() -> None:
        while True:
            notices.put_nowait(("mantle_transfers", str(ALICE)))
            await asyncio.sleep(0.002)

    task = asyncio.create_task(dispatch(hub, InMemoryOutbox(log), notices, None))
    hints = asyncio.create_task(continuous_hints())
    try:
        await asyncio.wait_for(hub.ready.wait(), 1)
        draft = EventDraft(Owner.user(ALICE), EventActor("user", ALICE), "user.verified", {})
        await log.append(TenantContext(ALICE), draft)  # No corresponding mantle_events notice.
        frame = await asyncio.wait_for(peer.next_frame(), 1)
        assert frame["type"] == "user.verified"
    finally:
        hints.cancel()
        await asyncio.gather(hints, return_exceptions=True)
        notices.put_nowait(None)
        await asyncio.wait_for(task, 1)


async def test_listener_reconnect_refreshes_subscribers_without_a_new_transfer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("mantle.gateway.realtime.TRANSFER_INTERVAL", 0.001)
    hub = EventHub()
    outbox = InMemoryOutbox(InMemoryEventLog(FakeClock()))
    notices: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()
    notices.put_nowait(None)
    await dispatch(hub, outbox, notices, None)
    peer = Subscriber(
        _issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE), channels={"transfers"}
    )
    hub.add(peer)
    notices.put_nowait(None)
    await dispatch(hub, outbox, notices, None)
    assert await asyncio.wait_for(peer.next_frame(), 1) == {
        "ch": "transfers",
        "type": "transfer.progress",
    }
