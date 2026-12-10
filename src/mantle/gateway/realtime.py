"""The event dispatcher and WebSocket hub (M2-06).

One dispatcher per server process follows the event log in delivery order (see
migration 0022) and fans events out to the WebSocket connections of this process. A
connection sees an event only if its principal could read the event's owner, the same
rule the tenant policies apply, and only on channels it subscribed to.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from mantle.auth.memberships import MembershipResolver
from mantle.core.errors import MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock
from mantle.core.settings import Settings
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.events import PostgresEventLog, PostgresOutbox
from mantle.substrate.events_protocol import EventPosition, Outbox, StreamEvent
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.notifications import Notice, listen
from mantle.substrate.protocol import Owner
from mantle.substrate.scopes import PostgresScopeStore

from .authentication import socket_principal, token_service
from .readiness import DatabaseProvider

_LOGGER = logging.getLogger(__name__)
MAX_CONNECTIONS_PER_USER = 20
MAX_CHANNELS = 200
QUEUE_SIZE = 1000
BACKFILL_LIMIT = 1000
POLL_SECONDS = 2.0
REAUTHENTICATE_SECONDS = 60.0
MEMBERSHIP_SECONDS = 10.0
CLOSE_UNAUTHENTICATED = 4401
CLOSE_TOO_MANY = 4429
CLOSE_POLICY = 1008
CLOSE_TRY_LATER = 1013

type Frame = dict[str, object]
type Authenticate = Callable[[], Awaitable[Principal | None]]
type ChannelCheck = Callable[[Principal, str], Awaitable[bool]]


def can_read(principal: Principal, owner: Owner) -> bool:
    """The tenant read rule (``public.mantle_can_read``) applied to an event's owner."""
    if owner.kind == "global":
        return True
    if owner.kind == "user":
        return owner.id == principal.user_id
    return owner.id in principal.group_ids


def channel_matches(channel: str, event: StreamEvent) -> bool:
    if channel == "user":
        return True
    if channel.startswith("conversation:"):
        return event.event.type.startswith(("conversation.", "message.", "summary.")) and (
            event.event.payload.get("conversation_id") == channel.removeprefix("conversation:")
        )
    scope = channel.removeprefix("scope:")
    scope_id = event.event.scope_id
    return (
        scope != channel
        and scope_id is not None
        and (scope_id == scope or scope_id.startswith(scope + "/"))
    )


def frame(channel: str, stream: StreamEvent) -> Frame:
    event = stream.event
    return {
        "ch": channel,
        "seq": stream.position.encode(),
        "type": event.type,
        "data": {
            "id": event.id,
            "ts": event.ts.isoformat(),
            "owner_kind": event.owner.kind,
            "owner_id": str(event.owner.id),
            "scope_id": event.scope_id,
            "actor": {
                "kind": event.actor.kind,
                "id": None if event.actor.id is None else str(event.actor.id),
                "via": event.actor.via,
            },
            "payload": dict(event.payload),
            "trust": event.trust,
        },
    }


@dataclass(eq=False)
class Subscriber:
    principal: Principal
    queue: asyncio.Queue[Frame] = field(default_factory=lambda: asyncio.Queue(QUEUE_SIZE))
    channels: set[str] = field(default_factory=set)

    def offer(self, message: Frame) -> None:
        if self.queue.full():
            channel = message.get("ch")
            self.channels.discard(str(channel))
            with contextlib.suppress(asyncio.QueueFull):
                self.queue.put_nowait({"op": "resync", "ch": channel})
            return
        self.queue.put_nowait(message)


class EventHub:
    def __init__(self) -> None:
        self.position = EventPosition(0, 0)
        self.ready = asyncio.Event()
        self._subscribers: set[Subscriber] = set()

    def connections(self, user_id: UUID) -> int:
        return sum(1 for s in self._subscribers if s.principal.user_id == user_id)

    def add(self, subscriber: Subscriber) -> None:
        self._subscribers.add(subscriber)

    def remove(self, subscriber: Subscriber) -> None:
        self._subscribers.discard(subscriber)

    def publish(self, stream: StreamEvent) -> None:
        for subscriber in list(self._subscribers):
            if not can_read(subscriber.principal, stream.event.owner):
                continue
            for channel in list(subscriber.channels):
                if channel_matches(channel, stream):
                    subscriber.offer(frame(channel, stream))
        self.position = stream.position


async def dispatch(
    hub: EventHub,
    outbox: Outbox,
    notices: asyncio.Queue[Notice],
    resolver: MembershipResolver | None,
) -> None:
    """Follow the event log until the notification connection ends."""
    hub.position = await outbox.watermark()
    hub.ready.set()
    while True:
        try:
            notice = await asyncio.wait_for(notices.get(), POLL_SECONDS)
        except TimeoutError:
            notice = ("mantle_events", "")
        if notice is None:
            return
        channel, payload = notice
        if channel == "mantle_cache" and resolver is not None and payload.startswith("membership:"):
            with contextlib.suppress(ValueError):
                resolver.invalidate(UUID(payload.removeprefix("membership:")))
            continue
        while batch := await outbox.events_since(hub.position, 200):
            for stream in batch:
                hub.publish(stream)


@asynccontextmanager
async def run_realtime(
    app: FastAPI, config: Settings, outbox_for: Callable[[], Awaitable[Outbox | None]]
) -> AsyncIterator[None]:
    """Run the dispatcher for this process; reconnect after database interruptions."""
    hub = EventHub()
    app.state.event_hub = hub
    if "m2" not in config.features or config.database_url is None:
        yield
        return
    dsn = config.database_url.get_secret_value()

    async def follow() -> None:
        delay = 0.5
        while True:
            try:
                outbox = await outbox_for()
                if outbox is not None:
                    async with listen(dsn, ("mantle_events", "mantle_cache")) as notices:
                        delay = 0.5
                        await dispatch(
                            hub, outbox, notices, getattr(app.state, "memberships", None)
                        )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                _LOGGER.warning("Event dispatcher interrupted: %s", type(error).__name__)
            hub.ready.clear()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)

    task = asyncio.create_task(follow(), name="mantle-event-dispatcher")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


Channel = Annotated[str, StringConstraints(min_length=4, max_length=1030)]


class ChannelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Channel
    cursor: Annotated[str, StringConstraints(max_length=41)] | None = None


class ClientMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: str = Field(pattern=r"^(subscribe|unsubscribe|ping)$")
    channels: list[ChannelRequest] = Field(default_factory=list, max_length=MAX_CHANNELS)


async def _backfill(
    subscriber: Subscriber,
    outbox: Outbox,
    channel: str,
    cursor: EventPosition,
    until: EventPosition,
) -> bool:
    """Send events in (cursor, until] on one channel; False if there are too many."""
    sent = 0
    position = cursor
    while position < until:
        batch = await outbox.events_since(position, 200)
        if not batch:
            return True
        for stream in batch:
            if stream.position > until:
                return True
            position = stream.position
            if can_read(subscriber.principal, stream.event.owner) and channel_matches(
                channel, stream
            ):
                sent += 1
                if sent > BACKFILL_LIMIT:
                    return False
                subscriber.offer(frame(channel, stream))
    return True


async def serve_socket(
    websocket: WebSocket,
    hub: EventHub,
    outbox: Outbox,
    principal: Principal,
    subprotocol: str | None,
    authenticate: Authenticate,
    refresh: Callable[[Principal], Awaitable[Principal]],
    allowed: ChannelCheck,
) -> None:
    if hub.connections(principal.user_id) >= MAX_CONNECTIONS_PER_USER:
        await websocket.close(CLOSE_TOO_MANY)
        return
    await websocket.accept(subprotocol=subprotocol)
    subscriber = Subscriber(principal)
    hub.add(subscriber)

    async def send() -> None:
        while True:
            await websocket.send_text(
                json.dumps(await subscriber.queue.get(), separators=(",", ":"))
            )

    async def watch() -> None:
        elapsed = 0.0
        while True:
            await asyncio.sleep(MEMBERSHIP_SECONDS)
            elapsed += MEMBERSHIP_SECONDS
            if elapsed >= REAUTHENTICATE_SECONDS:
                elapsed = 0.0
                current = await authenticate()
                if current is None:
                    await websocket.close(CLOSE_UNAUTHENTICATED)
                    return
                subscriber.principal = current
            subscriber.principal = await refresh(subscriber.principal)
            for channel in list(subscriber.channels):
                if not await allowed(subscriber.principal, channel):
                    subscriber.channels.discard(channel)
                    subscriber.offer({"op": "revoked", "ch": channel})

    async def receive() -> None:
        while True:
            raw = await websocket.receive_text()
            try:
                if len(raw) > 64 * 1024:
                    raise ValueError
                message = ClientMessage.model_validate_json(raw)
            except (ValidationError, ValueError):
                subscriber.offer({"op": "error", "code": "validation_failed"})
                continue
            if message.op == "ping":
                subscriber.offer({"op": "pong"})
                continue
            for request in message.channels:
                if message.op == "unsubscribe":
                    subscriber.channels.discard(request.name)
                    continue
                if len(subscriber.channels) >= MAX_CHANNELS:
                    subscriber.offer({"op": "error", "code": "rate_limited", "ch": request.name})
                    continue
                try:
                    cursor = (
                        None if request.cursor is None else EventPosition.decode(request.cursor)
                    )
                except ValueError:
                    subscriber.offer(
                        {"op": "error", "code": "validation_failed", "ch": request.name}
                    )
                    continue
                if not await allowed(subscriber.principal, request.name):
                    subscriber.offer({"op": "error", "code": "not_found", "ch": request.name})
                    continue
                until = hub.position
                subscriber.channels.add(request.name)
                subscriber.offer({"op": "subscribed", "ch": request.name, "seq": until.encode()})
                if cursor is not None and cursor < until:
                    if not await _backfill(subscriber, outbox, request.name, cursor, until):
                        subscriber.channels.discard(request.name)
                        subscriber.offer({"op": "resync", "ch": request.name})

    tasks = [asyncio.create_task(job()) for job in (send, watch, receive)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        hub.remove(subscriber)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, Exception):
                await task


def _origin(url: str | None) -> str | None:
    if url is None:
        return None
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def install(app: FastAPI, config: Settings) -> None:
    app.state.public_origin = _origin(config.public_url)

    @app.websocket("/v1/ws")
    async def events_socket(websocket: WebSocket) -> None:
        hub: EventHub = app.state.event_hub
        provider: DatabaseProvider = app.state.databases
        database = await provider.get()
        try:
            await asyncio.wait_for(hub.ready.wait(), 5)
        except TimeoutError:
            database = None
        if database is None:
            await websocket.close(CLOSE_TRY_LATER)
            return
        outbox = PostgresOutbox(database)
        clock: Clock = app.state.login_clock
        events = PostgresEventLog(database, clock)
        conversations = PostgresConversationStore(database, events)

        async def authenticate() -> Principal | None:
            return (await socket_principal(websocket))[0]

        async def refresh(principal: Principal) -> Principal:
            resolver: MembershipResolver = app.state.memberships
            groups = PostgresGroupStore(database, events)
            return await resolver.attach(principal, groups.memberships)

        async def allowed(principal: Principal, channel: str) -> bool:
            operation = GrantOperation.EVENTS_READ
            if channel == "user":
                scope = f"user:{principal.user_id}"
            elif channel.startswith("scope:"):
                scope = channel.removeprefix("scope:")
            elif channel.startswith("conversation:"):
                raw_id = channel.removeprefix("conversation:")
                try:
                    conversation_id = UUID(raw_id)
                except ValueError:
                    return False
                if raw_id != str(conversation_id):
                    return False
                conversation = await conversations.get(principal.tenant(), conversation_id)
                if conversation is None:
                    return False
                scope = conversation.scope_id
                operation = GrantOperation.CONVERSATIONS_READ
            else:
                return False
            try:
                await (await token_service(websocket)).require_grant(principal, operation, scope)
            except MantleError:
                return False
            if not channel.startswith("scope:"):
                return True
            scopes = PostgresScopeStore(database, events)
            return await scopes.get(principal.tenant(), scope) is not None

        principal, subprotocol = await socket_principal(websocket)
        if principal is None:
            await websocket.close(CLOSE_UNAUTHENTICATED)
            return
        await serve_socket(
            websocket, hub, outbox, principal, subprotocol, authenticate, refresh, allowed
        )
