"""Authenticated, session-bound capabilities for WOPI callbacks."""

import base64
import hmac
from dataclasses import dataclass
from datetime import timedelta
from struct import Struct
from uuid import UUID

from pydantic import SecretStr

from mantle.core.protocol import Clock
from mantle.core.secrets import KeyRing

_CLAIMS = Struct("!16s16s16s16sQQB")
_DOMAIN = b"mantle.wopi.access.v1\0"
_TTL = timedelta(minutes=30)


@dataclass(frozen=True, slots=True)
class Access:
    user: UUID
    file: UUID
    session: UUID
    launch: UUID
    write: bool


@dataclass(frozen=True, slots=True)
class Launch:
    access_token: SecretStr
    access_token_ttl: int


class InvalidAccess(Exception):
    """Never include the inbound capability or its decoded fields in errors."""


def _encode(message: bytes) -> str:
    return base64.urlsafe_b64encode(message).rstrip(b"=").decode("ascii")


def issue(keys: KeyRing, clock: Clock, access: Access) -> Launch:
    now = clock.now()
    expiry = int((now + _TTL).timestamp())
    claims = _CLAIMS.pack(
        access.user.bytes,
        access.file.bytes,
        access.session.bytes,
        access.launch.bytes,
        int(now.timestamp()),
        expiry,
        int(access.write),
    )
    signed = keys.active_id.encode("ascii") + claims
    tag = hmac.digest(keys.active.get_secret_value(), _DOMAIN + signed, "sha256")
    return Launch(SecretStr(_encode(signed + tag)), expiry * 1000)


def verify(keys: KeyRing, clock: Clock, raw: str, file: UUID, *, write: bool) -> Access:
    # Verification authenticates claims only. The gateway must still check
    # session validity, owner, live target, mode and lock in the current store.
    if not 1 <= len(raw) <= 192 or not raw.isascii():
        raise InvalidAccess
    try:
        data = base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True)
        key = keys.keys_by_id().get(data[:8].decode("ascii"))
    except ValueError:
        raise InvalidAccess from None
    if len(data) != 8 + _CLAIMS.size + 32 or not key or not hmac.compare_digest(raw, _encode(data)):
        raise InvalidAccess
    if not hmac.compare_digest(
        data[-32:], hmac.digest(key.get_secret_value(), _DOMAIN + data[:-32], "sha256")
    ):
        raise InvalidAccess
    user, target, session, launch, start, end, mode = _CLAIMS.unpack(data[8:-32])
    if (
        target != file.bytes
        or mode not in (0, 1)
        or (write and not mode)
        or not start <= clock.now().timestamp() < end
        or end - start != _TTL.total_seconds()
    ):
        raise InvalidAccess
    return Access(UUID(bytes=user), file, UUID(bytes=session), UUID(bytes=launch), bool(mode))
