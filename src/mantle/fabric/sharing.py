"""Create and redeem grants for a device owner and a single guest account."""

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal
from uuid import UUID

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.devices_protocol import DeviceRegistry
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.shares_protocol import Invitation, InvitationLimit, SharedGrant, SharingStore

type Preset = Literal["view", "use", "full"]
_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
_CODE = re.compile(r"[A-Z2-7]{10}")
_CAPABILITY = re.compile(r"capability\.use:[a-z][a-z0-9_.-]{0,99}")
_GENERAL = frozenset({"device.view", "files.read", "files.write", "exec", "relay", "device.manage"})


def invalid_share(message: str) -> MantleError:
    return MantleError(ErrorCode.VALIDATION_FAILED, message, status_code=422)


def unavailable_share() -> MantleError:
    return MantleError(
        ErrorCode.NOT_FOUND, "Device invitation or grant is unavailable", status_code=404
    )


def _folder(raw: str) -> bool:
    if not 1 <= len(raw) <= 1024 or "\x00" in raw:
        return False
    path = (
        PureWindowsPath(raw) if "\\" in raw or re.match(r"^[A-Za-z]:", raw) else PurePosixPath(raw)
    )
    return path.is_absolute() and ".." not in path.parts


def permissions(custom: JsonObject) -> JsonObject:
    if not 1 <= len(custom) <= 64:
        raise invalid_share("Provide between 1 and 64 device permissions")
    result: JsonObject = {}
    for key, value in custom.items():
        if key not in _GENERAL and _CAPABILITY.fullmatch(key) is None:
            raise invalid_share("Device permission is unavailable")
        if value is True:
            result[key] = True
        elif value is False:
            continue
        elif (
            key in {"files.read", "files.write"}
            and isinstance(value, list)
            and 1 <= len(value) <= 32
            and all(isinstance(path, str) and _folder(path) for path in value)
        ):
            result[key] = value
        else:
            raise invalid_share("Device permission value is invalid")
    if not result:
        raise invalid_share("At least one device permission must be enabled")
    return result


@dataclass(frozen=True, slots=True)
class InvitationDraft:
    permissions: JsonObject | Preset
    access_ends_at: datetime | None
    ttl_hours: int
    max_uses: int
    requires_confirmation: bool


@dataclass(frozen=True, slots=True, repr=False)
class IssuedInvitation:
    id: UUID
    code: str
    link: str
    expires_at: datetime


class DeviceSharing:
    def __init__(
        self,
        store: SharingStore,
        devices: DeviceRegistry,
        clock: Clock,
        ids: IdSource,
        public_url: str | None,
    ) -> None:
        self._store = store
        self._devices = devices
        self._clock = clock
        self._ids = ids
        self._public_url = public_url

    async def invite(
        self,
        ctx: TenantContext,
        device_id: UUID,
        draft: InvitationDraft,
        *,
        work: UnitOfWork | None = None,
    ) -> IssuedInvitation:
        if self._public_url is None:
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE,
                "The public device sharing URL is unavailable",
                status_code=503,
            )
        now = self._clock.now()
        if draft.access_ends_at is not None and draft.access_ends_at <= now:
            raise invalid_share("Device access must end in the future")
        if not 1 <= draft.ttl_hours <= 168 or not 1 <= draft.max_uses <= 32:
            raise invalid_share("Invitation lifetime or maximum redemptions is out of range")
        if isinstance(draft.permissions, dict):
            allowed = permissions(draft.permissions)
        else:
            allowed = {"device.view": True}
            if draft.permissions != "view":
                ads = await self._devices.list_ads(ctx, device_id, work=work)
                allowed.update({f"capability.use:{ad.capability}": True for ad in ads})
            if draft.permissions == "full":
                allowed.update(
                    {"files.read": True, "files.write": True, "exec": True, "relay": True}
                )
        expires = now + timedelta(hours=draft.ttl_hours)
        record = Invitation(
            self._ids(),
            device_id,
            ctx.user_id,
            allowed,
            now,
            expires,
            draft.access_ends_at,
            draft.max_uses,
            draft.requires_confirmation,
        )
        code = "".join(secrets.choice(_ALPHABET) for _ in range(10))
        if not await self._store.invite(ctx, record, sha256(code.encode()).digest(), work=work):
            raise unavailable_share()
        return IssuedInvitation(
            record.id, code, f"{self._public_url}/devices/share#code={code}", expires
        )

    async def redeem(self, ctx: TenantContext, code: str) -> SharedGrant:
        now = self._clock.now()
        normalized = code.strip().upper()
        digest = sha256(normalized.encode("ascii")).digest() if _CODE.fullmatch(normalized) else b""
        try:
            grant = await self._store.redeem(ctx, digest, self._ids(), now)
        except InvitationLimit:
            delay = 3600 - int(now.timestamp()) % 3600
            raise MantleError(
                ErrorCode.RATE_LIMITED,
                "Too many unsuccessful device invitations",
                status_code=429,
                headers={"Retry-After": str(delay)},
            ) from None
        if grant is None:
            raise unavailable_share()
        return grant
