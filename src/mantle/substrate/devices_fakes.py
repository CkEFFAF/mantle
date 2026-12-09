"""In-memory device enrollment with the same single-claim and tenant contracts."""

from collections.abc import AsyncIterator, Callable, Sequence, Set
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .devices_protocol import (
    CapabilityAd,
    Device,
    DeviceIdentity,
    Enrollment,
    EnrollmentCandidate,
    EnrollmentToken,
    device_event,
    make_device,
    require_unique_ads,
    verify_token_draft,
)
from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .protocol import UnitOfWork, require_tenant, validate_scope_limit


@dataclass(slots=True)
class _Token:
    token: EnrollmentToken
    created_at: datetime
    used: bool = False


class InMemoryDeviceRegistry:
    def __init__(self, events: InMemoryEventLog, *, active_users: Set[UUID]) -> None:
        self._events = events
        self._active_users = active_users
        self._tokens: dict[bytes, _Token] = {}
        self._devices: dict[UUID, Device] = {}
        self._ads: dict[UUID, list[CapabilityAd]] = {}

    @asynccontextmanager
    async def _work(
        self, tenant: TenantContext | None, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(tenant, work)
            return
        async with self._events._unit_of_work(tenant) as unit:
            yield unit

    async def create_enrollment(
        self,
        ctx: TenantContext | None,
        token: EnrollmentToken,
        digest: bytes,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        tenant = require_tenant(ctx)
        verify_token_draft(tenant, token, digest, now)
        async with self._work(tenant, work) as unit:
            if digest in self._tokens or any(
                token.id == entry.token.id for entry in self._tokens.values()
            ):
                raise ValueError("An enrollment token with this identifier already exists")
            self._events._append(
                unit, device_event(token.owner_id, "device.enrollment_token.created", token.id)
            )
            self._tokens[digest] = _Token(token, now)

            def undo() -> None:
                del self._tokens[digest]

            unit.undo.append(undo)

    async def enroll(
        self,
        digest: bytes,
        now: datetime,
        build: Callable[[EnrollmentToken], EnrollmentCandidate],
        *,
        work: UnitOfWork | None = None,
    ) -> Enrollment | None:
        async with self._work(None, work) as unit:
            entry = self._tokens.get(digest)
            if (
                entry is None
                or entry.used
                or entry.token.owner_id not in self._active_users
                or not entry.created_at <= now < entry.token.expires_at
            ):
                return None
            candidate = build(entry.token)
            device = make_device(entry.token, candidate, now)
            if device.id in self._devices or any(
                device.cert_serial == row.cert_serial for row in self._devices.values()
            ):
                raise ValueError("A device with this identifier already exists")
            self._events._append(unit, device_event(device.owner_id, "device.enrolled", device.id))
            self._devices[device.id] = deepcopy(device)
            entry.used = True

            def undo() -> None:
                entry.used = False
                del self._devices[device.id]

            unit.undo.append(undo)
            return Enrollment(device, candidate.certificate.pem)

    async def get(self, ctx: TenantContext | None, device_id: UUID) -> Device | None:
        tenant = require_tenant(ctx)
        device = self._devices.get(device_id)
        return deepcopy(device) if device and device.owner_id == tenant.user_id else None

    async def list_devices(
        self, ctx: TenantContext | None, *, limit: int = 50, before: UUID | None = None
    ) -> list[Device]:
        tenant = require_tenant(ctx)
        validate_scope_limit(limit)
        ids = sorted(
            (
                device.id
                for device in self._devices.values()
                if device.owner_id == tenant.user_id and (before is None or device.id < before)
            ),
            reverse=True,
        )
        return [deepcopy(self._devices[device_id]) for device_id in ids[:limit]]

    async def identity(self, device_id: UUID) -> DeviceIdentity | None:
        device = self._devices.get(device_id)
        return device.identity() if device and device.owner_id in self._active_users else None

    async def list_ads(self, ctx: TenantContext | None, device_id: UUID) -> list[CapabilityAd]:
        if await self.get(ctx, device_id) is None:
            return []
        return deepcopy(self._ads.get(device_id, []))

    async def replace_ads(
        self, ctx: TenantContext | None, device_id: UUID, ads: Sequence[CapabilityAd]
    ) -> bool:
        tenant = require_tenant(ctx)
        require_unique_ads(ads)
        device = self._devices.get(device_id)
        if device is None or device.owner_id != tenant.user_id or device.revoked_at is not None:
            return False
        self._ads[device_id] = deepcopy(sorted(ads, key=lambda ad: ad.capability))
        return True
