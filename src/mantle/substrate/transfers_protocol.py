"""Owner-scoped copies. Every progress or control update fences previous workers."""

import hashlib
import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

type State = Literal["running", "paused", "verifying", "done", "cancelled", "failed"]
type ConflictPolicy = Literal["fail", "overwrite", "rename"]
type TransferRoute = Literal["via_server", "direct_lan", "direct_overlay"]
ACTIVE = ("running", "verifying")
MAX_PER_DEVICE = 3


class TransferConflict(Exception):
    pass


class TransferMissing(Exception):
    pass


class TransferBusy(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Transfer:
    id: UUID
    source_device: UUID | None
    source_path: str
    dest_device: UUID
    dest_path: str
    on_conflict: ConflictPolicy
    chunk_size: int
    created_at: datetime
    updated_at: datetime
    status: State = "running"
    revision: int = 0
    size: int | None = None
    bytes_done: int = 0
    content_hash: str | None = None
    manifest_sha256: str | None = None
    error_code: str | None = None
    dest_resolved: bool = False
    source_item: UUID | None = None
    source_version: UUID | None = None
    route: TransferRoute = "via_server"

    def __post_init__(self) -> None:
        if self.source_device is not None:
            if self.source_item is not None or self.source_version is not None:
                raise TransferConflict
        elif (
            self.source_item is None
            or self.source_version is None
            or self.on_conflict == "overwrite"
        ):
            raise TransferConflict

    def devices(self) -> set[UUID]:
        if self.source_device is None:
            return {self.dest_device}
        return {self.source_device, self.dest_device}


@dataclass(frozen=True, slots=True)
class Change:
    status: State
    size: int | None = None
    digest: str | None = None
    chunk: str | None = None
    length: int = 0
    reset: bool = False
    error: str | None = None
    destination: str | None = None
    chunks: tuple[str, ...] = ()
    """Consecutive chunks staged by a direct copy; ``chunk`` reports a single relayed one."""
    route: TransferRoute | None = None


def advance(
    old: Transfer, change: Change, now: datetime, chunks: list[str] | None = None
) -> Transfer:
    if old.error_code == "commit_uncertain" and change.status == "running":
        raise TransferConflict
    if change.status not in {
        "running": ("paused", "cancelled", "running", "verifying", "failed"),
        "verifying": ("done", "failed"),
        "paused": ("running", "cancelled"),
        "failed": ("running", "cancelled"),
    }.get(old.status, ()):
        raise TransferConflict
    new = replace(
        old,
        status=change.status,
        revision=old.revision + 1,
        updated_at=now,
        error_code=change.error,
    )
    if change.destination is not None:
        if (
            old.on_conflict != "rename"
            or old.dest_resolved
            or old.size is not None
            or old.status != "running"
            or not 1 <= len(change.destination) <= 1024
            or change != Change("running", destination=change.destination)
        ):
            raise TransferConflict
        return replace(new, dest_path=change.destination, dest_resolved=True)
    if change.route is not None:
        if old.status != "running" or change != Change("running", route=change.route):
            raise TransferConflict
        return replace(new, route=change.route)
    if change.status == "running" and old.status == "running":
        if old.on_conflict == "rename" and not old.dest_resolved:
            raise TransferConflict
        if change.chunks:
            left = 0 if old.size is None else old.size - old.bytes_done
            if (
                change != Change("running", chunks=change.chunks)
                or old.bytes_done % old.chunk_size
                or len(change.chunks) > (left + old.chunk_size - 1) // old.chunk_size
                or not all(re.fullmatch("[0-9a-f]{64}", value) for value in change.chunks)
            ):
                raise TransferConflict
            return replace(
                new, bytes_done=old.bytes_done + min(left, len(change.chunks) * old.chunk_size)
            )
        if change.chunk is not None:
            if (
                old.size is None
                or not re.fullmatch("[0-9a-f]{64}", change.chunk)
                or old.bytes_done % old.chunk_size
                or change.length <= 0
                or change.length != min(old.chunk_size, old.size - old.bytes_done)
            ):
                raise TransferConflict
            return replace(new, bytes_done=old.bytes_done + change.length)
        if (
            change.size is None
            or change.size < 0
            or not change.digest
            or not re.fullmatch("[0-9a-f]{64}", change.digest)
        ):
            raise TransferConflict
        if old.content_hash and (old.content_hash, old.size) != (change.digest, change.size):
            raise TransferConflict
        return replace(
            new,
            size=change.size,
            content_hash=change.digest,
            bytes_done=0 if change.reset else old.bytes_done,
            manifest_sha256=None,
        )
    if change.chunk or change.chunks or change.reset or change.digest or change.size is not None:
        raise TransferConflict
    if change.status == "verifying":
        if (
            old.size is None
            or old.bytes_done != old.size
            or chunks is None
            or len(chunks) != (old.size + old.chunk_size - 1) // old.chunk_size
        ):
            raise TransferConflict
        manifest = hashlib.sha256(b"".join(bytes.fromhex(c) for c in chunks)).hexdigest()
        return replace(new, manifest_sha256=manifest)
    return new


class TransferStore(Protocol):
    async def create(self, ctx: TenantContext, item: Transfer) -> None:
        raise NotImplementedError

    async def get(self, ctx: TenantContext, key: UUID) -> Transfer | None:
        raise NotImplementedError

    async def recent(self, ctx: TenantContext, *, devices_only: bool = False) -> list[Transfer]:
        raise NotImplementedError

    async def change(
        self, ctx: TenantContext, item: Transfer, request: Change, now: datetime
    ) -> Transfer:
        raise NotImplementedError
