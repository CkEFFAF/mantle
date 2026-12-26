"""In-memory record of library copies, with the rules of the PostgreSQL one."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .library_copies_protocol import (
    Copy,
    Host,
    HostError,
    HostUnavailable,
    HostUse,
    StoragePlan,
    StorageUse,
    StoredFile,
)


@dataclass
class FakeBlob:
    size: int
    created_at: datetime
    name: str | None = None
    refcount: int = 1
    cached: bool = True
    used_at: datetime | None = None
    wanted_at: datetime | None = None


@dataclass
class _Owner:
    plan: StoragePlan = StoragePlan()
    blobs: dict[str, FakeBlob] = field(default_factory=dict)
    copies: dict[tuple[str, UUID], Copy] = field(default_factory=dict)


class InMemoryLibraryCopies:
    def __init__(self, devices: dict[UUID, UUID] | None = None) -> None:
        self.devices = devices if devices is not None else {}
        """Active device to owner."""
        self._owners: dict[UUID, _Owner] = {}

    def owner(self, user: UUID) -> _Owner:
        return self._owners.setdefault(user, _Owner())

    def _holders(self, own: _Owner, sha: str) -> tuple[UUID, ...]:
        return tuple(sorted(d for s, d in own.copies if s == sha and d in self.devices))

    def _missing(self, own: _Owner, sha: str) -> tuple[bool, int]:
        return own.plan.missing(self._holders(own, sha))

    def _file(self, own: _Owner, sha: str) -> StoredFile:
        blob = own.blobs[sha]
        return StoredFile(
            sha, blob.size, blob.cached, blob.name, blob.created_at, self._holders(own, sha)
        )

    def _live(self, own: _Owner) -> dict[str, FakeBlob]:
        return {sha: blob for sha, blob in own.blobs.items() if blob.refcount > 0}

    async def plan(self, ctx: TenantContext) -> StoragePlan:
        own = self.owner(ctx.user_id)
        # A revoked device keeps nothing any more.
        hosts = tuple(h for h in own.plan.hosts if h.device_id in self.devices)
        own.plan = replace(own.plan, hosts=hosts)
        return own.plan

    async def save_plan(self, ctx: TenantContext, plan: StoragePlan, now: datetime) -> None:
        chosen = [host.device_id for host in plan.hosts]
        if len(set(chosen)) != len(chosen) or any(
            self.devices.get(d) != ctx.user_id for d in chosen
        ):
            raise HostUnavailable
        hosts = sorted((replace(h, error=None) for h in plan.hosts), key=lambda h: h.device_id)
        self.owner(ctx.user_id).plan = replace(plan, hosts=tuple(hosts))

    async def host_error(self, ctx: TenantContext, device: UUID, error: HostError | None) -> None:
        own = self.owner(ctx.user_id)

        def mark(host: Host) -> Host:
            return replace(host, error=error) if host.device_id == device else host

        own.plan = replace(own.plan, hosts=tuple(map(mark, own.plan.hosts)))

    async def use(self, ctx: TenantContext) -> StorageUse:
        own = self.owner(ctx.user_id)
        live = self._live(own)
        short = [b.size for s, b in live.items() if any(self._missing(own, s))]
        hosts: dict[UUID, HostUse] = {}
        for (_, device), copy in own.copies.items():
            old = hosts.get(device, HostUse())
            hosts[device] = HostUse(old.files + 1, old.bytes + copy.size)
        return StorageUse(
            len(live),
            sum(b.size for b in live.values()),
            sum(b.size for b in live.values() if b.cached),
            len(short),
            sum(short),
            sum(not b.cached and not self._holders(own, s) for s, b in live.items()),
            hosts,
        )

    async def file(self, ctx: TenantContext, sha: str) -> StoredFile | None:
        own = self.owner(ctx.user_id)
        return self._file(own, sha) if sha in self._live(own) else None

    async def copies(self, ctx: TenantContext, sha: str) -> list[Copy]:
        own = self.owner(ctx.user_id)
        found = [own.copies[sha, device] for device in self._holders(own, sha)]
        return sorted(found, key=lambda c: c.device_id != own.plan.main)

    async def short(
        self, ctx: TenantContext, online: Sequence[UUID], limit: int
    ) -> list[StoredFile]:
        own = self.owner(ctx.user_id)
        found = []
        for sha, blob in self._live(own).items():
            holders = set(self._holders(own, sha))
            lacks, backups = self._missing(own, sha)
            targets = {
                h.device_id
                for h in own.plan.hosts
                if h.device_id in online and (lacks if h.role == "main" else backups)
            }
            if (blob.cached or holders & set(online)) and targets - holders:
                kept = len(holders & {h.device_id for h in own.plan.hosts})
                found.append((kept, blob.created_at, sha))
        return [self._file(own, sha) for _, _, sha in sorted(found)[:limit]]

    async def wanted(self, ctx: TenantContext, limit: int) -> list[StoredFile]:
        own = self.owner(ctx.user_id)
        found = [
            (blob.wanted_at is None, blob.wanted_at or blob.created_at, sha)
            for sha, blob in self._live(own).items()
            if not blob.cached and (blob.wanted_at is not None or not own.plan.hosts)
        ]
        return [self._file(own, sha) for _, _, sha in sorted(found)[:limit]]

    async def spare(self, ctx: TenantContext, online: Sequence[UUID], limit: int) -> list[Copy]:
        own = self.owner(ctx.user_id)
        chosen = {h.device_id for h in own.plan.hosts}
        found = []
        for (sha, device), copy in sorted(own.copies.items()):
            blob = own.blobs.get(sha)
            safe = blob is not None and (
                not any(self._missing(own, sha)) if chosen else blob.cached
            )
            if device in online and (blob is None or device not in chosen and safe):
                found.append(copy)
        return found[:limit]

    async def stale(
        self, ctx: TenantContext, online: Sequence[UUID], before: datetime, limit: int
    ) -> list[Copy]:
        own = self.owner(ctx.user_id)
        found = [c for c in own.copies.values() if c.device_id in online and c.checked_at < before]
        return sorted(found, key=lambda c: (c.checked_at, c.sha256))[:limit]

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
        own = self.owner(ctx.user_id)
        cached = {sha: blob for sha, blob in self._live(own).items() if blob.cached}
        last = {sha: blob.used_at or blob.created_at for sha, blob in cached.items()}
        order = sorted(sorted(cached), key=lambda s: last[s], reverse=True)
        order.sort(key=lambda s: cached[s].size > small)
        running, found = 0, []
        for sha in order:
            running += cached[sha].size
            spare = idle is not None and cached[sha].size > small and last[sha] < idle
            if (
                (running > keep_bytes or spare)
                and self._safe(own, sha)
                and cached[sha].created_at < before
            ):
                found.append(self._file(own, sha))
        return found[::-1][:limit]

    async def absent(
        self, ctx: TenantContext, online: Sequence[UUID], small: int, limit: int
    ) -> list[StoredFile]:
        own = self.owner(ctx.user_id)
        found = [
            sha
            for sha, blob in sorted(self._live(own).items())
            if not blob.cached and blob.size <= small and set(self._holders(own, sha)) & set(online)
        ]
        found.sort(key=lambda s: own.blobs[s].created_at, reverse=True)
        return [self._file(own, sha) for sha in found[:limit]]

    def _safe(self, own: _Owner, sha: str) -> bool:
        return bool(own.plan.hosts) and not any(self._missing(own, sha))

    async def evict(self, ctx: TenantContext, sha: str) -> bool:
        own = self.owner(ctx.user_id)
        blob = self._live(own).get(sha)
        if blob is None or not blob.cached or not self._safe(own, sha):
            return False
        blob.cached, blob.wanted_at = False, None
        return True

    async def restored(self, ctx: TenantContext, sha: str, now: datetime) -> None:
        if blob := self.owner(ctx.user_id).blobs.get(sha):
            blob.cached, blob.wanted_at, blob.used_at = True, None, now

    async def want(self, ctx: TenantContext, sha: str, now: datetime) -> None:
        if blob := self._live(self.owner(ctx.user_id)).get(sha):
            blob.cached, blob.wanted_at = False, blob.wanted_at or now

    async def touch(self, ctx: TenantContext, sha: str, now: datetime) -> None:
        if blob := self.owner(ctx.user_id).blobs.get(sha):
            blob.used_at = now

    async def keep(self, ctx: TenantContext, copy: Copy) -> None:
        self.owner(ctx.user_id).copies[copy.sha256, copy.device_id] = copy

    async def forget(self, ctx: TenantContext, sha: str, device: UUID) -> None:
        self.owner(ctx.user_id).copies.pop((sha, device), None)
