"""Audit persistence and metadata-only outbox contracts."""

import re
from collections.abc import Mapping, Set
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, known_origin, origin

from .protocol import Owner, UnitOfWork

type ActorKind = Literal["user", "bot", "device", "system", "plugin", "app"]
type ActorVia = Literal["session", "pat", "device", "agent", "internal"]
type AccountEventType = Literal[
    "user.registered",
    "user.verified",
    "login.succeeded",
    "login.failed",
    "account.locked",
    "session.created",
    "session.revoked",
    "password.changed",
    "password.reset",
    "email.changed",
    "user.deletion_requested",
    "user.deletion_cancelled",
    "credential.added",
    "credential.removed",
    "credential.counter_rejected",
    "token.created",
    "token.revoked",
]
_CONSUMER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_SCOPE_SUFFIX = re.compile(
    r"(?:/(?:(?:user|group|global|domain|project|task|agent|device|session):)?[a-z0-9-]{1,64})*"
)
_BIGINT_MAX = (1 << 63) - 1


@dataclass(frozen=True, slots=True)
class EventActor:
    kind: ActorKind
    id: UUID | None
    via: ActorVia | None = None

    def __post_init__(self) -> None:
        if self.kind not in ("user", "bot", "device", "system", "plugin", "app"):
            raise ValueError("Unknown event actor kind")
        if self.id is None:
            if self.kind != "system":
                raise ValueError("An event actor id is required")
        elif not isinstance(self.id, UUID):
            raise TypeError("Event actor id must be a UUID")
        if self.via not in (None, "session", "pat", "device", "agent", "internal"):
            raise ValueError("Unknown event authentication channel")

    def source(self) -> tuple[TrustLevel, JsonObject]:
        if self.via in ("pat", "agent") or self.kind in ("plugin", "app"):
            return "untrusted", origin("agent", f"{self.kind}:{self.id}")
        if self.via == "device" or self.kind == "device":
            return "untrusted", origin("device", f"{self.kind}:{self.id}")
        if self.kind == "system":
            return "trusted", origin("system", f"system:{self.id or 'mantle'}")
        if self.kind == "bot":
            return "internal", origin("bot", f"bot:{self.id}", bot_id=self.id)
        return "trusted", origin("user", f"user:{self.id}")


@dataclass(frozen=True, slots=True)
class EventDraft:
    owner: Owner
    actor: EventActor
    type: str
    payload: Mapping[str, JsonValue]
    scope_id: str | None = None
    request_id: UUID | None = None
    trust: TrustLevel | None = None
    provenance: Mapping[str, JsonValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.scope_id is not None:
            prefix = f"{self.owner.kind}:{self.owner.id}"
            if (
                not self.scope_id.startswith(prefix)
                or _SCOPE_SUFFIX.fullmatch(self.scope_id, len(prefix)) is None
            ):
                raise ValueError("Event scope must be a valid path for the event owner")
        if self.trust not in (None, "trusted", "internal", "untrusted"):
            raise ValueError("Unknown event trust level")

    def source(self) -> tuple[TrustLevel, JsonObject]:
        trust, provenance = self.actor.source()
        return self.trust or trust, known_origin(self.provenance) or provenance


def account_event(
    user_id: UUID, event_type: AccountEventType, metadata: Mapping[str, JsonValue] | None = None
) -> EventDraft:
    if event_type not in (
        "user.registered",
        "user.verified",
        "login.succeeded",
        "login.failed",
        "account.locked",
        "session.created",
        "session.revoked",
        "password.changed",
        "password.reset",
        "email.changed",
        "user.deletion_requested",
        "user.deletion_cancelled",
        "credential.added",
        "credential.removed",
        "credential.counter_rejected",
        "token.created",
        "token.revoked",
    ):
        raise ValueError("Account audit type is not allowed")
    request_id = context.request_id.get()
    return EventDraft(
        owner=Owner.user(user_id),
        actor=EventActor("system", None, "internal"),
        type=event_type,
        payload={**(metadata or {}), "user_id": str(user_id)},
        request_id=UUID(request_id) if request_id else None,
    )


def management_event(
    admin_id: UUID, event_type: str, metadata: Mapping[str, JsonValue]
) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        owner=Owner.user(admin_id),
        actor=EventActor("user", admin_id, "session"),
        type=event_type,
        payload=metadata,
        request_id=UUID(request_id) if request_id else None,
    )


@dataclass(frozen=True, slots=True)
class Event:
    id: int
    ts: datetime
    owner: Owner
    actor: EventActor
    type: str
    payload: Mapping[str, JsonValue]
    scope_id: str | None
    request_id: UUID | None
    trust: TrustLevel
    provenance: Mapping[str, JsonValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))
        provenance = known_origin(self.provenance)
        if not provenance:
            # Older writers did not always record the authentication channel on the actor.
            provenance = origin("unknown", f"event:{self.id}")
            object.__setattr__(self, "trust", "untrusted")
        object.__setattr__(self, "provenance", MappingProxyType(provenance))


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    id: int
    owner: Owner
    scope_id: str | None
    type: str


@dataclass(frozen=True, slots=True, order=True)
class EventPosition:
    """A place in the delivery order: the writing transaction id, then the event id."""

    xid: int
    id: int

    def __post_init__(self) -> None:
        if not (0 <= self.xid < 2**64 and 0 <= self.id < 2**63):
            raise ValueError("Invalid event position")

    def encode(self) -> str:
        return f"{self.xid}.{self.id}"

    @classmethod
    def decode(cls, value: str) -> "EventPosition":
        xid, separator, event_id = value.partition(".")
        if not separator or not xid.isdigit() or not event_id.isdigit() or len(value) > 41:
            raise ValueError("Invalid event position")
        return cls(int(xid), int(event_id))


@dataclass(frozen=True, slots=True)
class StreamEvent:
    position: EventPosition
    event: Event


class ForbiddenEventOwner(PermissionError):
    """The tenant may not append events for the requested owner."""


class EventLog(Protocol):
    async def append(
        self, ctx: TenantContext | None, event: EventDraft, *, uow: UnitOfWork | None = None
    ) -> Event: ...

    async def list(
        self,
        ctx: TenantContext | None,
        *,
        scope_id: str | None = None,
        types: Set[str] | None = None,
        after: int | None = None,
        limit: int = 50,
        uow: UnitOfWork | None = None,
    ) -> list[Event]: ...


class Outbox(Protocol):
    async def cursor(self, consumer: str) -> int: ...

    async def advance_cursor(self, consumer: str, event_id: int) -> int: ...

    async def events_after(self, after: int, limit: int = 50) -> list[OutboxEvent]: ...

    async def watermark(self) -> EventPosition:
        """The position before every event whose transaction is still running."""
        ...

    async def events_since(self, position: EventPosition, limit: int = 200) -> list[StreamEvent]:
        """Events after ``position`` whose transactions have all ended, in delivery order."""
        ...


def require_event_owner(ctx: TenantContext, owner: Owner) -> None:
    if owner.kind == "user" and owner.id == ctx.user_id:
        return
    if owner.kind == "group" and owner.id in ctx.group_write_ids:
        return
    raise ForbiddenEventOwner("The tenant cannot write events for this owner")


def validate_event_id(event_id: int) -> None:
    if (
        not isinstance(event_id, int)
        or isinstance(event_id, bool)
        or not 0 <= event_id <= _BIGINT_MAX
    ):
        raise ValueError("Event id must be a nonnegative bigint")


def validate_page(after: int | None, limit: int) -> None:
    if after is not None:
        validate_event_id(after)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
        raise ValueError("Event page limit must be between 1 and 200")


def validate_consumer(consumer: str) -> None:
    if _CONSUMER.fullmatch(consumer) is None:
        raise ValueError("Invalid outbox consumer name")
