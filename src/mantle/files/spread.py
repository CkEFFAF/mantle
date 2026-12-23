"""Library content that may live on the owner's devices, with this server as a cache (m24 §9)."""

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Protocol
from uuid import UUID

from mantle.core.protocol import Clock
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.substrate.library_copies_protocol import LibraryCopies, StoredFile
from mantle.substrate.library_protocol import StorageUnavailable

from .objects import BlobStore, LocalBlobs, Prepared, backend, object_key

_TOUCH = timedelta(minutes=10)
_BAD_NAME = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
type Copies = Callable[[], Awaitable[LibraryCopies | None]]
type Tenant = Callable[[UUID], TenantContext]


class Remote(Protocol):
    async def open(
        self, ctx: TenantContext, sha: str, start: int, size: int
    ) -> AsyncIterator[bytes] | None:
        """Read from a device that is reachable now, or ``None``."""


def device_path(folder: str, file: StoredFile, attempt: int = 0) -> str:
    """A name its owner recognises, made unique by the content, in one folder per month."""
    mark = "\\" if re.match(r"^[A-Za-z]:", folder) else "/"
    name = PurePosixPath(_BAD_NAME.sub("_", file.name or "file"))
    ending = name.suffix if len(name.suffix) <= 12 else ""
    stem = name.name[: len(name.name) - len(ending)].strip(" .")
    while len(stem.encode()) > 150:
        stem = stem[:-1]
    unique = file.sha256[:8] + (f"-{attempt}" if attempt else "")
    parts = (f"{file.created_at:%Y-%m}", f"{stem or 'file'}-{unique}{ending.rstrip(' .')}")
    return folder.rstrip("/\\") + mark + mark.join(parts)


class SpreadBlobs(LocalBlobs):
    """The local folder first, then a device.

    Only the process that holds the device connections has a ``remote``. Others, such as the
    worker, ask for the file and wait for that process to bring it back.
    """

    def __init__(
        self, root: Path, copies: Copies, clock: Clock, tenant: Tenant, *, wait_s: float = 0
    ) -> None:
        super().__init__(root)
        self.copies = copies
        self.remote: Remote | None = None
        self._clock = clock
        self._wait_s = wait_s
        self._ctx = tenant
        self._touched: dict[tuple[UUID, str], datetime] = {}

    def has(self, user: UUID, sha: str) -> bool:
        return (self.root / object_key(user, sha)).is_file()

    async def local(self, user: UUID, sha: str, start: int, size: int) -> AsyncIterator[bytes]:
        return await super().open(user, sha, start, size)

    async def _touch(self, user: UUID, sha: str) -> None:
        # The cache keeps what was used last. Reading one file in many ranges counts once.
        now = self._clock.now()
        last = self._touched.get((user, sha))
        if last is not None and now - last < _TOUCH:
            return
        if len(self._touched) > 5_000:
            self._touched.clear()
        self._touched[user, sha] = now
        if copies := await self.copies():
            await copies.touch(self._ctx(user), sha, now)

    async def put(self, user: UUID, file: Prepared) -> None:
        await super().put(user, file)
        if copies := await self.copies():
            await copies.restored(self._ctx(user), file.sha256, self._clock.now())

    async def open(self, user: UUID, sha: str, start: int, size: int) -> AsyncIterator[bytes]:
        if await asyncio.to_thread(self.has, user, sha):
            await self._touch(user, sha)
            return await self.local(user, sha, start, size)
        copies = await self.copies()
        if copies is None:
            raise StorageUnavailable
        ctx = self._ctx(user)
        if self.remote is not None:
            stream = await self.remote.open(ctx, sha, start, size)
            if stream is not None:
                return stream
        await copies.want(ctx, sha, self._clock.now())
        for _ in range(int(self._wait_s)):
            await asyncio.sleep(1)
            if await asyncio.to_thread(self.has, user, sha):
                return await self.local(user, sha, start, size)
        raise StorageUnavailable


def library_backend(
    settings: Settings, copies: Copies, clock: Clock, tenant: Tenant, *, wait_s: float = 0
) -> BlobStore:
    """A private bucket has room of its own, so only local storage spreads to devices."""
    store = backend(settings)
    if not isinstance(store, LocalBlobs):
        return store
    return SpreadBlobs(settings.storage_path, copies, clock, tenant, wait_s=wait_s)
