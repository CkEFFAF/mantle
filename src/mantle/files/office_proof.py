"""Collabora discovery and WOPI RSA proof validation. Never trust an inbound Host header."""

import asyncio
from base64 import b64decode
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx2
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from mantle.core.protocol import Clock

from .office_discovery import InvalidDiscovery, origin, proof_attributes

_TICKS_PER_SECOND = 10_000_000
_UNIX_EPOCH = 62135596800
_REFRESH = timedelta(minutes=5)


class BadProof(Exception):
    """No valid, recent signature from the configured editor."""


def _key(attrs: dict[str, str], prefix: str) -> rsa.RSAPublicKey:
    try:
        modulus = b64decode(attrs[prefix + "modulus"], validate=True)
        exponent = b64decode(attrs[prefix + "exponent"], validate=True)
        if not 256 <= len(modulus) <= 513 or len(exponent) > 4:
            raise InvalidDiscovery
        key = rsa.RSAPublicNumbers(
            int.from_bytes(exponent, "big"), int.from_bytes(modulus, "big")
        ).public_key()
        if not 2048 <= key.key_size <= 4096:
            raise InvalidDiscovery
        return key
    except (KeyError, ValueError):
        raise InvalidDiscovery from None


def _field(value: bytes) -> bytes:
    return len(value).to_bytes(4, "big") + value


def _valid(key: rsa.RSAPublicKey, signature: str, data: bytes) -> bool:
    if not 1 <= len(signature) <= 1024:
        return False
    try:
        key.verify(b64decode(signature, validate=True), data, padding.PKCS1v15(), hashes.SHA256())
    except (ValueError, InvalidSignature):
        return False
    return True


@dataclass(frozen=True, slots=True)
class Discovery:
    data: bytes
    current: rsa.RSAPublicKey
    previous: rsa.RSAPublicKey | None

    @classmethod
    def parse(cls, data: bytes) -> "Discovery":
        attrs = proof_attributes(data)
        return cls(data, _key(attrs, ""), _key(attrs, "old") if attrs.get("oldmodulus") else None)

    def check(
        self, now: datetime, token: str, url: str, timestamp: str, proof: str, old: str
    ) -> None:
        if (
            not timestamp.isascii()
            or not timestamp.isdecimal()
            or len(timestamp) > 19
            or len(url) > 8192
        ):
            raise BadProof
        ticks = int(timestamp)
        if (
            abs((now.timestamp() + _UNIX_EPOCH) * _TICKS_PER_SECOND - ticks)
            > 1200 * _TICKS_PER_SECOND
        ):
            raise BadProof
        message = (
            _field(token.encode()) + _field(url.upper().encode()) + _field(ticks.to_bytes(8, "big"))
        )
        if not (
            _valid(self.current, proof, message)
            or _valid(self.current, old, message)
            or self.previous is not None
            and _valid(self.previous, proof, message)
        ):
            raise BadProof


async def fetch(editor: str) -> Discovery:
    try:
        async with (
            asyncio.timeout(10),
            httpx2.AsyncClient(timeout=8, trust_env=False, follow_redirects=False) as client,
            client.stream(
                "GET",
                origin(editor) + "/hosting/discovery",
                headers={"Accept-Encoding": "identity"},
            ) as response,
        ):
            if response.status_code != 200:
                raise InvalidDiscovery
            buffer = bytearray()
            async for chunk in response.aiter_raw():
                if len(buffer) + len(chunk) > 512 * 1024:
                    raise InvalidDiscovery
                buffer.extend(chunk)
            return Discovery.parse(bytes(buffer))
    except (httpx2.HTTPError, TimeoutError):
        raise InvalidDiscovery from None


class Editor:
    def __init__(self, url: str, public_url: str, clock: Clock) -> None:
        self.url = origin(url)
        self.public = origin(public_url)
        self.clock = clock
        self._lock = asyncio.Lock()
        self._cached: tuple[datetime, Discovery] | None = None

    async def discovery(self) -> Discovery:
        async with self._lock:
            if self._cached and self._cached[0] > self.clock.now():
                return self._cached[1]
            result = await fetch(self.url)
            self._cached = (self.clock.now() + _REFRESH, result)
            return result
