"""Contracts for enrollment and the tenant-scoped device registry."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core import context
from mantle.core.device_pki import CertificateIdentity, CertificateRegistration, IssuedCertificate
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_protocol import Event, EventActor, EventDraft
from .protocol import Owner, UnitOfWork

type DeviceStatus = Literal["offline", "online"]
type CapabilityHealth = Literal["ok", "degraded", "unavailable"]
type LinkAction = Literal["attach", "touch", "detach"]


class RelayUnavailable(Exception):
    """No unbound SSH link on the enrolled jump device for this tenant."""


@dataclass(frozen=True, slots=True)
class EnrollmentRelay:
    device: UUID
    link: UUID


@dataclass(frozen=True, slots=True)
class EnrollmentHints:
    name: str | None = None
    labels: tuple[str, ...] = ()
    projects: tuple[UUID, ...] = ()
    relay: EnrollmentRelay | None = None


@dataclass(frozen=True, slots=True)
class EnrollmentToken:
    id: UUID
    owner_id: UUID
    hints: EnrollmentHints
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class EnrollmentCandidate:
    certificate: IssuedCertificate
    inventory: JsonObject
    inventory_hash: bytes
    excluded: tuple[str, ...]
    protocol_version: int
    client_version: str
    name: str | None = None


@dataclass(frozen=True, slots=True)
class DeviceIdentity:
    registration: CertificateRegistration
    expires_at: datetime
    pending: "DeviceIdentity | None" = None


@dataclass(frozen=True, slots=True)
class DeviceLink:
    device_id: UUID
    connection_id: UUID
    serial: str
    job_features: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Device:
    id: UUID
    owner_id: UUID
    name: str
    labels: tuple[str, ...]
    projects: tuple[UUID, ...]
    inventory: JsonObject
    inventory_hash: bytes
    excluded: tuple[str, ...]
    public_key: bytes
    cert_serial: str
    cert_expires_at: datetime
    enrolled_at: datetime
    last_inventory_at: datetime
    protocol_version: int
    client_version: str
    status: DeviceStatus = "offline"
    last_seen_at: datetime | None = None
    revoked_at: datetime | None = None

    def identity(self) -> DeviceIdentity:
        return DeviceIdentity(
            CertificateRegistration(
                self.id, self.owner_id, self.public_key, self.cert_serial, self.revoked_at
            ),
            self.cert_expires_at,
        )


@dataclass(frozen=True, slots=True)
class Enrollment:
    device: Device
    certificate_pem: bytes


@dataclass(frozen=True, slots=True)
class CapabilityAd:
    capability: str
    version: int
    attributes: JsonObject
    policy: JsonObject
    health: CapabilityHealth
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class InventoryUpdate:
    data: JsonObject
    digest: bytes
    excluded: tuple[str, ...]
    ads: tuple[CapabilityAd, ...]


def require_unique_ads(ads: Sequence[CapabilityAd]) -> None:
    if len({ad.capability for ad in ads}) != len(ads):
        raise ValueError("A device can advertise each capability only once")


def verify_token_draft(
    tenant: TenantContext, token: EnrollmentToken, digest: bytes, now: datetime
) -> None:
    if token.owner_id != tenant.user_id:
        raise ValueError("The enrollment token must belong to the current account")
    if len(digest) != 32 or not now < token.expires_at <= now + timedelta(days=1):
        raise ValueError("Invalid enrollment token hash or expiry")


def make_device(token: EnrollmentToken, candidate: EnrollmentCandidate, now: datetime) -> Device:
    identity = candidate.certificate.identity
    if identity.owner_id != token.owner_id or now >= identity.expires_at:
        raise ValueError("Certificate does not match the enrollment claim")
    return Device(
        id=identity.device_id,
        owner_id=token.owner_id,
        name=candidate.name or token.hints.name or "Mantle device",
        labels=token.hints.labels,
        projects=token.hints.projects,
        inventory=candidate.inventory,
        inventory_hash=candidate.inventory_hash,
        excluded=candidate.excluded,
        public_key=identity.public_key,
        cert_serial=identity.serial,
        cert_expires_at=identity.expires_at,
        enrolled_at=now,
        last_inventory_at=now,
        protocol_version=candidate.protocol_version,
        client_version=candidate.client_version,
    )


def device_event(
    owner_id: UUID,
    kind: Literal[
        "device.enrollment_token.created",
        "device.enrolled",
        "device.revoked",
        "device.online",
        "device.offline",
        "device.inventory_changed",
        "device.updated",
    ],
    identifier: UUID,
) -> EventDraft:
    request_id = context.request_id.get()
    if kind in ("device.enrolled", "device.online", "device.inventory_changed"):
        actor = EventActor("device", identifier, "device")
    elif kind == "device.offline":
        actor = EventActor("system", None, "internal")
    else:
        actor = EventActor("user", owner_id, "session")
    field = "token_id" if kind == "device.enrollment_token.created" else "device_id"
    return EventDraft(
        owner=Owner.user(owner_id),
        actor=actor,
        type=kind,
        payload={"user_id": str(owner_id), field: str(identifier)},
        request_id=UUID(request_id) if request_id else None,
    )


class DeviceRegistry(Protocol):
    async def create_enrollment(
        self,
        ctx: TenantContext | None,
        token: EnrollmentToken,
        digest: bytes,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> None: ...

    async def enroll(
        self,
        digest: bytes,
        now: datetime,
        build: Callable[[EnrollmentToken], EnrollmentCandidate],
        *,
        work: UnitOfWork | None = None,
    ) -> Enrollment | None: ...

    async def get(self, ctx: TenantContext | None, device_id: UUID) -> Device | None: ...

    async def list_devices(
        self, ctx: TenantContext | None, *, limit: int = 50, before: UUID | None = None
    ) -> list[Device]: ...

    async def identity(self, device_id: UUID) -> DeviceIdentity | None: ...

    async def revoke(
        self,
        ctx: TenantContext | None,
        device_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> bool: ...

    async def list_ads(
        self, ctx: TenantContext | None, device_id: UUID, *, work: UnitOfWork | None = None
    ) -> list[CapabilityAd]: ...

    async def update_device(
        self,
        ctx: TenantContext | None,
        device_id: UUID,
        *,
        name: str | None,
        labels: tuple[str, ...] | None,
    ) -> Device | None: ...

    async def list_device_events(
        self,
        ctx: TenantContext | None,
        device_id: UUID,
        *,
        after: int | None = None,
        limit: int = 50,
    ) -> list[Event]: ...

    async def replace_ads(
        self, ctx: TenantContext | None, device_id: UUID, ads: Sequence[CapabilityAd]
    ) -> bool: ...


class DeviceLinkStore(Protocol):
    async def identity(self, device_id: UUID) -> DeviceIdentity | None: ...

    async def change_link(self, link: DeviceLink, action: LinkAction, now: datetime) -> bool: ...

    async def current_link(self, link: DeviceLink) -> bool: ...

    async def stage_certificate(
        self, link: DeviceLink, certificate: CertificateIdentity, now: datetime
    ) -> bool: ...

    async def update_inventory(
        self, link: DeviceLink, now: datetime, prepare: Callable[[Device], InventoryUpdate]
    ) -> bool: ...
