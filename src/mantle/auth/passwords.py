"""Password policy, bounded Argon2id execution, and pepper rotation."""

import asyncio
import hashlib
import hmac
import re
from base64 import b64decode, b64encode
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.resources import files
from typing import TypeVar
from unicodedata import normalize

from argon2 import PasswordHasher as Argon2Hasher
from argon2 import Type, extract_parameters
from argon2.exceptions import HashingError, InvalidHashError, VerificationError, VerifyMismatchError
from pydantic import SecretBytes

from mantle.core.secrets import KeyRing
from mantle.core.settings import PasswordKdfSettings

_MIN_LENGTH = 10
_MAX_LENGTH = 1024
_PEPPER_PREFIX = "$mantle$v2$"
_PEPPER_DOMAIN = b"Mantle password pepper v2\x00"
_DENYLIST_DOMAIN = b"Mantle password denylist v1"
_DENYLIST_PREFIX = re.compile(r"[0-9a-f]{16}")
_PHC = re.compile(
    r"\$argon2id\$v=19\$m=[1-9][0-9]{0,5},t=[1-9][0-9]?,p=[1-9]"
    r"\$[A-Za-z0-9+/]{22}\$[A-Za-z0-9+/]{43}"
)
_Result = TypeVar("_Result")


class InvalidPassword(ValueError):
    """A fixed explanation of why a new password does not satisfy policy."""


class PasswordHashError(RuntimeError):
    """A password hash could not be produced."""


@dataclass(frozen=True, slots=True)
class PasswordVerification:
    verified: bool
    replacement_hash: str | None = field(default=None, repr=False)


def _normalize_password(password: str) -> str:
    normalized = normalize("NFKC", password)
    if not _MIN_LENGTH <= len(normalized) <= _MAX_LENGTH:
        raise InvalidPassword("Password must contain 10–1024 Unicode characters")
    try:
        normalized.encode("utf-8")
    except UnicodeEncodeError:
        raise InvalidPassword("Password must contain valid Unicode characters") from None
    return normalized


@lru_cache(maxsize=1)
def _bundled_denylist() -> frozenset[str]:
    path = files("mantle.auth").joinpath("data", "common-passwords.txt")
    prefixes = frozenset(path.read_text(encoding="ascii").splitlines())
    if len(prefixes) < 10_000 or any(not _DENYLIST_PREFIX.fullmatch(value) for value in prefixes):
        raise RuntimeError("The bundled password denylist is invalid")
    return prefixes


def _denylist_prefix(password: bytes) -> str:
    return hashlib.scrypt(password, salt=_DENYLIST_DOMAIN, n=4096, r=8, p=1, dklen=8).hex()


def _peppered(pepper: SecretBytes, password: bytes) -> bytes:
    # Keep the pepper as the PRF key. The normalized candidate is part of the context.
    return hashlib.pbkdf2_hmac(
        "sha256", pepper.get_secret_value(), _PEPPER_DOMAIN + password, 100_000, dklen=32
    )


def _dummy_hash(settings: PasswordKdfSettings) -> str:
    # This synthetic PHC record forces a full KDF verification at the current costs.
    salt = b64encode(bytes(16)).rstrip(b"=").decode("ascii")
    tag = b64encode(bytes(32)).rstrip(b"=").decode("ascii")
    return (
        f"$argon2id$v=19$m={settings.memory_cost_kib},t={settings.time_cost},p={settings.parallelism}"
        f"${salt}${tag}"
    )


def _stored_phc(value: str | None) -> tuple[str, str] | None:
    if value is None or len(value) > 128 or not value.startswith(_PEPPER_PREFIX):
        return None
    key_id, separator, encoded = value[len(_PEPPER_PREFIX) :].partition("$")
    if not separator or not _PHC.fullmatch(encoded):
        return None
    for component in encoded.rsplit("$", 2)[1:]:
        raw = component.encode("ascii")
        decoded = b64decode(raw + b"=" * (-len(raw) % 4), validate=True)
        if not hmac.compare_digest(b64encode(decoded).rstrip(b"="), raw):
            return None
    parameters = extract_parameters(encoded)
    if not (
        1 <= parameters.time_cost <= 10
        and 1 <= parameters.parallelism <= 8
        and 8 * parameters.parallelism <= parameters.memory_cost <= 262144
    ):
        return None
    return key_id, encoded


class PasswordHasher:
    def __init__(
        self,
        pepper: KeyRing,
        settings: PasswordKdfSettings,
        *,
        denied_prefixes: frozenset[str] | None = None,
    ) -> None:
        self._active_id = pepper.active_id
        self._peppers = pepper.keys_by_id()
        self._active = pepper.active
        self._denied_prefixes = _bundled_denylist() if denied_prefixes is None else denied_prefixes
        self._argon2 = Argon2Hasher(
            time_cost=settings.time_cost,
            memory_cost=settings.memory_cost_kib,
            parallelism=settings.parallelism,
            salt_len=16,
            hash_len=32,
            type=Type.ID,
        )
        self._dummy = _dummy_hash(settings)
        self._slots = asyncio.Semaphore(settings.concurrency)
        self.waiting = 0

    async def _run(self, operation: Callable[[], _Result]) -> _Result:
        self.waiting += 1
        try:
            await self._slots.acquire()
        finally:
            self.waiting -= 1
        worker = asyncio.create_task(asyncio.to_thread(operation))

        def release_slot(done: asyncio.Future[_Result]) -> None:
            self._slots.release()
            if not done.cancelled():
                done.exception()

        worker.add_done_callback(release_slot)
        return await asyncio.shield(worker)

    def _encode(self, password: bytes) -> str:
        try:
            encoded = self._argon2.hash(_peppered(self._active, password))
        except HashingError:
            raise PasswordHashError("Password hashing failed") from None
        return f"{_PEPPER_PREFIX}{self._active_id}${encoded}"

    def _encode_new(self, password: bytes) -> str:
        if _denylist_prefix(password) in self._denied_prefixes:
            raise InvalidPassword("Password is on the compromised-password denylist")
        return self._encode(password)

    async def hash_new(self, password: str, *, username: str, email: str) -> str:
        normalized = _normalize_password(password)
        folded = normalized.casefold()
        for identifier in (username, email.rpartition("@")[0]):
            if identifier and normalize("NFKC", identifier).casefold() in folded:
                raise InvalidPassword("Password must not contain account identifiers")
        encoded = normalized.encode("utf-8")
        return await self._run(lambda: self._encode_new(encoded))

    def _verify(self, password: str, stored_hash: str | None) -> PasswordVerification:
        try:
            normalized = _normalize_password(password).encode("utf-8")
        except InvalidPassword:
            normalized = b""
        stored = _stored_phc(stored_hash) if normalized else None
        key = self._peppers.get(stored[0]) if stored is not None else None
        if stored is None or key is None:
            self._verify_dummy(normalized)
            return PasswordVerification(False)
        key_id, phc = stored
        try:
            self._argon2.verify(phc, _peppered(key, normalized))
        except VerifyMismatchError:
            return PasswordVerification(False)
        except (InvalidHashError, VerificationError):
            self._verify_dummy(normalized)
            return PasswordVerification(False)
        needs_rehash = not hmac.compare_digest(key_id, self._active_id)
        if needs_rehash or self._argon2.check_needs_rehash(phc):
            return PasswordVerification(True, self._encode(normalized))
        return PasswordVerification(True)

    def _verify_dummy(self, password: bytes) -> None:
        try:
            self._argon2.verify(self._dummy, _peppered(self._active, password))
        except (InvalidHashError, VerificationError):
            return

    async def verify(self, password: str, stored_hash: str | None) -> PasswordVerification:
        """Return verification status and a replacement hash when a successful result needs one."""
        return await self._run(lambda: self._verify(password, stored_hash))
