"""Issue single-use enrollment links and certify possession of a device key."""

import re
import secrets
import shlex
from base64 import b64decode, b64encode
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID

from mantle_protocol import VERSION, inventory_digest

from mantle.core.device_pki import (
    CertificateAuthorityUnavailable,
    CertificateError,
    DeviceAuthority,
)
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.devices_protocol import (
    DeviceRegistry,
    EnrollmentCandidate,
    EnrollmentHints,
    EnrollmentToken,
    RelayUnavailable,
)
from mantle.substrate.protocol import UnitOfWork

_TOKEN = re.compile(r"mtl_enroll_[A-Za-z0-9_-]{43}")


@dataclass(frozen=True, slots=True, repr=False)
class EnrollmentLink:
    id: UUID
    token: str
    expires_at: datetime
    commands: dict[str, str]
    link: str


@dataclass(frozen=True, slots=True)
class EnrolledDevice:
    device_id: UUID
    certificate_pem: str
    ca_pem: str
    device_endpoint: str


@dataclass(frozen=True, slots=True, repr=False)
class DeviceEnrollmentRequest:
    token: str
    public_key: str
    csr: str
    inventory: JsonObject
    excluded: tuple[str, ...]
    client_version: str
    protocol_versions: tuple[int, ...]
    name: str | None = None
    via: UUID | None = None


def _rejected() -> MantleError:
    return MantleError(
        ErrorCode.NOT_FOUND,
        "Enrollment token is unavailable",
        status_code=404,
        headers={"Cache-Control": "no-store"},
    )


def _invalid(message: str) -> MantleError:
    return MantleError(
        ErrorCode.VALIDATION_FAILED, message, status_code=422, headers={"Cache-Control": "no-store"}
    )


def _public_key(value: str) -> bytes:
    try:
        decoded = b64decode(value, validate=True)
    except ValueError:
        raise _invalid("An Ed25519 public key encoded in base64 is required") from None
    if len(decoded) != 32 or b64encode(decoded).decode("ascii") != value:
        raise _invalid("An Ed25519 public key encoded in base64 is required")
    return decoded


class EnrollmentService:
    def __init__(
        self,
        store: DeviceRegistry,
        authority: DeviceAuthority,
        clock: Clock,
        ids: IdSource,
        *,
        public_url: str,
        device_endpoint: str,
    ) -> None:
        self._store = store
        self._authority = authority
        self._clock = clock
        self._ids = ids
        self._public_url = public_url
        self._device_endpoint = device_endpoint

    async def issue(
        self,
        tenant: TenantContext,
        hints: EnrollmentHints,
        ttl_minutes: int,
        *,
        work: UnitOfWork | None = None,
    ) -> EnrollmentLink:
        if not 15 <= ttl_minutes <= 1440:
            raise _invalid("Enrollment tokens must be valid for 15 minutes to 24 hours")
        now = self._clock.now()
        token = "mtl_enroll_" + secrets.token_urlsafe(32)
        record = EnrollmentToken(
            self._ids(), tenant.user_id, hints, now + timedelta(minutes=ttl_minutes)
        )
        digest = sha256(token.encode("ascii")).digest()
        try:
            await self._store.create_enrollment(tenant, record, digest, now, work=work)
        except RelayUnavailable:
            raise _rejected() from None
        if hints.relay:
            # A relay token is shown once in the owner's browser only.
            return EnrollmentLink(record.id, token, record.expires_at, {}, "")
        posix = f"mantle device enroll --server {shlex.quote(self._public_url)} --token {token}"
        origin = self._public_url.replace("'", "''")
        windows = f"mantle device enroll --server '{origin}' --token {token}"
        link = f"{self._public_url}/devices/enroll#token={token}"
        return EnrollmentLink(
            record.id,
            token,
            record.expires_at,
            {"linux": posix, "macos": posix, "windows": windows},
            link,
        )

    async def enroll(
        self, request: DeviceEnrollmentRequest, *, work: UnitOfWork | None = None
    ) -> EnrolledDevice:
        if not _TOKEN.fullmatch(request.token):
            raise _rejected()
        if VERSION not in request.protocol_versions:
            raise _invalid("The device must support Mantle protocol version 4")
        public_key = _public_key(request.public_key)
        try:
            inventory_hash = inventory_digest(request.inventory, request.excluded)
        except ValueError:
            raise _invalid("Device inventory is invalid or exceeds the size limit") from None
        digest = sha256(request.token.encode("ascii")).digest()

        def build(token: EnrollmentToken) -> EnrollmentCandidate:
            relay = token.hints.relay
            if (relay.device if relay else None) != request.via:
                raise _rejected()
            try:
                certificate = self._authority.issue(
                    self._ids(), token.owner_id, public_key, request.csr.encode("utf-8")
                )
            except CertificateAuthorityUnavailable:
                raise MantleError(
                    ErrorCode.SERVICE_UNAVAILABLE,
                    "The device certificate authority is unavailable",
                    status_code=503,
                    headers={"Cache-Control": "no-store"},
                ) from None
            except (CertificateError, UnicodeError):
                raise _invalid("Device certificate request could not be verified") from None
            return EnrollmentCandidate(
                certificate,
                request.inventory,
                inventory_hash,
                request.excluded,
                VERSION,
                request.client_version,
                request.name,
            )

        try:
            enrolled = await self._store.enroll(digest, self._clock.now(), build, work=work)
        except RelayUnavailable:
            raise _rejected() from None
        if enrolled is None:
            raise _rejected()
        return EnrolledDevice(
            enrolled.device.id,
            enrolled.certificate_pem.decode("ascii"),
            self._authority.ca_pem.decode("ascii"),
            self._device_endpoint,
        )
