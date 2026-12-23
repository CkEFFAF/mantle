"""Restartable, checksum-verified file copies over authenticated device connections."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.transfers_protocol import (
    Change,
    Transfer,
    TransferConflict,
    TransferMissing,
    TransferStore,
)

from .direct import DIRECT, Route
from .protocol import DeviceBridge, DeviceOffline, DeviceView
from .transfer import (
    FILES_V2,
    HASH_TIMEOUT_S,
    CheckedBridge,
    LibrarySource,
    TransferFailed,
    copy_file,
)

_LOG = logging.getLogger(__name__)
STALE_AFTER = timedelta(minutes=20)


class TransferBridge(DeviceBridge, Protocol):
    async def owned(self, ctx: TenantContext, device_id: UUID) -> DeviceView | None: ...

    def with_file_guard(self, guard: Callable[[], Awaitable[None]]) -> DeviceBridge:
        """Revalidate a write after acquiring the device's send lock."""
        ...


async def require_endpoints(bridge: TransferBridge, ctx: TenantContext, item: Transfer) -> None:
    for key in sorted(item.devices()):
        endpoint = await bridge.owned(ctx, key)
        if endpoint is None:
            raise TransferMissing
        if not endpoint.online:
            raise DeviceOffline
        if FILES_V2 not in endpoint.features:
            raise TransferFailed("unsupported", "Upgrade the device to use verified transfers")
        if key == item.dest_device and "transfer.v1" not in endpoint.features:
            raise TransferFailed("unsupported", "Upgrade the destination for verified transfers")
    if (
        item.on_conflict != "rename"
        and item.source_device == item.dest_device
        and item.source_path == item.dest_path
    ):
        raise TransferConflict


async def choose_destination(bridge: DeviceBridge, ctx: TenantContext, item: Transfer) -> Transfer:
    """Select a name after admission and before the first chunk. The final no-replace commit still decides races."""
    if item.on_conflict != "rename" or item.dest_resolved:
        return item
    path = item.dest_path
    windows = bool(re.match(r"^(?:[A-Za-z]:|\\)", path))
    split = (max(path.rfind("/"), path.rfind("\\")) if windows else path.rfind("/")) + 1
    folder, name = path[:split], path[split:]
    if not name or name in (".", "..") or (windows and ":" in name) or "\x00" in path:
        raise TransferFailed("invalid_path", "Select a destination filename")
    dot = name.rfind(".")
    stem, extension = (name[:dot], name[dot:]) if 0 < dot < len(name) - 1 else (name, "")
    async with asyncio.timeout(10):
        for index in range(33):
            candidate = path if not index else f"{folder}{stem} ({index}){extension}"
            if len(candidate) > 1024:
                raise TransferFailed("invalid_path", "Choose a shorter destination filename")
            if item.source_device == item.dest_device and candidate == item.source_path:
                continue
            result = await bridge.invoke(
                ctx,
                item.dest_device,
                "files.stat",
                {"path": candidate, "hash": False},
                run_id=item.id,
                timeout_s=5,
            )
            if not result.ok:
                if result.error_code == "not_found":
                    return replace(item, dest_path=candidate, dest_resolved=True)
                if result.error_code in ("timeout", "device_unavailable"):
                    raise DeviceOffline
                code = "forbidden" if result.error_code == "forbidden" else "unavailable"
                raise TransferFailed(code, "Cannot inspect the destination path")
    raise TransferFailed("already_exists", "Choose another filename")


@dataclass(slots=True)
class CopyJob:
    ctx: TenantContext
    item: Transfer
    store: TransferStore
    bridge: TransferBridge
    clock: Clock
    library: LibrarySource | None = None

    async def change(self, request: Change) -> None:
        self.item = await self.store.change(self.ctx, self.item, request, self.clock.now())

    async def guard(self) -> None:
        if await self.store.get(self.ctx, self.item.id) != self.item:
            raise TransferConflict

    async def guard_write(self) -> None:
        await self.guard()
        if self.library is not None:
            await self.library.check()

    async def summary(self, size: int, digest: str | None, offset: int) -> bool:
        if (
            not digest
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or (
                self.item.content_hash
                and (size, digest) != (self.item.size, self.item.content_hash)
            )
        ):
            raise TransferFailed(
                "source_changed", "The source bytes have changed. Start another transfer."
            )
        if self.item.status == "verifying":
            # An ambiguous commit can retry only the same fully staged content.
            if offset != size:
                raise TransferFailed(
                    "commit_uncertain", "The destination could not confirm delivery"
                )
            return False
        reset = offset < self.item.bytes_done
        await self.change(Change("running", size, digest, reset=reset))
        return reset

    def confirmed(self) -> int:
        return self.item.bytes_done

    async def received(self, sha256: str, length: int) -> None:
        await self.change(Change("running", chunk=sha256, length=length))

    async def staged(self, sha256: list[str]) -> None:
        await self.change(Change("running", chunks=tuple(sha256)))

    async def routed(self, route: Route | Literal["via_server"]) -> None:
        if self.item.route != route:
            await self.change(Change("running", route=route))

    async def verify(self) -> None:
        if self.item.status == "running":
            # Reject a withdrawal during the last stage before entering the
            # ambiguous delivery window. The commit invocation checks again.
            if self.library is not None:
                await self.library.check()
            await self.change(Change("verifying"))

    async def _direct(self) -> bool:
        """Both devices can copy between themselves, without the gateway in the path."""
        if self.item.source_device in (None, self.item.dest_device):
            return False
        for key in self.item.devices():
            view = await self.bridge.owned(self.ctx, key)
            if view is None or DIRECT not in view.features:
                return False
        return True

    async def discard(self) -> None:
        if self.item.on_conflict == "rename" and not self.item.dest_resolved:
            return
        with suppress(DeviceOffline, TimeoutError):
            await self.bridge.invoke(
                self.ctx,
                self.item.dest_device,
                "files.write",
                {
                    "path": self.item.dest_path,
                    "mode": "abort",
                    "data": "",
                    "offset": 0,
                    "transfer_id": str(self.item.id),
                },
                run_id=self.item.id,
                timeout_s=10,
            )

    async def reconcile(self) -> None:
        row = self.item
        if row.status != "verifying" or self.clock.now() - row.updated_at < STALE_AFTER:
            raise TransferConflict
        dest = await self.bridge.owned(self.ctx, row.dest_device)
        if not dest:
            raise TransferMissing
        if not dest.online:
            raise DeviceOffline
        reply = await self.bridge.invoke(
            self.ctx,
            row.dest_device,
            "files.stat",
            {"path": row.dest_path, "hash": True},
            run_id=row.id,
            timeout_s=HASH_TIMEOUT_S,
        )
        if (
            reply.ok
            and isinstance(reply.data, dict)
            and reply.data.get("size") == row.size
            and reply.data.get("content_hash") == row.content_hash
        ):
            await self.change(Change("done"))
        else:
            await self.change(Change("failed", error="commit_uncertain"))

    async def run(self) -> None:
        item = self.item
        try:
            try:
                origin = item.source_device or self.library
                if origin is None or (
                    self.library is not None
                    and (self.library.item, self.library.version)
                    != (item.source_item, item.source_version)
                ):
                    raise TransferFailed("source_changed", "The library version is unavailable")
                await require_endpoints(self.bridge, self.ctx, item)
                # Read-only reconciliation after a lost commit reply checks the
                # destination even if the library version has since changed.
                bridge = (
                    self.bridge.with_file_guard(self.guard_write) if self.library else self.bridge
                )
                checked = CheckedBridge(bridge, self.guard)
                selected = await choose_destination(checked, self.ctx, item)
                if selected.dest_resolved and not item.dest_resolved:
                    await self.change(Change("running", destination=selected.dest_path))
                    item = self.item
                result = await copy_file(
                    checked,
                    self.ctx,
                    source=origin,
                    source_path=item.source_path,
                    target=item.dest_device,
                    target_path=item.dest_path,
                    run_id=item.id,
                    overwrite=item.on_conflict == "overwrite",
                    receipts=self,
                    direct=await self._direct(),
                )
                if not result.verified or result.sha256 != self.item.content_hash:
                    raise TransferFailed("corrupt", "The final checksum does not match")
                await self.change(Change("done"))
            except (DeviceOffline, TimeoutError):
                if self.item.status == "verifying":
                    await self.change(Change("failed", error="commit_uncertain"))
                else:
                    await self.change(Change("paused", error="device_offline"))
            except TransferFailed as exc:
                known = {
                    "source_changed",
                    "storage_unavailable",
                    "corrupt",
                    "too_large",
                    "direct_required",
                    "already_exists",
                    "forbidden",
                    "unsupported",
                    "not_found",
                    "not_a_file",
                    "short_write",
                    "commit_uncertain",
                }
                code = exc.code if exc.code in known else "transfer_failed"
                if self.item.status == "verifying" and exc.code not in (
                    "already_exists",
                    "forbidden",
                ):
                    code = "commit_uncertain"
                await self.change(Change("failed", error=code))
                await self.discard()
            except asyncio.CancelledError:
                if self.item.status == "running":
                    await self.change(Change("paused", error="interrupted"))
                raise
        except (TransferConflict, TransferMissing):
            # A client paused/cancelled this generation, or a device was revoked.
            return


class TransferJobs:
    """Local workers; durable revisions in PostgreSQL arbitrate across processes."""

    def __init__(self) -> None:
        self._running: dict[tuple[UUID, UUID], asyncio.Task[None]] = {}

    def start(self, job: CopyJob) -> None:
        key = job.ctx.user_id, job.item.id
        previous = self._running.get(key)

        async def run() -> None:
            if previous is not None:
                await asyncio.gather(previous, return_exceptions=True)
            try:
                await job.run()
            except Exception:
                _LOG.exception("Transfer worker stopped")
                with suppress(Exception):
                    if job.item.status == "running":
                        await job.change(Change("paused", error="interrupted"))
            finally:
                if self._running.get(key) is asyncio.current_task():
                    self._running.pop(key, None)

        if previous is not None and not previous.done():
            previous.cancel()
        self._running[key] = asyncio.create_task(run())

    async def stop(self, job: CopyJob) -> None:
        task = self._running.get((job.ctx.user_id, job.item.id))
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def close(self) -> None:
        pending = list(self._running.values())
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
