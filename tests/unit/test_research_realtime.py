"""Research channels are exact-scope invalidations, including during catch-up."""

import asyncio
import json
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi import WebSocket
from pydantic import SecretBytes, ValidationError

from mantle.auth.principal import _issue_principal
from mantle.auth.tokens import TokenService
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.principal import Grant, Principal, PrincipalKind
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.gateway.realtime import (
    ChannelRequest,
    EventHub,
    Subscriber,
    _backfill,
    _research_allowed,
    serve_socket,
)
from mantle.substrate.auth_protocol import TokenStore
from mantle.substrate.events_fakes import InMemoryEventLog, InMemoryOutbox
from mantle.substrate.events_protocol import EventActor, EventDraft, EventPosition
from mantle.substrate.protocol import Owner

ALICE = UUID(int=1)
BOB = UUID(int=2)
SCOPE = f"user:{ALICE}/project:paper"
CHANNEL = f"research:{SCOPE}"
FOREIGN = f"user:{BOB}/project:paper"
SESSION = _issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE)


def _tokens() -> TokenService:
    clock = FakeClock()
    return TokenService(
        AsyncMock(spec=TokenStore), KeyRing(SecretBytes(b"x" * 32), {}), clock, UUID7Source(clock)
    )


def _token(op: str) -> Principal:
    return _issue_principal(
        kind=PrincipalKind.PAT, user_id=ALICE, token_id=UUID(int=5), grants=(Grant(SCOPE, (op,)),)
    )


async def test_only_own_project_with_experiment_read_access_is_subscribable() -> None:
    tokens = _tokens()
    reader = _token("experiments.read")
    assert await _research_allowed(SESSION, SCOPE, tokens)
    assert await _research_allowed(reader, SCOPE, tokens)
    assert not await _research_allowed(reader, SCOPE + "-other", tokens)
    assert not await _research_allowed(_token("experiments.write"), SCOPE, tokens)
    assert not await _research_allowed(_token("events.read"), SCOPE, tokens)
    for invalid in [f"user:{ALICE}", FOREIGN, SCOPE + "/**", SCOPE + "/invalid name"]:
        assert not await _research_allowed(SESSION, invalid, tokens)

    prefix = f"user:{ALICE}/" + ("a" * 60 + "/") * 15 + "project:"
    longest = prefix + "b" * (1024 - len(prefix))
    assert await _research_allowed(SESSION, longest, tokens)
    assert ChannelRequest(name="research:" + longest)
    with pytest.raises(ValidationError):
        ChannelRequest(name="research:" + longest + "a")
    with pytest.raises(ValidationError):
        ChannelRequest(name="scope:" + longest + "a")


async def _events() -> InMemoryOutbox:
    log = InMemoryEventLog(FakeClock())
    for user_id, scope in [(ALICE, SCOPE), (BOB, FOREIGN), (ALICE, SCOPE + "/task:next")]:
        actor = EventActor("system", None)
        run = EventDraft(
            Owner.user(user_id),
            actor,
            "research.run.ended",
            {"id": str(UUID(int=7)), "end_reason": "failed"},
            scope,
        )
        stage = EventDraft(
            Owner.user(user_id), actor, "exp.run.stage", {"id": str(UUID(int=8))}, scope
        )
        await log.append(TenantContext(user_id), run)
        await log.append(TenantContext(user_id), stage)
    return InMemoryOutbox(log)


async def test_live_and_replayed_research_events_never_flow_to_other_channels() -> None:
    outbox = await _events()
    hub = EventHub()
    channels = {CHANNEL, "user", "scope:" + SCOPE, "research:" + FOREIGN}
    subscriber = Subscriber(SESSION, channels=channels)
    hub.add(subscriber)
    start = EventPosition(1, 0)
    for stream in await outbox.events_since(start):
        hub.publish(stream)
    live = [subscriber.queue.get_nowait() for _ in range(subscriber.queue.qsize())]
    assert [dict(message) for message in live] == [
        {
            "ch": CHANNEL,
            "seq": "1.1",
            "type": "research.run.ended",
            "data": {"id": str(UUID(int=7))},
        },
        {"ch": CHANNEL, "seq": "1.2", "type": "exp.run.stage", "data": {"id": str(UUID(int=8))}},
    ]
    for channel in channels:
        assert await _backfill(subscriber, outbox, channel, start, hub.position)
    assert [subscriber.queue.get_nowait() for _ in range(subscriber.queue.qsize())] == live


@pytest.mark.parametrize("replay", [False, True])
async def test_queued_research_frames_are_dropped_after_access_is_lost(replay: bool) -> None:
    outbox = await _events()
    hub = EventHub()
    start = EventPosition(1, 0)
    streams = await outbox.events_since(start)
    if replay:
        hub.position = streams[-1].position
    socket = AsyncMock(spec=WebSocket)
    incoming: asyncio.Queue[str] = asyncio.Queue()
    outgoing: asyncio.Queue[str] = asyncio.Queue()
    socket.receive_text.side_effect = incoming.get
    socket.send_text.side_effect = outgoing.put
    incoming.put_nowait(
        json.dumps({"op": "subscribe", "channels": [{"name": CHANNEL, "cursor": "1.0"}]})
    )
    tokens = _tokens()

    async def allowed(principal: Principal, channel: str) -> bool:
        return await _research_allowed(principal, channel.removeprefix("research:"), tokens)

    task = asyncio.create_task(
        serve_socket(
            socket,
            hub,
            outbox,
            _token("experiments.read"),
            None,
            AsyncMock(return_value=_token("events.read")),
            AsyncMock(),
            allowed,
        )
    )
    try:
        assert json.loads(await asyncio.wait_for(outgoing.get(), 2))["op"] == "subscribed"
        if not replay:
            for stream in streams:
                hub.publish(stream)
        assert json.loads(await asyncio.wait_for(outgoing.get(), 2)) == {
            "op": "revoked",
            "ch": CHANNEL,
        }
        incoming.put_nowait(json.dumps({"op": "ping"}))
        assert json.loads(await asyncio.wait_for(outgoing.get(), 2)) == {"op": "pong"}
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
