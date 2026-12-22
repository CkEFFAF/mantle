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
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from itertools import chain
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

from mantle.auth.memberships import MembershipResolver
from mantle.auth.tokens import TokenService
from mantle.core.errors import MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock
from mantle.core.settings import Settings
from mantle.files.documents import Documents
from mantle.files.service import Library
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.events import PostgresEventLog, PostgresOutbox
from mantle.substrate.events_protocol import EventPosition, Outbox, StreamEvent
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_protocol import LibraryError, Missing, QuotaExceeded
from mantle.substrate.notifications import Notice, listen
from mantle.substrate.protocol import Owner
from mantle.substrate.research_protocol import InvalidResearch, check_scope
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskFilter

from .authentication import socket_principal, token_service
from .document_channel import MAX_WIRE, DocumentChannel, DocumentMessage
from .readiness import DatabaseProvider

_LOGGER = logging.getLogger(__name__)
MAX_CONNECTIONS_PER_USER = 20
MAX_CHANNELS = 200
QUEUE_SIZE = 1000
BACKFILL_LIMIT = 1000
POLL_SECONDS = 2.0
EVENT_BATCH_INTERVAL = 0.01
EVENT_BATCH_SIZE = 200
REAUTHENTICATE_SECONDS = 60.0
MEMBERSHIP_SECONDS = 10.0
PRESENCE_TTL = 30.0
TRANSFER_INTERVAL = 0.5
CLOSE_UNAUTHENTICATED = 4401
CLOSE_TOO_MANY = 4429
CLOSE_POLICY = 1008
CLOSE_TRY_LATER = 1013

# What can change a device card (spec 0014 §2.4). Grants are written to both users' streams.
DEVICE_EVENTS = frozenset(
    {
        "device.enrolled",
        "device.online",
        "device.offline",
        "device.inventory_changed",
        "device.updated",
        "device.revoked",
        "grant.created",
        "grant.changed",
        "grant.revoked",
    }
)

type Frame = dict[str, object]
type Authenticate = Callable[[], Awaitable[Principal | None]]
type ChannelCheck = Callable[[Principal, str], Awaitable[bool]]
type PrepareFrame = Callable[[Principal, Frame], Awaitable[Frame | None]]


class _SharedFrame(dict[str, object]):
    """One set of event metadata, encoded once for all subscribers of its channel."""

    def __init__(self, message: Frame) -> None:
        super().__init__(message)
        self.encoded = json.dumps(message, separators=(",", ":"))


def can_read(principal: Principal, owner: Owner) -> bool:
    """The tenant read rule (``public.mantle_can_read``) applied to an event's owner."""
    if owner.kind == "global":
        return True
    if owner.kind == "user":
        return owner.id == principal.user_id
    return owner.id in principal.group_ids


async def _research_allowed(principal: Principal, scope: str, tokens: TokenService) -> bool:
    if principal.kind not in (PrincipalKind.SESSION, PrincipalKind.PAT):
        return False
    try:
        check_scope(principal.tenant(), scope)
        await tokens.require_grant(principal, GrantOperation.EXPERIMENTS_READ, scope)
    except (InvalidResearch, MantleError):
        return False
    return True


def channel_matches(channel: str, event: StreamEvent) -> bool:
    if event.event.type.startswith(("research.", "exp.")):
        owner = event.event.owner
        scope_id = event.event.scope_id
        return (
            owner.kind == "user"
            and scope_id is not None
            and scope_id.startswith(f"user:{owner.id}/")
            and "/project:" in scope_id
            and channel == f"research:{scope_id}"
        )
    if channel == "devices":
        return event.event.owner.kind == "user" and event.event.type in DEVICE_EVENTS
    if event.event.type.startswith("notification."):
        return channel == "notifications" and event.event.owner.kind == "user"
    if event.event.type == "message.delta" and not channel.startswith("conversation:"):
        return False
    if channel == "user":
        return True
    if channel.startswith("conversation:"):
        return event.event.type.startswith(("conversation.", "message.", "summary.")) and (
            event.event.payload.get("conversation_id") == channel.removeprefix("conversation:")
        )
    if channel.startswith("sidebar:"):
        return event.event.type.startswith(
            ("bot.", "approval.", "task.", "run.", "trigger.")
        ) and event.event.payload.get("bot_id") == channel.removeprefix("sidebar:")
    if channel.startswith("triggers:"):
        return event.event.type.startswith("trigger.") and event.event.payload.get(
            "bot_id"
        ) == channel.removeprefix("triggers:")
    if channel.startswith("tasks:"):
        return event.event.type.startswith(("task.", "run.")) and (
            event.event.payload.get("bot_id") == channel.removeprefix("tasks:")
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
    if event.type.startswith(("research.", "exp.")):
        return {
            "ch": channel,
            "seq": stream.position.encode(),
            "type": event.type,
            "data": {"id": event.payload.get("id", event.id)},
        }
    if channel == "devices":
        # A hint to reread the overview: no names, permissions or inventory.
        return {
            "ch": channel,
            "seq": stream.position.encode(),
            "type": event.type,
            "data": {"device_id": event.payload.get("device_id")},
        }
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
            "provenance": dict(event.provenance),
        },
    }


class PresenceMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    op: Literal["presence"]
    ch: str = Field(max_length=49, pattern=r"^(conversation|document):[a-f0-9-]{36}$")
    activity: Literal["reading", "typing", "editing"] = "reading"
    cursor: int | None = Field(default=None, ge=0, le=2147483647)


@dataclass
class Visit:
    state: PresenceMessage
    expires: asyncio.TimerHandle
    updated_at: datetime


type Stages = Callable[[Principal, str], Awaitable[list[Frame]]]


@dataclass(eq=False)
class Subscriber:
    principal: Principal
    queue: asyncio.Queue[Frame] = field(default_factory=lambda: asyncio.Queue(QUEUE_SIZE))
    channels: set[str] = field(default_factory=set)
    _resync: dict[str, int] = field(default_factory=dict)
    _replay: dict[str, list[Frame]] = field(default_factory=dict)
    _offered: int = 0
    _taken: int = 0
    visits: dict[str, Visit] = field(default_factory=dict)
    transfer_timer: asyncio.TimerHandle | None = None

    def offer(self, message: Frame) -> None:
        if self.queue.full():
            channel = message.get("ch")
            if isinstance(channel, str) and channel in self.channels:
                self.resync(channel)
            return
        self.queue.put_nowait(message)
        self._offered += 1

    def resync(self, channel: str) -> None:
        self.channels.discard(channel)
        self._replay.pop(channel, None)
        if channel in self._resync:
            return
        if self.queue.full():
            self._resync[channel] = self._offered
        else:
            self.offer({"op": "resync", "ch": channel})

    async def next_frame(self) -> Frame:
        if self._resync:
            channel = next(iter(self._resync))
            if self._resync[channel] <= self._taken:
                del self._resync[channel]
                return {"op": "resync", "ch": channel}
        message = await self.queue.get()
        self._taken += 1
        if message.get("type") == "transfer.progress":
            self.transfer_timer = None
        return message

    def schedule_transfers(self) -> None:
        # At most one pending hint per socket, including time spent queued for a slow reader.
        if (
            self.transfer_timer is None
            and "transfers" in self.channels
            and self.principal.kind is PrincipalKind.SESSION
        ):
            self.transfer_timer = asyncio.get_running_loop().call_later(
                TRANSFER_INTERVAL, self._transfer_hint
            )

    def _transfer_hint(self) -> None:
        if "transfers" not in self.channels:
            self.transfer_timer = None
            return
        if self.queue.full():
            self.transfer_timer = None
            self.resync("transfers")
            return
        self.offer({"ch": "transfers", "type": "transfer.progress"})

    def live(self, channel: str, message: Frame) -> None:
        backlog = self._replay.get(channel)
        if backlog is None:
            self.offer(message)
        elif len(backlog) >= QUEUE_SIZE:
            self.resync(channel)
        else:
            backlog.append(message)


class EventHub:
    def __init__(self, on_event: Callable[[StreamEvent], None] | None = None) -> None:
        self.position = EventPosition(0, 0)
        self.initialized = False
        self.ready = asyncio.Event()
        self._on_event = on_event
        self._users: dict[UUID, set[Subscriber]] = {}

    def connections(self, user_id: UUID) -> int:
        return len(self._users.get(user_id, ()))

    def add(self, subscriber: Subscriber) -> None:
        self._users.setdefault(subscriber.principal.user_id, set()).add(subscriber)

    def heartbeat(self, sender: Subscriber, state: PresenceMessage, now: datetime) -> None:
        ch = state.ch
        old = sender.visits.get(ch)
        if old:
            old.expires.cancel()
        timer = asyncio.get_running_loop().call_later(PRESENCE_TTL, self.leave, sender, ch)
        sender.visits[ch] = Visit(state, timer, now)
        self._presence(sender, ch)

    def leave(self, sender: Subscriber, ch: str) -> None:
        old = sender.visits.pop(ch, None)
        if old:
            old.expires.cancel()
            self._presence(sender, ch)

    def _presence(self, sender: Subscriber, ch: str) -> None:
        # Conversations and documents are private in M4. Only opted-in browser
        # connections for this owner participate, never token/event consumers.
        peers = [
            p
            for p in self._users.get(sender.principal.user_id, ())
            if ch in p.visits and ch in p.channels and p.principal.kind is PrincipalKind.SESSION
        ]
        for peer in peers:
            if peer.queue.qsize() >= 8:
                continue
            users = [
                {
                    "id": str(p.principal.user_id),
                    "activity": p.visits[ch].state.activity,
                    "cursor": p.visits[ch].state.cursor,
                    "self": p is peer,
                }
                for p in peers
            ]
            peer.offer({"ch": ch, "type": "presence", "users": users})

    def transfers_changed(self, user_id: UUID) -> None:
        for peer in self._users.get(user_id, ()):
            peer.schedule_transfers()

    def refresh_transfers(self) -> None:
        # LISTEN is not a durable queue. Refresh existing sockets after a DB reconnect.
        for user_id in self._users:
            self.transfers_changed(user_id)

    def remove(self, subscriber: Subscriber) -> None:
        if subscriber.transfer_timer:
            subscriber.transfer_timer.cancel()
            subscriber.transfer_timer = None
        for ch in list(subscriber.visits):
            self.leave(subscriber, ch)
        user = subscriber.principal.user_id
        visible = self._users.get(user)
        if visible is not None:
            visible.discard(subscriber)
            if not visible:
                del self._users[user]

    def document(self, sender: Subscriber, channel: str, message: Frame) -> None:
        for peer in self._users.get(sender.principal.user_id, ()):
            if peer is not sender and channel in peer.channels:
                if peer.queue.qsize() >= 8:
                    peer.resync(channel)
                else:
                    peer.offer(message)

    def publish(self, stream: StreamEvent) -> None:
        if self._on_event is not None:
            self._on_event(stream)
        owner = stream.event.owner
        subscribers: Iterable[Subscriber] = (
            self._users.get(owner.id, ())
            if owner.kind == "user"
            else chain.from_iterable(self._users.values())
        )
        frames: dict[str, Frame] = {}
        for subscriber in subscribers:
            if not can_read(subscriber.principal, owner):
                continue
            for channel in list(subscriber.channels):
                if channel_matches(channel, stream):
                    message = frames.get(channel)
                    if message is None:
                        message = _SharedFrame(frame(channel, stream))
                        frames[channel] = message
                    subscriber.live(channel, message)
        self.position = stream.position


async def dispatch(
    hub: EventHub,
    outbox: Outbox,
    notices: asyncio.Queue[Notice],
    resolver: MembershipResolver | None,
) -> None:
    """Follow the event log until the notification connection ends."""
    if not hub.initialized:
        hub.position = await outbox.watermark()
        hub.initialized = True
    else:
        hub.refresh_transfers()
    hub.ready.set()
    loop = asyncio.get_running_loop()
    next_poll = loop.time() + POLL_SECONDS
    while True:
        try:
            notice = await asyncio.wait_for(notices.get(), max(0.0, next_poll - loop.time()))
        except TimeoutError:
            notice = ("mantle_events", "")
        else:
            if notice is not None and notice[0] == "mantle_events":
                await asyncio.sleep(EVENT_BATCH_INTERVAL)
        should_scan = False
        while notice is not None:
            channel, payload = notice
            if channel == "mantle_transfers":
                with contextlib.suppress(ValueError):
                    hub.transfers_changed(UUID(payload))
            elif (
                channel == "mantle_cache"
                and resolver is not None
                and payload.startswith("membership:")
            ):
                with contextlib.suppress(ValueError):
                    resolver.invalidate(UUID(payload.removeprefix("membership:")))
            else:
                should_scan = True
            try:
                notice = notices.get_nowait()
            except asyncio.QueueEmpty:
                break
        # Even a continuous stream of ephemeral notices must not starve durable events.
        if should_scan or loop.time() >= next_poll:
            next_poll = loop.time() + POLL_SECONDS
            while True:
                batch = await outbox.events_since(hub.position, EVENT_BATCH_SIZE)
                for stream in batch:
                    hub.publish(stream)
                if len(batch) < EVENT_BATCH_SIZE:
                    break
        if notice is None:
            return


@asynccontextmanager
async def run_realtime(
    app: FastAPI,
    config: Settings,
    outbox_for: Callable[[], Awaitable[Outbox | None]],
    *,
    on_event: Callable[[StreamEvent], None] | None = None,
) -> AsyncIterator[None]:
    """Run the dispatcher for this process; reconnect after database interruptions."""
    hub = EventHub(on_event)
    app.state.event_hub = hub
    if "m2" not in config.features or config.database_url is None:
        yield
        return
    dsn = config.database_url.get_secret_value()
    channels = ["mantle_events", "mantle_cache"]
    if "m6" in config.features:
        channels.append("mantle_transfers")

    async def follow() -> None:
        delay = 0.5
        while True:
            try:
                outbox = await outbox_for()
                if outbox is not None:
                    async with listen(dsn, channels) as notices:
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


Channel = (
    Annotated[str, StringConstraints(min_length=4, max_length=1030)]
    | Annotated[str, StringConstraints(pattern="^research:", max_length=1033)]
)


class ChannelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Channel
    cursor: Annotated[str, StringConstraints(max_length=41)] | None = None


class ClientMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["subscribe", "unsubscribe", "ping"]
    channels: list[ChannelRequest] = Field(default_factory=list, max_length=MAX_CHANNELS)


_INCOMING = TypeAdapter(
    Annotated[ClientMessage | DocumentMessage | PresenceMessage, Field(discriminator="op")]
)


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
        if channel not in subscriber.channels:
            return False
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
                if channel not in subscriber.channels:
                    return False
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
    prepare: PrepareFrame | None = None,
    documents: DocumentChannel | None = None,
    clock: Clock | None = None,
    stages: Stages | None = None,
) -> None:
    if hub.connections(principal.user_id) >= MAX_CONNECTIONS_PER_USER:
        await websocket.close(CLOSE_TOO_MANY)
        return
    subscriber = Subscriber(principal)
    hub.add(subscriber)
    try:
        await websocket.accept(subprotocol=subprotocol)
    except BaseException:
        hub.remove(subscriber)
        raise

    dirty: set[str] = set()

    async def close_document(channel: str) -> None:
        if documents and channel in dirty:
            try:
                await documents.close(channel)
                dirty.discard(channel)
            except Missing:
                # The item was trashed or purged before the last editor left.
                dirty.discard(channel)

    async def active_session() -> Principal | None:
        current = await authenticate()
        if (
            current is None
            or current.kind is not PrincipalKind.SESSION
            or current.user_id != subscriber.principal.user_id
        ):
            await websocket.close(CLOSE_UNAUTHENTICATED)
            return None
        return current

    async def send() -> None:
        while True:
            message = await subscriber.next_frame()
            ch = message.get("ch")
            if isinstance(ch, str) and ch.startswith("research:") and "type" in message:
                # A replay or live frame may already be queued when a grant is revoked.
                if ch not in subscriber.channels:
                    continue
                current = await authenticate()
                if current is None or current.user_id != subscriber.principal.user_id:
                    await websocket.close(CLOSE_UNAUTHENTICATED)
                    return
                permitted = await allowed(current, ch)
                if ch not in subscriber.channels:
                    continue
                if not permitted:
                    subscriber.channels.discard(ch)
                    message = {"op": "revoked", "ch": ch}
            if (
                isinstance(ch, str)
                and ch.startswith("document:")
                and message.get("type") == "document.sync"
            ):
                if ch not in subscriber.channels:
                    continue
                if not await allowed(subscriber.principal, ch):
                    subscriber.channels.discard(ch)
                    message = {"op": "revoked", "ch": ch}
            if ch == "transfers" and message.get("type") == "transfer.progress":
                if ch not in subscriber.channels:
                    continue
                current = await active_session()
                if current is None:
                    return
                if ch not in subscriber.channels:
                    continue
                if not await allowed(current, ch):
                    subscriber.channels.discard(ch)
                    message = {"op": "revoked", "ch": ch}
            if isinstance(ch, str) and message.get("type") == "presence":
                if ch not in subscriber.channels or ch not in subscriber.visits or stages is None:
                    continue
                current = await active_session()
                if current is None:
                    return
                if not await allowed(current, ch):
                    subscriber.channels.discard(ch)
                    hub.leave(subscriber, ch)
                    message = {"op": "revoked", "ch": ch}
                else:
                    message = {**message, "bots": await stages(current, ch)}
            if prepare is not None:
                prepared = await prepare(subscriber.principal, message)
                if prepared is None:
                    continue
                message = prepared
            text = (
                message.encoded
                if isinstance(message, _SharedFrame)
                else json.dumps(message, separators=(",", ":"))
            )
            await websocket.send_text(text)

    async def watch() -> None:
        elapsed = 0.0
        while True:
            await asyncio.sleep(MEMBERSHIP_SECONDS)
            elapsed += MEMBERSHIP_SECONDS
            if elapsed >= REAUTHENTICATE_SECONDS:
                elapsed = 0.0
                current = await authenticate()
                if current is None or current.user_id != subscriber.principal.user_id:
                    await websocket.close(CLOSE_UNAUTHENTICATED)
                    return
                subscriber.principal = current
            subscriber.principal = await refresh(subscriber.principal)
            for stale in subscriber.visits.keys() - subscriber.channels:
                hub.leave(subscriber, stale)
            for channel in list(subscriber.channels):
                if not await allowed(subscriber.principal, channel):
                    subscriber.channels.discard(channel)
                    hub.leave(subscriber, channel)
                    subscriber.offer({"op": "revoked", "ch": channel})

    async def receive() -> None:
        while True:
            raw = await websocket.receive_text()
            try:
                if len(raw) > MAX_WIRE + 256:
                    raise ValueError
                message = _INCOMING.validate_json(raw)
                if not isinstance(message, DocumentMessage) and len(raw) > 64 * 1024:
                    raise ValueError
            except (ValidationError, ValueError):
                subscriber.offer({"op": "error", "code": "validation_failed"})
                continue
            if isinstance(message, PresenceMessage):
                ch = message.ch
                if (
                    clock is None
                    or stages is None
                    or subscriber.principal.kind is not PrincipalKind.SESSION
                    or ch not in subscriber.channels
                ):
                    subscriber.offer({"op": "error", "ch": ch, "code": "not_found"})
                    continue
                old = subscriber.visits.get(ch)
                if old and (clock.now() - old.updated_at).total_seconds() < 0.5:
                    continue
                if not old and len(subscriber.visits) >= 24:
                    subscriber.offer({"op": "error", "ch": ch, "code": "rate_limited"})
                    continue
                current = await active_session()
                if current is None:
                    return
                if not await allowed(current, ch) or ch not in subscriber.channels:
                    subscriber.channels.discard(ch)
                    hub.leave(subscriber, ch)
                    subscriber.offer({"op": "revoked", "ch": ch})
                    continue
                hub.heartbeat(subscriber, message, clock.now())
                continue
            if isinstance(message, DocumentMessage):
                ch = message.ch
                if documents is None or ch not in subscriber.channels:
                    subscriber.offer({"op": "error", "ch": ch, "code": "not_found"})
                    continue
                if not await allowed(subscriber.principal, ch):
                    subscriber.channels.discard(ch)
                    subscriber.offer({"op": "revoked", "ch": ch})
                    continue
                if subscriber.queue.qsize() >= 8:
                    subscriber.resync(ch)
                    continue
                try:
                    result = await documents.receive(message)
                except Missing:
                    subscriber.channels.discard(ch)
                    subscriber.offer({"op": "revoked", "ch": ch})
                    continue
                except LibraryError as exc:
                    code = (
                        "quota_exceeded" if isinstance(exc, QuotaExceeded) else "validation_failed"
                    )
                    subscriber.offer({"op": "error", "code": code, "ch": ch})
                    continue
                if result.dirty:
                    dirty.add(ch)
                if result.peers:
                    hub.document(subscriber, ch, result.peers)
                if result.reply:
                    subscriber.offer(result.reply)
                continue
            if message.op == "ping":
                subscriber.offer({"op": "pong"})
                continue
            for request in message.channels:
                if message.op == "unsubscribe":
                    subscriber.channels.discard(request.name)
                    hub.leave(subscriber, request.name)
                    await close_document(request.name)
                    continue
                if request.name in subscriber._resync:
                    continue
                if len(subscriber.channels) + len(subscriber._resync) >= MAX_CHANNELS:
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
                if request.name == "transfers":
                    if await active_session() is None:
                        return
                    # Ephemeral invalidation hints. Every subscription reloads the HTTP snapshot.
                    subscriber.channels.add(request.name)
                    subscriber.offer({"op": "subscribed", "ch": request.name})
                    continue
                if request.name.startswith("document:"):
                    if documents is None or subscriber.queue.qsize() >= 8:
                        subscriber.offer(
                            {"op": "error", "code": "rate_limited", "ch": request.name}
                        )
                        continue
                    try:
                        hello = await documents.hello(request.name)
                    except LibraryError:
                        subscriber.offer({"op": "error", "code": "not_found", "ch": request.name})
                        continue
                    subscriber.channels.add(request.name)
                    subscriber.offer({"op": "subscribed", "ch": request.name})
                    subscriber.offer(hello)
                    continue
                until = hub.position
                subscriber.channels.add(request.name)
                subscriber.offer({"op": "subscribed", "ch": request.name, "seq": until.encode()})
                if cursor is not None and cursor < until and request.name in subscriber.channels:
                    subscriber._replay[request.name] = []
                    if not await _backfill(subscriber, outbox, request.name, cursor, until):
                        subscriber.resync(request.name)
                    backlog = subscriber._replay.pop(request.name, [])
                    for frame_in_order in backlog:
                        if request.name not in subscriber.channels:
                            break
                        subscriber.offer(frame_in_order)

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
        for dirty_channel in list(dirty):
            await close_document(dirty_channel)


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
        try:
            await asyncio.wait_for(hub.ready.wait(), 5)
            # During a restart the dispatcher may still be opening the pool.
            # Read it after readiness so the first reconnect sees the live pool.
            database = await provider.get()
        except TimeoutError:
            database = None
        if database is None:
            await websocket.close(CLOSE_TRY_LATER)
            return
        outbox = PostgresOutbox(database)
        clock: Clock = app.state.login_clock
        events = PostgresEventLog(database, clock)
        conversations = PostgresConversationStore(database, events)
        bots = PostgresBotStore(database, events)

        async def authenticate() -> Principal | None:
            return (await socket_principal(websocket))[0]

        async def refresh(principal: Principal) -> Principal:
            resolver: MembershipResolver = app.state.memberships
            groups = PostgresGroupStore(database, events)
            return await resolver.attach(principal, groups.memberships)

        documents: DocumentChannel | None = None

        async def allowed(principal: Principal, channel: str) -> bool:
            if channel == "transfers":
                enabled = {"m1", "m2", "m6"} <= config.features
                return enabled and principal.kind is PrincipalKind.SESSION
            if channel == "devices":
                # The same callers as GET /v1/devices/overview.
                return "m1" in config.features and principal.kind is PrincipalKind.SESSION
            if channel.startswith("document:"):
                if documents is None:
                    return False
                current = await authenticate()
                return (
                    current is not None
                    and current.kind is PrincipalKind.SESSION
                    and current.user_id == principal.user_id
                    and await documents.allowed(channel)
                )
            if channel.startswith("research:"):
                return "m2" in config.features and await _research_allowed(
                    principal, channel.removeprefix("research:"), await token_service(websocket)
                )
            operation = GrantOperation.EVENTS_READ
            if channel == "notifications":
                if "m4" not in config.features:
                    return False
                operation = GrantOperation.NOTIFICATIONS_READ
                scope = f"user:{principal.user_id}"
            elif channel == "user":
                scope = f"user:{principal.user_id}"
            elif channel.startswith("scope:"):
                scope = channel.removeprefix("scope:")
            elif channel.startswith(("conversation:", "tasks:", "triggers:", "sidebar:")):
                if channel.startswith(("triggers:", "sidebar:")) and (
                    "m5" not in config.features or principal.kind is not PrincipalKind.SESSION
                ):
                    return False
                channel_kind, _, raw_id = channel.partition(":")
                try:
                    subject_id = UUID(raw_id)
                except ValueError:
                    return False
                if raw_id != str(subject_id):
                    return False
                if channel_kind == "conversation":
                    conversation = await conversations.get(principal.tenant(), subject_id)
                    if conversation is None:
                        return False
                    scope = conversation.scope_id
                    operation = GrantOperation.CONVERSATIONS_READ
                else:
                    bot = await bots.get(principal.tenant(), subject_id)
                    if bot is None:
                        return False
                    scope = bot.scope_id
                    operation = GrantOperation.TASKS_READ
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

        async def stages(principal: Principal, channel: str) -> list[Frame]:
            if not channel.startswith("conversation:"):
                return []
            store = PostgresTaskStore(database, events)
            running = await store.list_tasks(
                principal.tenant(),
                TaskFilter(conversation_id=UUID(channel.partition(":")[2]), status="running"),
                limit=24,
            )
            active: dict[UUID, Frame] = {}
            for task in running:
                stage = task.progress.get("stage")
                # Stage strings can contain model text. Only advertise known states.
                if stage not in (
                    "thinking",
                    "generating",
                    "planning",
                    "executing",
                    "waiting",
                    "tool",
                ):
                    stage = "running"
                active.setdefault(task.bot_id, {"id": str(task.bot_id), "stage": stage})
            return list(active.values())

        async def prepare(principal: Principal, frame_to_send: Frame) -> Frame | None:
            if frame_to_send.get("type") != "message.delta":
                return frame_to_send
            channel = frame_to_send.get("ch")
            data = frame_to_send.get("data")
            if not isinstance(channel, str) or not isinstance(data, dict):
                return None
            if not channel.startswith("conversation:") or not await allowed(principal, channel):
                return None
            payload = data.get("payload")
            if not isinstance(payload, dict):
                return None
            message = await conversations.get_message(
                principal.tenant(), UUID(payload["message_id"])
            )
            start, end = payload["start"], payload["end"]
            if (
                message is None
                or message.status == "redacted"
                or str(message.conversation_id) != channel.removeprefix("conversation:")
            ):
                return None
            if not 0 <= start < end <= len(message.text):
                return {"op": "resync", "ch": channel}
            return {**frame_to_send, "data": {**data, "delta": message.text[start:end]}}

        principal, subprotocol = await socket_principal(websocket)
        if principal is None:
            await websocket.close(CLOSE_UNAUTHENTICATED)
            return
        if "m4" in config.features and principal.kind is PrincipalKind.SESSION:
            state = app.state
            documents = DocumentChannel(
                Documents(
                    Library(
                        PostgresLibraryStore(database, clock),
                        state.library_objects,
                        state.library_staging,
                        principal.tenant(),
                        clock,
                        state.library_ids,
                        state.library_quota,
                    )
                ),
                state.library_slots,
            )
        await serve_socket(
            websocket,
            hub,
            outbox,
            principal,
            subprotocol,
            authenticate,
            refresh,
            allowed,
            prepare,
            documents,
            clock,
            stages if documents else None,
        )
