"""Durable request quotas for authentication proofs."""

from datetime import datetime
from hmac import digest
from ipaddress import ip_address, ip_network
from math import ceil

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.secrets import KeyRing
from mantle.substrate.auth_protocol import AuthStore


def client_source(
    client_ip: str | None, *, message: str = "Authentication origin unavailable"
) -> str:
    if client_ip is None:
        raise MantleError(ErrorCode.SERVICE_UNAVAILABLE, message, status_code=503)
    address = ip_address(client_ip)
    return str(ip_network((address, 32 if address.version == 4 else 64), strict=False))


class AttemptLimits:
    def __init__(self, store: AuthStore, keys: KeyRing, *, family: str, message: str) -> None:
        self._store = store
        self._key = keys.active
        self._family = family
        self._message = message

    async def check(
        self, scope: str, subject: bytes, now: datetime, *, minutes: int, limit: int
    ) -> None:
        domain = f"mantle:{self._family}:{scope}:v1\0".encode("ascii")
        lookup = digest(self._key.get_secret_value(), domain + subject, "sha256").hex()
        start = now.replace(minute=now.minute - now.minute % minutes, second=0, microsecond=0)
        if await self._store.hit(f"{self._family}:{scope}:{lookup}", start) > limit:
            delay = max(1, ceil(minutes * 60 - (now - start).total_seconds()))
            raise MantleError(
                ErrorCode.RATE_LIMITED,
                self._message,
                status_code=429,
                headers={"Retry-After": str(delay), "Cache-Control": "no-store"},
            )
