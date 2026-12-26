"""Keep library files on the owner's devices and use the server as a cache (m24 §9).

One round per owner with a connected device: bring back what was asked for, give every file its
copies, check old copies, remove those nobody needs and trim the cache. A file leaves the server
only after enough devices have confirmed its SHA-256.
"""

import asyncio
import hashlib
import logging
import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import IO, cast
from uuid import UUID

from pydantic import JsonValue

from mantle.auth.principal import background_tenant
from mantle.core.errors import MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks
from mantle.files.device import CHUNK, DeviceFileService
from mantle.files.objects import Prepared
from mantle.files.spread import SpreadBlobs, device_path
from mantle.runtime.protocol import DeviceBridge, DeviceOffline
from mantle.runtime.transfer import LibrarySource, TransferFailed, copy_file
from mantle.substrate.database import CONNECTION_ERRORS
from mantle.substrate.library_copies_protocol import (
    Copy,
    HostError,
    LibraryCopies,
    StoragePlan,
    StoredFile,
)
from mantle.substrate.library_protocol import LibraryError

_LOG = logging.getLogger("mantle.library")
FILES_FEATURE = "files.v2"
DELETE_FEATURE = "files.delete.v1"
SMALL = 8 * 1024 * 1024
"""Up to this size a file is brought back whole before it is served."""
KEPT_SMALL = 20 * 1024 * 1024
"""Files up to this size stay on the server, so papers and notes open while devices are off."""
MAX_FILE = 1 << 40
DISK_RESERVE = 5 * 1024**3
"""Free space the server keeps, whatever the cache size is set to."""
_EVERY = timedelta(seconds=60)
_CHECK_AFTER = timedelta(days=7)
_SETTLE = timedelta(minutes=10)
"""New files stay on the server this long, for the jobs that read them."""
_IDLE = timedelta(days=30)
"""A larger file nobody opened for this long is left to the devices."""
_CALL_S = 60.0
_HASH_S = 1100.0
type Bridges = Callable[[], Awaitable[DeviceBridge | None]]


class _Refused(Exception):
    """The device answered, but not with the file."""

    def __init__(self, code: str | None) -> None:
        super().__init__()
        self.code = code


_READ_ERRORS = (_Refused, MantleError, DeviceOffline)


def free_bytes(root: Path) -> int:
    return shutil.disk_usage(root).free


def _trouble(error: TransferFailed) -> HostError:
    if error.code != "forbidden":
        return "folder" if error.code == "not_found" else "refused"
    outside = ("outside", "No folder is allowed")
    return "outside" if any(word in error.message for word in outside) else "denied"


class Spreader:
    def __init__(
        self,
        links: DeviceLinks,
        blobs: SpreadBlobs,
        bridges: Bridges,
        clock: Clock,
        ids: IdSource,
        free: Callable[[Path], int] = free_bytes,
    ) -> None:
        self._links, self._blobs, self._bridges = links, blobs, bridges
        self._clock, self._ids, self._free = clock, ids, free
        self._fills: dict[tuple[UUID, str], asyncio.Task[bool]] = {}
        self._rounds: dict[UUID, asyncio.Task[None]] = {}
        self._due: dict[UUID, datetime] = {}
        # Removing a file from the cache and bringing one back never cross.
        self._cache = asyncio.Lock()

    # Devices ------------------------------------------------------------------------------

    def online(self, owner: UUID) -> dict[UUID, frozenset[str]]:
        return {
            device: features
            for user, device, features in self._links.connected()
            if user == owner and FILES_FEATURE in features
        }

    def _files(
        self, ctx: TenantContext, device: UUID, seconds: float = _CALL_S
    ) -> DeviceFileService:
        async def call(op: str, args: JsonObject) -> JsonValue:
            bridge = await self._bridges()
            if bridge is None:
                raise DeviceOffline
            sent: JsonObject = {**args, "service": FILES_FEATURE}
            reply = await bridge.invoke(
                ctx, device, op, sent, run_id=self._ids(), timeout_s=seconds
            )
            if not reply.ok:
                raise DeviceOffline if reply.error_code == "timeout" else _Refused(reply.error_code)
            return reply.data

        return DeviceFileService(call)

    async def _verify(self, ctx: TenantContext, store: LibraryCopies, copy: Copy) -> Copy | None:
        """Hash the file on its device. A changed or missing one no longer counts."""
        try:
            found = await self._files(ctx, copy.device_id, _HASH_S).stat(copy.path, True)
        except DeviceOffline:
            return None
        except (_Refused, MantleError) as error:
            if not isinstance(error, _Refused) or error.code != "not_found":
                return None
            await store.forget(ctx, copy.sha256, copy.device_id)
            _LOG.info("A library copy is gone from device %s", copy.device_id)
            return None
        if found.content_hash != copy.sha256:
            await store.forget(ctx, copy.sha256, copy.device_id)
            _LOG.info("A library copy was changed on device %s", copy.device_id)
            return None
        checked = replace(copy, file_version=found.version, checked_at=self._clock.now())
        await store.keep(ctx, checked)
        return checked

    async def _near(self, ctx: TenantContext, store: LibraryCopies, sha: str) -> list[Copy]:
        online = self.online(ctx.user_id)
        return [copy for copy in await store.copies(ctx, sha) if copy.device_id in online]

    # Reading ------------------------------------------------------------------------------

    async def open(
        self, ctx: TenantContext, sha: str, start: int, size: int
    ) -> AsyncIterator[bytes] | None:
        store = await self._blobs.copies()
        file = await store.file(ctx, sha) if store else None
        if store is None or file is None:
            return None
        if file.size <= SMALL:
            if not await self.fill(ctx, sha):
                return None
            return await self._blobs.local(ctx.user_id, sha, start, size)
        for copy in await self._near(ctx, store, sha):
            files = self._files(ctx, copy.device_id)
            for _ in range(2):
                try:
                    first, total, _ = await files.read(
                        copy.path, start, min(CHUNK, size), copy.file_version
                    )
                    if total != file.size:
                        raise _Refused("changed")
                except DeviceOffline:
                    break
                except (_Refused, MantleError):
                    # Touched on the device since the last check: look at the content once.
                    checked = await self._verify(ctx, store, copy)
                    if checked is None:
                        break
                    copy = checked
                    continue
                if start == 0 and size == file.size and await self._room(ctx, store, size):
                    return self._through(ctx, files, copy, file, first)
                return self._rest(ctx, files, copy, first, start + len(first), start + size)
        return None

    async def _rest(
        self,
        ctx: TenantContext,
        files: DeviceFileService,
        copy: Copy,
        first: bytes,
        start: int,
        end: int,
    ) -> AsyncIterator[bytes]:
        try:
            yield first
            async for chunk in files.stream(copy.path, start, end, copy.file_version):
                yield chunk
        finally:
            # Only now: the device's upload belongs to the reader first.
            self._filling(ctx, copy.sha256)

    async def _through(
        self,
        ctx: TenantContext,
        files: DeviceFileService,
        copy: Copy,
        file: StoredFile,
        first: bytes,
    ) -> AsyncIterator[bytes]:
        """Hand a whole file on and keep it on the way, so it crosses the device's line once."""
        handle = await self._part()
        path, digest, kept = Path(handle.name), hashlib.sha256(), False
        try:
            stream = files.stream(copy.path, len(first), file.size, copy.file_version)
            chunk: bytes | None = first
            while chunk is not None:
                digest.update(chunk)
                await asyncio.to_thread(handle.write, chunk)
                yield chunk
                chunk = await anext(stream, None)
            handle.close()
            if digest.hexdigest() == file.sha256:
                async with self._cache:
                    await self._blobs.put(ctx.user_id, Prepared(path, file.sha256, "", file.size))
                kept = True
        finally:
            handle.close()
            path.unlink(missing_ok=True)
            if not kept:
                self._filling(ctx, file.sha256)

    async def _part(self) -> IO[bytes]:
        folder = self._blobs.root / "library-parts" / "from-devices"
        await asyncio.to_thread(folder.mkdir, mode=0o700, parents=True, exist_ok=True)
        return cast(IO[bytes], NamedTemporaryFile(dir=folder, delete=False))

    # The cache ----------------------------------------------------------------------------

    def _filling(self, ctx: TenantContext, sha: str) -> asyncio.Task[bool]:
        key = ctx.user_id, sha
        task = self._fills.get(key)
        if task is None:
            task = self._fills[key] = asyncio.create_task(self._fill(ctx, sha))
            task.add_done_callback(lambda _: self._fills.pop(key, None))
        return task

    async def fill(self, ctx: TenantContext, sha: str) -> bool:
        """Bring a file back to the server. Several readers wait for one copy."""
        return await asyncio.shield(self._filling(ctx, sha))

    async def _fill(self, ctx: TenantContext, sha: str) -> bool:
        store = await self._blobs.copies()
        file = await store.file(ctx, sha) if store else None
        if store is None or file is None:
            return False
        if await asyncio.to_thread(self._blobs.has, ctx.user_id, sha):
            if not file.cached:
                await store.restored(ctx, sha, self._clock.now())
            return True
        if not await self._room(ctx, store, file.size):
            _LOG.warning("No space on the server for a library file")
            return False
        for copy in await self._near(ctx, store, sha):
            if await self._pull(ctx, copy, file):
                return True
            await self._verify(ctx, store, copy)
        return False

    async def _pull(self, ctx: TenantContext, copy: Copy, file: StoredFile) -> bool:
        digest = hashlib.sha256()
        with await self._part() as handle:
            path = Path(handle.name)
            try:
                files = self._files(ctx, copy.device_id)
                stream = files.stream(copy.path, 0, file.size, copy.file_version)
                async for chunk in stream:
                    digest.update(chunk)
                    await asyncio.to_thread(handle.write, chunk)
                handle.close()
                if digest.hexdigest() != file.sha256:
                    return False
                async with self._cache:
                    # The type was found when the file was first stored; it is not needed here.
                    await self._blobs.put(ctx.user_id, Prepared(path, file.sha256, "", file.size))
                return True
            except (*_READ_ERRORS, OSError):
                return False
            finally:
                handle.close()
                path.unlink(missing_ok=True)

    async def _room(self, ctx: TenantContext, store: LibraryCopies, size: int) -> bool:
        async def free() -> int:
            return await asyncio.to_thread(self._free, self._blobs.root)

        if await free() - size < DISK_RESERVE:
            await self._trim(ctx, store, await store.plan(ctx), extra=size)
        # A person asked for this file: use part of the reserve rather than refuse.
        return await free() - size > DISK_RESERVE // 5

    async def _trim(
        self, ctx: TenantContext, store: LibraryCopies, plan: StoragePlan, extra: int = 0
    ) -> None:
        if not plan.hosts:
            return
        keep = plan.cache_bytes
        missing = DISK_RESERVE + extra - await asyncio.to_thread(self._free, self._blobs.root)
        if missing > 0:
            keep = min(keep, max(0, (await store.use(ctx)).cached_bytes - missing))
        now = self._clock.now()
        while files := await store.surplus(
            ctx, keep, now - _SETTLE, 100, small=KEPT_SMALL, idle=now - _IDLE
        ):
            removed = 0
            for file in files:
                async with self._cache:
                    if await store.evict(ctx, file.sha256):
                        await self._blobs.delete(ctx.user_id, file.sha256)
                        removed += 1
            if not removed:
                return

    # Copies -------------------------------------------------------------------------------

    async def _send(
        self, ctx: TenantContext, bridge: DeviceBridge, file: StoredFile, device: UUID, folder: str
    ) -> Copy | HostError | None:
        """Put a verified copy on a device. ``None`` when it went offline."""

        async def read(offset: int, count: int) -> bytes:
            stream = await self._blobs.local(ctx.user_id, file.sha256, offset, count)
            return b"".join([part async for part in stream])

        async def check() -> None:
            return None

        run = self._ids()
        source = LibrarySource(run, run, file.size, file.sha256, read, check)
        files = self._files(ctx, device, _HASH_S)
        for attempt in range(4):
            path = device_path(folder, file, attempt)
            try:
                try:
                    done = await copy_file(
                        bridge,
                        ctx,
                        source=source,
                        source_path="library",
                        target=device,
                        target_path=path,
                        run_id=run,
                        max_bytes=MAX_FILE,
                        resume_window_s=30,
                    )
                    path = done.path
                except TransferFailed as error:
                    if error.code == "already_exists":
                        # Left by an earlier copy that could not be recorded, or somebody's file.
                        if (await files.stat(path, True)).content_hash != file.sha256:
                            continue
                    elif error.code in ("storage_unavailable", "device_unavailable"):
                        return None
                    else:
                        # A fixed text of the client, which names no path.
                        _LOG.warning("Device %s refused a copy: %s", device, error.message[:120])
                        return _trouble(error)
                found = await files.stat(path, False)
                now = self._clock.now()
                return Copy(file.sha256, device, path, found.version, file.size, now)
            except DeviceOffline:
                return None
            except (_Refused, MantleError):
                return "refused"
        return "refused"

    async def _spread(self, ctx: TenantContext, store: LibraryCopies, plan: StoragePlan) -> None:
        bridge = await self._bridges()
        if bridge is None or not plan.hosts:
            return
        used = {device: use.bytes for device, use in (await store.use(ctx)).hosts.items()}
        hosts = {host.device_id: host for host in plan.hosts}
        out: set[UUID] = set()
        tried: set[str] = set()
        while ready := [d for d in self.online(ctx.user_id) if d in hosts and d not in out]:
            # A device that no longer keeps files can still give back what it has.
            near = [d for d in self.online(ctx.user_id) if d not in out]
            files = [f for f in await store.short(ctx, near, 200) if f.sha256 not in tried]
            if not files:
                return
            for file in files:
                tried.add(file.sha256)
                if not await self.fill(ctx, file.sha256):
                    continue
                lacks, backups = plan.missing(file.holders)
                # The main device, then the emptiest backup, so files spread evenly.
                choices = sorted(
                    (d for d in ready if d not in out and d not in file.holders),
                    key=lambda d: (d != plan.main, used.get(d, 0) / hosts[d].max_bytes),
                )
                for device in choices:
                    if not (lacks if device == plan.main else backups):
                        continue
                    if used.get(device, 0) + file.size > hosts[device].max_bytes:
                        await store.host_error(ctx, device, "full")
                        continue
                    result = await self._send(ctx, bridge, file, device, hosts[device].folder)
                    if isinstance(result, Copy):
                        await store.keep(ctx, result)
                        await store.host_error(ctx, device, None)
                        used[device] = used.get(device, 0) + file.size
                        backups -= device != plan.main
                        continue
                    if result is not None:
                        await store.host_error(ctx, device, result)
                    out.add(device)

    async def _tidy(self, ctx: TenantContext, store: LibraryCopies) -> None:
        online = self.online(ctx.user_id)
        able = [device for device, features in online.items() if DELETE_FEATURE in features]
        for copy in await store.spare(ctx, able, 200):
            bridge = await self._bridges()
            if bridge is None:
                return
            args: dict[str, JsonValue] = {
                "path": copy.path,
                "sha256": copy.sha256,
                "service": FILES_FEATURE,
            }
            try:
                reply = await bridge.invoke(
                    ctx,
                    copy.device_id,
                    "files.delete",
                    args,
                    run_id=self._ids(),
                    timeout_s=_HASH_S,
                )
            except DeviceOffline:
                continue
            # A file its owner changed stays where it is and is no longer ours.
            if reply.ok or reply.error_code in ("not_found", "version_conflict"):
                await store.forget(ctx, copy.sha256, copy.device_id)

    async def round(self, ctx: TenantContext, *, full: bool = True) -> None:
        store = await self._blobs.copies()
        if store is None:
            return
        for file in await store.wanted(ctx, 50):
            await self.fill(ctx, file.sha256)
        if not full:
            return
        plan = await store.plan(ctx)
        await self._spread(ctx, store, plan)
        await self._small(ctx, store, plan)
        before = self._clock.now() - _CHECK_AFTER
        for copy in await store.stale(ctx, list(self.online(ctx.user_id)), before, 5):
            await self._verify(ctx, store, copy)
        await self._tidy(ctx, store)
        await self._trim(ctx, store, plan)

    async def _small(self, ctx: TenantContext, store: LibraryCopies, plan: StoragePlan) -> None:
        """Bring back small files the server lacks, as far as the cache and the disk have room."""
        room = plan.cache_bytes - (await store.use(ctx)).cached_bytes
        for file in await store.absent(ctx, list(self.online(ctx.user_id)), KEPT_SMALL, 50):
            free = await asyncio.to_thread(self._free, self._blobs.root)
            if file.size > min(room, free - DISK_RESERVE) or not await self.fill(ctx, file.sha256):
                return
            room -= file.size

    async def _safely(self, ctx: TenantContext, full: bool) -> None:
        try:
            await self.round(ctx, full=full)
        except (*CONNECTION_ERRORS, LibraryError, OSError):
            _LOG.warning("Library copies could not be updated")

    def nudge(self, owner: UUID) -> None:
        """Something changed for this owner: do a full round at the next tick."""
        self._due.pop(owner, None)

    def tick(self) -> None:
        now = self._clock.now()
        owners = {owner for owner, _, _ in self._links.connected()}
        self._due = {k: v for k, v in self._due.items() if k in owners}
        for owner in owners:
            if owner in self._rounds:
                continue
            full = now >= self._due.get(owner, now)
            if full:
                self._due[owner] = now + _EVERY
            task = asyncio.create_task(self._safely(background_tenant(owner), full))
            self._rounds[owner] = task
            task.add_done_callback(partial(self._finished, owner))

    def _finished(self, owner: UUID, _: asyncio.Task[None]) -> None:
        self._rounds.pop(owner, None)

    async def close(self) -> None:
        tasks = [*self._rounds.values(), *self._fills.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
