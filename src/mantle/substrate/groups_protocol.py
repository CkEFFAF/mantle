"""Groups, their members and the memberships that shape a principal's tenant context."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core import context
from mantle.core.tenancy import TenantContext

from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork

type GroupRole = Literal["owner", "editor", "viewer"]
GROUP_ROLES: tuple[GroupRole, ...] = ("owner", "editor", "viewer")
WRITE_ROLES: frozenset[GroupRole] = frozenset({"owner", "editor"})
MAX_MEMBERSHIPS = 200
MAX_MEMBERS = 500


class GroupNotFound(LookupError):
    """The group does not exist or the caller may not act on it."""


class GroupUserNotFound(LookupError):
    """No active account has the requested username."""


class LastGroupOwner(ValueError):
    """The change would leave the group without an owner."""


class GroupLimitReached(ValueError):
    """A user or group has reached its membership limit."""


@dataclass(frozen=True, slots=True)
class Membership:
    group_id: UUID
    role: GroupRole


@dataclass(frozen=True, slots=True)
class Group:
    id: UUID
    name: str
    created_by: UUID
    created_at: datetime
    updated_at: datetime
    role: GroupRole


@dataclass(frozen=True, slots=True)
class GroupMember:
    user_id: UUID
    username: str
    role: GroupRole
    added_by: UUID
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MemberChange:
    """The outcome of adding, changing or removing one member."""

    user_id: UUID
    role: GroupRole
    changed: bool


def group_event(actor: UUID, event_type: str, group_id: UUID, **fields: str) -> EventDraft:
    """An audit entry in the acting user's own stream.

    A principal's groups are fixed when the request starts, so a group the caller just
    created is not yet writable for them; the actor's stream is always writable.
    """
    request_id = context.request_id.get()
    return EventDraft(
        Owner.user(actor),
        EventActor("user", actor, "session"),
        event_type,
        {"user_id": str(actor), "group_id": str(group_id), **fields},
        request_id=UUID(request_id) if request_id else None,
    )


class GroupStore(Protocol):
    async def memberships(self, user_id: UUID) -> tuple[Membership, ...]:
        """Every group of an active user, read before any tenant context exists."""
        ...

    async def create(
        self,
        ctx: TenantContext,
        group_id: UUID,
        name: str,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Group: ...

    async def list_groups(self, ctx: TenantContext) -> list[Group]: ...

    async def get(self, ctx: TenantContext, group_id: UUID) -> Group | None: ...

    async def rename(
        self,
        ctx: TenantContext,
        group_id: UUID,
        name: str,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Group: ...

    async def list_members(self, ctx: TenantContext, group_id: UUID) -> list[GroupMember]: ...

    async def set_member(
        self,
        ctx: TenantContext,
        group_id: UUID,
        username: str,
        role: GroupRole,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemberChange: ...

    async def remove_member(
        self,
        ctx: TenantContext,
        group_id: UUID,
        user_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemberChange: ...
