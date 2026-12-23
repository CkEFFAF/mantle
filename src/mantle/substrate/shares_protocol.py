"""Device sharing records and the boundary for bilateral grant changes."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .devices_protocol import CapabilityAd, DeviceStatus
from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork

type GrantState = Literal["pending_confirmation", "active", "rejected"]
type GrantStatus = Literal[
    "pending_confirmation", "active", "rejected", "revoking", "revoked", "expired"
]


def share_event(owner: UUID, actor: UUID, event_type: str, payload: JsonObject) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        Owner.user(owner),
        EventActor("user", actor, "session"),
        event_type,
        {"user_id": str(owner), **payload},
        request_id=UUID(request_id) if request_id else None,
    )


@dataclass(frozen=True, slots=True)
class Invitation:
    id: UUID
    device_id: UUID
    owner_id: UUID
    permissions: JsonObject
    created_at: datetime
    code_expires_at: datetime
    access_ends_at: datetime | None
    max_uses: int
    requires_confirmation: bool


@dataclass(frozen=True, slots=True)
class SharedGrant:
    id: UUID
    device_id: UUID
    owner_id: UUID
    grantee_id: UUID
    invitation_id: UUID
    permissions: JsonObject
    state: GrantState
    created_at: datetime
    starts_at: datetime | None
    ends_at: datetime | None
    revoked_at: datetime | None
    grace_seconds: int

    def status(self, now: datetime) -> GrantStatus:
        if self.revoked_at is not None:
            grace_ends_at = self.revoked_at + timedelta(seconds=self.grace_seconds)
            return "revoking" if self.starts_at is not None and now < grace_ends_at else "revoked"
        if self.state != "rejected" and self.ends_at is not None and self.ends_at <= now:
            return "expired"
        return self.state


@dataclass(frozen=True, slots=True)
class GrantChanges:
    permissions: JsonObject | None = None
    ends_at: datetime | None = None
    set_end: bool = False
    grace_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class SharedDevice:
    id: UUID
    owner_id: UUID
    name: str
    status: DeviceStatus
    last_seen_at: datetime | None
    permissions: JsonObject
    inventory: JsonObject | None
    inventory_hash: bytes | None
    excluded: tuple[str, ...] | None
    last_inventory_at: datetime | None


class InvitationLimit(RuntimeError):
    """The account used its hourly quota of unsuccessful claims."""


class AmbiguousConfirmation(ValueError):
    """This invitation has more than one outstanding grantee."""


type GuestStage = Literal["started", "finished", "failed", "cancelled"]


def can_run_guest(grant: SharedGrant, now: datetime) -> bool:
    return (
        grant.status(now) == "active"
        and grant.starts_at is not None
        and grant.starts_at <= now
        and grant.permissions.get("exec") is True
        and (
            grant.permissions.get("device.view") is True
            or grant.permissions.get("device.manage") is True
        )
        and grant.owner_id != grant.grantee_id
    )


def guest_event(owner: UUID, grant: SharedGrant, job: UUID, stage: GuestStage) -> EventDraft:
    return share_event(
        owner,
        grant.grantee_id,
        "guest.job",
        {
            "device_id": str(grant.device_id),
            "grant_id": str(grant.id),
            "grantee_id": str(grant.grantee_id),
            "job_id": str(job),
            "stage": stage,
        },
    )


@dataclass(frozen=True, slots=True)
class GuestActivity:
    job_id: UUID
    grantee_id: UUID
    stage: GuestStage
    ts: datetime


class SharingStore(Protocol):
    async def guest_history(self, ctx: TenantContext, device_id: UUID) -> list[GuestActivity]: ...

    async def guest_job(
        self,
        ctx: TenantContext,
        device_id: UUID,
        grant_id: UUID,
        job: UUID,
        stage: GuestStage,
        now: datetime,
    ) -> bool: ...

    async def invite(
        self,
        ctx: TenantContext,
        invitation: Invitation,
        digest: bytes,
        *,
        work: UnitOfWork | None = None,
    ) -> bool: ...

    async def redeem(
        self, ctx: TenantContext, digest: bytes, grant_id: UUID, now: datetime
    ) -> SharedGrant | None: ...

    async def confirm(
        self,
        ctx: TenantContext,
        invitation_id: UUID,
        grantee: UUID | None,
        approve: bool,
        now: datetime,
    ) -> SharedGrant | None: ...

    async def change(
        self, ctx: TenantContext, grant_id: UUID, changes: GrantChanges, now: datetime
    ) -> SharedGrant | None: ...

    async def revoke(
        self, ctx: TenantContext, grant_id: UUID, now: datetime
    ) -> SharedGrant | None: ...

    async def grants(self, ctx: TenantContext, device_id: UUID) -> list[SharedGrant]: ...

    async def grantee_names(self, ctx: TenantContext, device_id: UUID) -> dict[UUID, str]:
        """Usernames of the people the caller shared this device with."""
        ...

    async def shared_devices(
        self,
        ctx: TenantContext,
        now: datetime,
        *,
        device_id: UUID | None = None,
        before: UUID | None = None,
        limit: int = 50,
    ) -> list[SharedDevice]: ...

    async def shared_capabilities(
        self, ctx: TenantContext, device_id: UUID, now: datetime
    ) -> list[CapabilityAd]: ...

    async def edit_shared(
        self,
        ctx: TenantContext,
        device_id: UUID,
        now: datetime,
        *,
        name: str | None,
        labels: tuple[str, ...] | None,
    ) -> bool: ...
