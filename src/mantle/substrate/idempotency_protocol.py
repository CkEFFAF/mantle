"""Store contracts for transaction-bound HTTP idempotency keys."""

import re
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext

from .protocol import Owner, UnitOfWork

_ANONYMOUS_DIGEST = re.compile(r"[0-9a-f]{64}")
_KEY = re.compile(r"[!-~]{1,128}")


@dataclass(frozen=True, slots=True)
class IdempotencyScope:
    tenant: TenantContext | None
    anonymous_digest: str | None = None

    def __post_init__(self) -> None:
        if self.tenant is None:
            if (
                self.anonymous_digest is None
                or _ANONYMOUS_DIGEST.fullmatch(self.anonymous_digest) is None
            ):
                raise ValueError("Anonymous idempotency requires a trusted client fingerprint")
        elif self.anonymous_digest is not None:
            raise ValueError("Idempotency has exactly one scope")

    @property
    def key(self) -> str:
        if self.tenant is not None:
            return f"user:{self.tenant.user_id}"
        return f"anon:{self.anonymous_digest}"

    @property
    def owner(self) -> Owner:
        return Owner.global_() if self.tenant is None else Owner.user(self.tenant.user_id)


@dataclass(frozen=True, slots=True)
class StoredResponse:
    status: int
    body: JsonValue


@dataclass(frozen=True, slots=True)
class IdempotencyEntry:
    digest: bytes
    expires_at: datetime
    response: StoredResponse | None = None


class HeldIdempotencyKey(Protocol):
    @property
    def work(self) -> UnitOfWork: ...

    def savepoint(self) -> AbstractAsyncContextManager[None]: ...

    async def lookup(self, now: datetime) -> IdempotencyEntry | None: ...

    async def claim(self, digest: bytes, expires_at: datetime) -> None: ...

    async def finish(self, response: StoredResponse) -> None: ...


class IdempotencyStore(Protocol):
    def hold(
        self, scope: IdempotencyScope, key: str
    ) -> AbstractAsyncContextManager[HeldIdempotencyKey | None]: ...


def validate_idempotency_key(key: str) -> None:
    if _KEY.fullmatch(key) is None or "," in key:
        raise ValueError("Invalid Idempotency-Key")
