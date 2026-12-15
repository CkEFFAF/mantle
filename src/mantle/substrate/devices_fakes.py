"""In-memory device enrollment with the same single-claim and tenant contracts."""

import hmac
from collections.abc import AsyncIterator, Callable, Sequence, Set
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from mantle.core.device_pki import RENEWAL_WINDOW, CertificateIdentity, CertificateRegistration
from mantle.core.tenancy import TenantContext

from .devices_protocol import (
    CapabilityAd,
    Device,
    DeviceIdentity,
    DeviceLink,
    Enrollment,
    EnrollmentCandidate,
    EnrollmentRelay,
    EnrollmentToken,
    InventoryUpdate,
    LinkAction,
    RelayUnavailable,
    device_event,
    make_device,
    require_unique_ads,
    verify_token_draft,
)
from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .events_protocol import Event, validate_page
from .paths_fakes import InMemoryPathStore
from .paths_protocol import PathLink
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
        self._links: dict[UUID, UUID] = {}
        self._pending: dict[UUID, CertificateIdentity] = {}
        self.paths = InMemoryPathStore(lambda ctx, device: self._owns_relay(ctx.user_id, device))

    def _owns_relay(self, owner: UUID, device: UUID) -> bool:
        row = self._devices.get(device)
        return bool(row and row.owner_id == owner and not row.revoked_at)

    def _reserve_relay(self, owner: UUID, relay: EnrollmentRelay) -> PathLink:
        edge = self.paths._rows.get((owner, relay.link))
        if (
            not edge
            or edge.from_device != relay.device
            or edge.to_device is not None
            or edge.kind != "ssh"
            or not self._owns_relay(owner, relay.device)
        ):
            raise RelayUnavailable
        return edge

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
            if token.hints.relay:
                self._reserve_relay(token.owner_id, token.hints.relay)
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
            relay = entry.token.hints.relay
            edge = self._reserve_relay(device.owner_id, relay) if relay else None
            self._events._append(unit, device_event(device.owner_id, "device.enrolled", device.id))
            if edge:
                self.paths._rows[device.owner_id, edge.id] = replace(
                    edge, to_device=device.id, status="pending"
                )
            self._devices[device.id] = deepcopy(device)
            entry.used = True

            def undo() -> None:
                if edge:
                    self.paths._rows[device.owner_id, edge.id] = edge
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
        if device is None or device.owner_id not in self._active_users:
            return None
        result = device.identity()
        pending = self._pending.get(device_id)
        if pending is None:
            return result
        return replace(
            result,
            pending=DeviceIdentity(
                CertificateRegistration(
                    device_id, device.owner_id, pending.public_key, pending.serial, None
                ),
                pending.expires_at,
            ),
        )

    async def change_link(self, link: DeviceLink, action: LinkAction, now: datetime) -> bool:
        async with self._work(None, None) as unit:
            device = self._devices.get(link.device_id)
            pending = self._pending.get(link.device_id)
            activate = action == "attach" and pending is not None and pending.serial == link.serial
            if (
                device is None
                or (device.cert_serial != link.serial and not activate)
                or (action != "attach" and self._links.get(link.device_id) != link.connection_id)
            ):
                return False
            expiry = (
                pending.expires_at if activate and pending is not None else device.cert_expires_at
            )
            if action != "detach" and (
                device.revoked_at is not None
                or expiry <= now
                or device.owner_id not in self._active_users
            ):
                return False
            if action == "detach":
                self._events._append(
                    unit, device_event(device.owner_id, "device.offline", device.id)
                )
                del self._links[link.device_id]
                self._devices[device.id] = replace(device, status="offline")
                return True
            if device.status == "offline":
                self._events._append(
                    unit, device_event(device.owner_id, "device.online", device.id)
                )
            self._links[link.device_id] = link.connection_id
            if activate and pending is not None:
                device = replace(
                    device,
                    public_key=pending.public_key,
                    cert_serial=pending.serial,
                    cert_expires_at=pending.expires_at,
                )
                del self._pending[link.device_id]
            self._devices[device.id] = replace(device, status="online", last_seen_at=now)
            return True

    async def current_link(self, link: DeviceLink) -> bool:
        return self._links.get(link.device_id) == link.connection_id

    async def stage_certificate(
        self, link: DeviceLink, certificate: CertificateIdentity, now: datetime
    ) -> bool:
        device = self._devices.get(link.device_id)
        if (
            device is None
            or certificate.device_id != device.id
            or device.cert_serial != link.serial
            or not await self.current_link(link)
            or device.revoked_at is not None
            or device.owner_id not in self._active_users
            or not device.cert_expires_at - RENEWAL_WINDOW <= now < device.cert_expires_at
            or certificate.expires_at <= device.cert_expires_at
        ):
            return False
        if certificate.serial == device.cert_serial:
            return False
        self._pending[device.id] = certificate
        return True

    async def update_inventory(
        self, link: DeviceLink, now: datetime, prepare: Callable[[Device], InventoryUpdate]
    ) -> bool:
        async with self._work(None, None) as unit:
            device = self._devices.get(link.device_id)
            if (
                device is None
                or not await self.current_link(link)
                or device.cert_serial != link.serial
                or device.revoked_at is not None
                or device.cert_expires_at <= now
                or device.owner_id not in self._active_users
            ):
                return False
            snapshot = prepare(deepcopy(device))
            changed = not hmac.compare_digest(device.inventory_hash, snapshot.digest)
            if changed:
                self._events._append(
                    unit, device_event(device.owner_id, "device.inventory_changed", device.id)
                )
            if changed or not self._ads.get(device.id):
                require_unique_ads(snapshot.ads)
                self._ads[device.id] = deepcopy(
                    sorted(snapshot.ads, key=lambda item: item.capability)
                )
            self._devices[device.id] = replace(
                device,
                inventory=deepcopy(snapshot.data),
                inventory_hash=snapshot.digest,
                excluded=snapshot.excluded,
                last_inventory_at=now,
                last_seen_at=now,
            )
            return True

    async def update_device(
        self,
        ctx: TenantContext | None,
        device_id: UUID,
        *,
        name: str | None,
        labels: tuple[str, ...] | None,
    ) -> Device | None:
        tenant = require_tenant(ctx)
        async with self._work(tenant, None) as unit:
            device = self._devices.get(device_id)
            if device is None or device.owner_id != tenant.user_id:
                return None
            updated = replace(
                device,
                name=device.name if name is None else name,
                labels=device.labels if labels is None else labels,
            )
            self._events._append(unit, device_event(tenant.user_id, "device.updated", device_id))
            self._devices[device_id] = updated
            return deepcopy(updated)

    async def list_device_events(
        self,
        ctx: TenantContext | None,
        device_id: UUID,
        *,
        after: int | None = None,
        limit: int = 50,
    ) -> list[Event]:
        tenant = require_tenant(ctx)
        validate_page(after, limit)
        return [
            event
            for event in self._events._events
            if event.owner.kind == "user"
            and event.owner.id == tenant.user_id
            and event.type.startswith("device.")
            and event.payload.get("device_id") == str(device_id)
            and (after is None or event.id > after)
        ][:limit]

    async def revoke(
        self,
        ctx: TenantContext | None,
        device_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        tenant = require_tenant(ctx)
        async with self._work(tenant, work) as unit:
            device = self._devices.get(device_id)
            if device is None or device.owner_id != tenant.user_id or device.revoked_at is not None:
                return False
            if device.status == "online":
                self._events._append(
                    unit, device_event(tenant.user_id, "device.offline", device_id)
                )
            self._events._append(unit, device_event(tenant.user_id, "device.revoked", device_id))
            old_link = self._links.pop(device_id, None)
            pending = self._pending.pop(device_id, None)
            self._devices[device_id] = replace(device, revoked_at=now, status="offline")

            def undo() -> None:
                if old_link is not None:
                    self._links[device_id] = old_link
                if pending is not None:
                    self._pending[device_id] = pending
                self._devices[device_id] = device

            unit.undo.append(undo)
            return True

    async def list_ads(
        self, ctx: TenantContext | None, device_id: UUID, *, work: UnitOfWork | None = None
    ) -> list[CapabilityAd]:
        if work is not None:
            self._events._check_unit(require_tenant(ctx), work)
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
