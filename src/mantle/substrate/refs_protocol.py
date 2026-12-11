"""References to other objects, with the snapshot shown when the target is unavailable."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import ContentSource

from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork

type RefKind = Literal["record", "memory", "scope", "url"]
REF_KINDS: tuple[RefKind, ...] = ("record", "memory", "scope", "url")
MAX_PINS = 50


class RefNotFound(LookupError):
    """The reference, its scope or its target is not visible to the caller."""


class RefForbidden(PermissionError):
    """The caller can read the scope but may not add or pin references in it."""


class InvalidRef(ValueError):
    """The target, position or pin count is not allowed."""


@dataclass(frozen=True, slots=True)
class Ref:
    id: UUID
    owner: Owner
    scope_id: str
    kind: RefKind
    target_id: str
    snapshot: JsonObject
    created_by: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RefDraft:
    id: UUID
    scope_id: str
    kind: RefKind
    target_id: str
    snapshot: JsonObject


@dataclass(frozen=True, slots=True)
class Pin:
    ref: Ref
    position: int
    pinned_by: UUID
    created_at: datetime


def ref_event(
    ctx: TenantContext, ref: Ref, event_type: str, source: ContentSource | None = None
) -> EventDraft:
    request_id = context.request_id.get()
    actor = EventActor(
        "user", ctx.user_id, "pat" if source and source[1].get("kind") == "agent" else "session"
    )
    trust, provenance = source or actor.source()
    return EventDraft(
        ref.owner,
        actor,
        event_type,
        {"user_id": str(ctx.user_id), "ref_id": str(ref.id), "kind": ref.kind},
        scope_id=ref.scope_id,
        request_id=UUID(request_id) if request_id else None,
        trust=trust,
        provenance=provenance,
    )


class RefStore(Protocol):
    async def create(
        self,
        ctx: TenantContext,
        draft: RefDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> Ref: ...

    async def get(self, ctx: TenantContext, ref_id: UUID) -> Ref | None: ...

    async def get_many(self, ctx: TenantContext, ref_ids: tuple[UUID, ...]) -> list[Ref]: ...

    async def backlinks(
        self, ctx: TenantContext, kind: RefKind, target_id: str, *, limit: int = 50
    ) -> list[Ref]: ...

    async def pin(
        self,
        ctx: TenantContext,
        scope_id: str,
        ref_id: UUID,
        position: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> Pin: ...

    async def unpin(
        self,
        ctx: TenantContext,
        scope_id: str,
        ref_id: UUID,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> None: ...

    async def pins(self, ctx: TenantContext, scope_id: str) -> list[Pin]: ...
