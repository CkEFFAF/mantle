"""In-memory idempotency storage with transaction-like claim behavior."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime

from mantle.core.tenancy import TenantContext

from .idempotency_protocol import (
    IdempotencyEntry,
    IdempotencyScope,
    StoredResponse,
    validate_idempotency_key,
)


@dataclass(frozen=True, slots=True)
class _FakeWork:
    tenant: TenantContext | None


@dataclass(slots=True)
class _FakeHeldKey:
    work: _FakeWork
    entry: IdempotencyEntry | None

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        yield

    async def lookup(self, now: datetime) -> IdempotencyEntry | None:
        if self.entry is None or self.entry.expires_at <= now:
            return None
        return deepcopy(self.entry)

    async def claim(self, digest: bytes, expires_at: datetime) -> None:
        self.entry = IdempotencyEntry(digest, expires_at)

    async def finish(self, response: StoredResponse) -> None:
        if self.entry is None:
            raise RuntimeError("Claim the idempotency key before completing it")
        self.entry = replace(self.entry, response=deepcopy(response))


class InMemoryIdempotencyStore:
    def __init__(self) -> None:
        self._entries: dict[tuple[str, str], IdempotencyEntry] = {}
        self._busy: set[tuple[str, str]] = set()

    @asynccontextmanager
    async def hold(self, scope: IdempotencyScope, key: str) -> AsyncIterator[_FakeHeldKey | None]:
        validate_idempotency_key(key)
        locator = (scope.key, key)
        if locator in self._busy:
            yield None
            return
        self._busy.add(locator)
        held = _FakeHeldKey(_FakeWork(scope.tenant), self._entries.get(locator))
        try:
            yield held
            if held.entry is not None:
                self._entries[locator] = held.entry
        finally:
            self._busy.remove(locator)
