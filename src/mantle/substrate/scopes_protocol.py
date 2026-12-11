"""Scopes: the owner-rooted tree that every project, task and bot lives under."""

import re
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

type ScopeKind = Literal["user", "group", "global", "domain", "project", "task", "agent"]
type ChildKind = Literal["domain", "project", "task"]
type ScopeStatus = Literal["active", "archived"]

SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")
MAX_DEPTH = 8
MAX_SETTINGS_BYTES = 16 * 1024
# Which kinds may be created directly under a parent of each kind.
ALLOWED_CHILDREN: dict[str, frozenset[str]] = {
    "user": frozenset({"domain", "project"}),
    "group": frozenset({"domain", "project"}),
    "domain": frozenset({"project"}),
    "project": frozenset({"task"}),
    "task": frozenset({"task"}),
}


class ScopeNotFound(LookupError):
    """The scope does not exist or is not visible to the caller."""


class ScopeForbidden(PermissionError):
    """The caller can see the scope but may not change it."""


class ScopeExists(ValueError):
    """A sibling with the same kind and slug already exists."""


class InvalidScope(ValueError):
    """The requested child kind, slug, depth or settings are not allowed."""


@dataclass(frozen=True, slots=True)
class Scope:
    id: str
    owner: Owner
    kind: str
    parent_id: str | None
    title: str | None
    status: ScopeStatus
    settings: JsonObject
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ScopeChanges:
    title: str | None = None
    status: ScopeStatus | None = None
    settings: JsonObject | None = None


def child_id(parent: Scope, kind: ChildKind, slug: str) -> str:
    if parent.status != "active" or kind not in ALLOWED_CHILDREN.get(parent.kind, frozenset()):
        raise InvalidScope
    if SLUG.fullmatch(slug) is None or parent.id.count("/") + 1 >= MAX_DEPTH:
        raise InvalidScope
    return f"{parent.id}/{kind}:{slug}"


def user_root(user_id: UUID) -> str:
    return f"user:{user_id}"


def can_write(ctx: TenantContext, owner: Owner) -> bool:
    if owner.kind == "user":
        return owner.id == ctx.user_id
    return owner.kind == "group" and owner.id in ctx.group_write_ids


def can_read(ctx: TenantContext, owner: Owner) -> bool:
    return (
        owner.kind == "global"
        or (owner.kind == "user" and owner.id == ctx.user_id)
        or (owner.kind == "group" and owner.id in ctx.group_ids)
    )


def scope_event(
    ctx: TenantContext, scope: Scope, event_type: str, source: ContentSource | None = None
) -> EventDraft:
    request_id = context.request_id.get()
    actor = EventActor("user", ctx.user_id, "session")
    trust, provenance = source or actor.source()
    return EventDraft(
        scope.owner,
        actor,
        event_type,
        {"user_id": str(ctx.user_id), "kind": scope.kind},
        scope_id=scope.id,
        request_id=UUID(request_id) if request_id else None,
        trust=trust,
        provenance=provenance,
    )


class ScopeStore(Protocol):
    async def roots(self, ctx: TenantContext, now: datetime) -> list[Scope]:
        """The caller's own root (created on first use) and the roots of its groups."""
        ...

    async def get(self, ctx: TenantContext, scope_id: str) -> Scope | None: ...

    async def children(
        self, ctx: TenantContext, parent_id: str, *, after: str | None = None, limit: int = 50
    ) -> list[Scope]: ...

    async def create(
        self,
        ctx: TenantContext,
        parent_id: str,
        kind: ChildKind,
        slug: str,
        title: str | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> Scope: ...

    async def update(
        self,
        ctx: TenantContext,
        scope_id: str,
        changes: ScopeChanges,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        source: ContentSource | None = None,
    ) -> Scope: ...
