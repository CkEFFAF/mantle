"""In-memory invitation claims and grant projections for contract tests."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .devices_fakes import InMemoryDeviceRegistry
from .devices_protocol import CapabilityAd
from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .protocol import UnitOfWork, validate_scope_limit
from .shares_protocol import (
    AmbiguousConfirmation,
    GrantChanges,
    GuestActivity,
    GuestStage,
    Invitation,
    InvitationLimit,
    SharedDevice,
    SharedGrant,
    can_run_guest,
    guest_event,
    share_event,
)


class InMemorySharingStore:
    def __init__(self, devices: InMemoryDeviceRegistry, events: InMemoryEventLog) -> None:
        self._devices = devices
        self._events = events
        self._invites: dict[bytes, Invitation] = {}
        self._uses: dict[UUID, int] = {}
        self._grants: dict[UUID, SharedGrant] = {}
        self._failures: dict[tuple[UUID, datetime], int] = {}
        self.usernames: dict[UUID, str] = {}

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    def _audit(
        self,
        unit: _MemoryUnitOfWork,
        grant: SharedGrant,
        actor: UUID,
        *,
        invitation: str | None = None,
        event: str | None = None,
    ) -> None:
        for owner in (grant.owner_id, grant.grantee_id):
            if invitation is not None:
                self._events._append(
                    unit,
                    share_event(
                        owner,
                        actor,
                        invitation,
                        {
                            "device_id": str(grant.device_id),
                            "invitation_id": str(grant.invitation_id),
                        },
                    ),
                )
            if event is not None:
                self._events._append(
                    unit,
                    share_event(
                        owner,
                        actor,
                        event,
                        {
                            "device_id": str(grant.device_id),
                            "grant_id": str(grant.id),
                            "grantee_id": str(grant.grantee_id),
                        },
                    ),
                )

    async def invite(
        self,
        ctx: TenantContext,
        invitation: Invitation,
        digest: bytes,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        async with self._work(ctx, work) as unit:
            device = await self._devices.get(ctx, invitation.device_id)
            if (
                device is None
                or device.revoked_at is not None
                or ctx.user_id != invitation.owner_id
            ):
                return False
            self._events._append(
                unit,
                share_event(
                    ctx.user_id,
                    ctx.user_id,
                    "invitation.created",
                    {"device_id": str(device.id), "invitation_id": str(invitation.id)},
                ),
            )
            self._invites[digest] = deepcopy(invitation)
            self._uses[invitation.id] = 0

            def undo() -> None:
                del self._invites[digest]
                del self._uses[invitation.id]

            unit.undo.append(undo)
            return True

    def _claimable(self, draft: Invitation, grantee: UUID, now: datetime) -> bool:
        device = self._devices._devices.get(draft.device_id)
        return (
            device is not None
            and device.revoked_at is None
            and draft.owner_id in self._devices._active_users
            and draft.owner_id != grantee
            and draft.created_at <= now < draft.code_expires_at
            and self._uses[draft.id] < draft.max_uses
            and (draft.access_ends_at is None or draft.access_ends_at > now)
            and not any(
                grant.grantee_id == grantee
                and (
                    grant.invitation_id == draft.id
                    or (
                        grant.device_id == device.id
                        and grant.status(now) in ("active", "pending_confirmation")
                    )
                )
                for grant in self._grants.values()
            )
        )

    async def redeem(
        self, ctx: TenantContext, digest: bytes, grant_id: UUID, now: datetime
    ) -> SharedGrant | None:
        async with self._events._unit_of_work(None) as unit:
            if ctx.user_id not in self._devices._active_users:
                return None
            hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
            bucket = (ctx.user_id, hour)
            failures = self._failures.get(bucket, 0)
            if failures >= 10:
                raise InvitationLimit
            draft = self._invites.get(digest)
            if draft is None or not self._claimable(draft, ctx.user_id, now):
                self._failures[bucket] = failures + 1
                return None
            active = not draft.requires_confirmation
            grant = SharedGrant(
                grant_id,
                draft.device_id,
                draft.owner_id,
                ctx.user_id,
                draft.id,
                draft.permissions,
                "active" if active else "pending_confirmation",
                now,
                now if active else None,
                draft.access_ends_at,
                None,
                600,
            )
            self._audit(
                unit,
                grant,
                ctx.user_id,
                invitation="invitation.redeemed",
                event="grant.created" if active else None,
            )
            self._uses[draft.id] += 1
            self._grants[grant.id] = grant
            return deepcopy(grant)

    async def confirm(
        self,
        ctx: TenantContext,
        invitation_id: UUID,
        grantee: UUID | None,
        approve: bool,
        now: datetime,
    ) -> SharedGrant | None:
        async with self._events._unit_of_work(None) as unit:
            matches = [
                grant
                for grant in self._grants.values()
                if grant.owner_id == ctx.user_id
                and grant.invitation_id == invitation_id
                and (grantee is None or grant.grantee_id == grantee)
                and grant.status(now) == "pending_confirmation"
                and (device := self._devices._devices.get(grant.device_id)) is not None
                and device.revoked_at is None
            ]
            if not matches:
                return None
            if len(matches) > 1:
                raise AmbiguousConfirmation
            grant = replace(
                matches[0],
                state="active" if approve else "rejected",
                starts_at=now if approve else None,
            )
            self._audit(
                unit,
                grant,
                ctx.user_id,
                invitation="invitation.confirmed",
                event="grant.created" if approve else None,
            )
            self._grants[grant.id] = grant
            return deepcopy(grant)

    async def change(
        self, ctx: TenantContext, grant_id: UUID, changes: GrantChanges, now: datetime
    ) -> SharedGrant | None:
        async with self._events._unit_of_work(None) as unit:
            current = self._grants.get(grant_id)
            if (
                current is None
                or current.owner_id != ctx.user_id
                or current.status(now) not in ("active", "pending_confirmation")
            ):
                return None
            grant = replace(
                current,
                permissions=deepcopy(changes.permissions)
                if changes.permissions is not None
                else current.permissions,
                ends_at=changes.ends_at if changes.set_end else current.ends_at,
                grace_seconds=changes.grace_seconds
                if changes.grace_seconds is not None
                else current.grace_seconds,
            )
            self._audit(unit, grant, ctx.user_id, event="grant.changed")
            self._grants[grant.id] = grant
            return deepcopy(grant)

    async def revoke(self, ctx: TenantContext, grant_id: UUID, now: datetime) -> SharedGrant | None:
        async with self._events._unit_of_work(None) as unit:
            current = self._grants.get(grant_id)
            if (
                current is None
                or current.owner_id != ctx.user_id
                or current.revoked_at is not None
                or current.state == "rejected"
            ):
                return None
            grant = replace(current, revoked_at=now)
            self._audit(unit, grant, ctx.user_id, event="grant.revoked")
            self._grants[grant.id] = grant
            return deepcopy(grant)

    async def guest_history(self, ctx: TenantContext, device_id: UUID) -> list[GuestActivity]:
        from typing import cast

        from .protocol import Owner

        return [
            GuestActivity(
                UUID(str(row.payload["job_id"])),
                UUID(str(row.payload["grantee_id"])),
                cast("GuestStage", row.payload["stage"]),
                row.ts,
            )
            for row in reversed(self._events._events)
            if row.type == "guest.job"
            and row.owner == Owner.user(ctx.user_id)
            and row.payload.get("device_id") == str(device_id)
        ][:20]

    async def guest_job(
        self,
        ctx: TenantContext,
        device_id: UUID,
        grant_id: UUID,
        job: UUID,
        stage: GuestStage,
        now: datetime,
    ) -> bool:
        async with self._events._unit_of_work(None) as unit:
            grant = self._grants.get(grant_id)
            if (
                not grant
                or grant.grantee_id != ctx.user_id
                or grant.device_id != device_id
                or (
                    stage != "cancelled"
                    and (
                        not can_run_guest(grant, now)
                        or not await self.shared_devices(ctx, now, device_id=device_id, limit=1)
                    )
                )
            ):
                return False
            for owner in (grant.owner_id, grant.grantee_id):
                self._events._append(unit, guest_event(owner, grant, job, stage))
            return True

    async def grants(self, ctx: TenantContext, device_id: UUID) -> list[SharedGrant]:
        visible = [
            grant
            for grant in self._grants.values()
            if grant.device_id == device_id and ctx.user_id in (grant.owner_id, grant.grantee_id)
        ]
        return deepcopy(sorted(visible, key=lambda grant: (grant.created_at, grant.id)))

    async def grantee_names(self, ctx: TenantContext, device_id: UUID) -> dict[UUID, str]:
        return {
            grant.grantee_id: self.usernames[grant.grantee_id]
            for grant in self._grants.values()
            if grant.device_id == device_id
            and grant.owner_id == ctx.user_id
            and grant.grantee_id in self.usernames
        }

    async def shared_devices(
        self,
        ctx: TenantContext,
        now: datetime,
        *,
        device_id: UUID | None = None,
        before: UUID | None = None,
        limit: int = 50,
    ) -> list[SharedDevice]:
        validate_scope_limit(limit)
        result = []
        for grant in sorted(self._grants.values(), key=lambda row: row.device_id, reverse=True):
            if (
                grant.grantee_id != ctx.user_id
                or grant.starts_at is None
                or grant.starts_at > now
                or grant.status(now) != "active"
                or grant.owner_id not in self._devices._active_users
                or (device_id is not None and grant.device_id != device_id)
                or (before is not None and grant.device_id >= before)
            ):
                continue
            device = self._devices._devices.get(grant.device_id)
            manage = grant.permissions.get("device.manage") is True
            if (
                device is None
                or device.revoked_at is not None
                or (not manage and grant.permissions.get("device.view") is not True)
            ):
                continue
            result.append(
                SharedDevice(
                    device.id,
                    grant.owner_id,
                    device.name,
                    device.status,
                    device.last_seen_at,
                    grant.permissions,
                    device.inventory if manage else None,
                    device.inventory_hash if manage else None,
                    device.excluded if manage else None,
                    device.last_inventory_at if manage else None,
                )
            )
            if len(result) >= limit:
                break
        return deepcopy(result)

    async def shared_capabilities(
        self, ctx: TenantContext, device_id: UUID, now: datetime
    ) -> list[CapabilityAd]:
        if await self.shared_devices(ctx, now, device_id=device_id, limit=1):
            return deepcopy(self._devices._ads.get(device_id, []))
        return []

    async def edit_shared(
        self,
        ctx: TenantContext,
        device_id: UUID,
        now: datetime,
        *,
        name: str | None,
        labels: tuple[str, ...] | None,
    ) -> bool:
        async with self._events._unit_of_work(None) as unit:
            shared = await self.shared_devices(ctx, now, device_id=device_id, limit=1)
            if not shared or shared[0].permissions.get("device.manage") is not True:
                return False
            device = self._devices._devices[device_id]
            for owner in (device.owner_id, ctx.user_id):
                self._events._append(
                    unit,
                    share_event(
                        owner, ctx.user_id, "device.updated", {"device_id": str(device.id)}
                    ),
                )
            self._devices._devices[device.id] = replace(
                device,
                name=device.name if name is None else name,
                labels=device.labels if labels is None else labels,
            )
            return True
