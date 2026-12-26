"""Where library files are kept: verified copies on the owner's devices and a server cache."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

type HostError = Literal["folder", "outside", "denied", "full", "refused", "old_client"]
type HostRole = Literal["main", "backup"]
"""The main device has every file and is read first. A backup catches up whenever it is on."""
DEFAULT_CACHE_BYTES = 2 * 1024**3


class HostUnavailable(Exception):
    """The chosen device is not one of the owner's active devices."""


@dataclass(frozen=True, slots=True)
class Host:
    device_id: UUID
    folder: str
    max_bytes: int
    error: str | None = None
    role: HostRole = "backup"


@dataclass(frozen=True, slots=True)
class StoragePlan:
    copies: int = 2
    cache_bytes: int = DEFAULT_CACHE_BYTES
    hosts: tuple[Host, ...] = ()

    @property
    def main(self) -> UUID | None:
        return next((host.device_id for host in self.hosts if host.role == "main"), None)

    def missing(self, holders: Collection[UUID]) -> tuple[bool, int]:
        """Whether the main device lacks a file, and how many backups it still needs."""
        others = sum(h.device_id in holders for h in self.hosts if h.role != "main")
        lacks = self.main is not None and self.main not in holders
        return lacks, max(0, self.needed() - (self.main is not None) - others)

    def needed(self) -> int:
        """How many copies a file has once it is safe to drop from the server."""
        return min(self.copies, len(self.hosts))


@dataclass(frozen=True, slots=True)
class HostUse:
    files: int = 0
    bytes: int = 0


@dataclass(frozen=True, slots=True)
class StorageUse:
    files: int
    bytes: int
    cached_bytes: int
    waiting_files: int
    """Files with fewer copies than asked for."""
    waiting_bytes: int
    lost_files: int
    """Files that are neither on the server nor on any device."""
    hosts: dict[UUID, HostUse]


@dataclass(frozen=True, slots=True)
class StoredFile:
    sha256: str
    size: int
    cached: bool
    name: str | None
    created_at: datetime
    holders: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class Copy:
    sha256: str
    device_id: UUID
    path: str
    file_version: str
    """What the device calls this state of the file. A different one means someone changed it."""
    size: int
    checked_at: datetime


class LibraryCopies(Protocol):
    async def plan(self, ctx: TenantContext) -> StoragePlan: ...
    async def save_plan(self, ctx: TenantContext, plan: StoragePlan, now: datetime) -> None: ...
    async def host_error(
        self, ctx: TenantContext, device: UUID, error: HostError | None
    ) -> None: ...
    async def use(self, ctx: TenantContext) -> StorageUse: ...
    async def file(self, ctx: TenantContext, sha: str) -> StoredFile | None: ...
    async def copies(self, ctx: TenantContext, sha: str) -> list[Copy]:
        """The one on the main device first."""
        ...

    async def short(
        self, ctx: TenantContext, online: Sequence[UUID], limit: int
    ) -> list[StoredFile]:
        """Files with too few copies that can be read now and have an online device to go to."""

    async def wanted(self, ctx: TenantContext, limit: int) -> list[StoredFile]:
        """Files to bring back: someone asked for them, or no device keeps files any more."""

    async def spare(self, ctx: TenantContext, online: Sequence[UUID], limit: int) -> list[Copy]:
        """Copies that can go: the file is gone, or its device no longer keeps files."""

    async def stale(
        self, ctx: TenantContext, online: Sequence[UUID], before: datetime, limit: int
    ) -> list[Copy]: ...

    async def surplus(
        self,
        ctx: TenantContext,
        keep_bytes: int,
        before: datetime,
        limit: int,
        *,
        small: int = 0,
        idle: datetime | None = None,
    ) -> list[StoredFile]:
        """Safe files the cache can do without, the ones not used for longest first: beyond its
        size, where files up to ``small`` bytes go last, or larger and not used since ``idle``."""
        ...

    async def absent(
        self, ctx: TenantContext, online: Sequence[UUID], small: int, limit: int
    ) -> list[StoredFile]:
        """Files up to ``small`` bytes the server lacks and an online device has, latest first."""
        ...

    async def evict(self, ctx: TenantContext, sha: str) -> bool:
        """Mark a file as no longer on the server, only while it has enough copies."""

    async def restored(self, ctx: TenantContext, sha: str, now: datetime) -> None: ...
    async def want(self, ctx: TenantContext, sha: str, now: datetime) -> None: ...
    async def touch(self, ctx: TenantContext, sha: str, now: datetime) -> None: ...
    async def keep(self, ctx: TenantContext, copy: Copy) -> None:
        """Record a verified copy, or a new check of a known one."""

    async def forget(self, ctx: TenantContext, sha: str, device: UUID) -> None: ...
