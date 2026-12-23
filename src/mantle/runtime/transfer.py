"""Copy device files and folders or a pinned library file through the gateway (F-05, M6-05).

The gateway relays a file in chunks: it reads one chunk from the source and appends it on
the target, holding at most one chunk in memory. Nothing is stored on the server. Each
device still confines the paths to the folders its owner allowed there.

Copies are verified and resumable (M6-05): the source reports its file's SHA-256 before the
first chunk and the target checks its staged copy against it before replacing anything. When
a device drops off or times out, the copy waits up to ``RESUME_WINDOW_S`` and continues from
what the target has already staged, if that still belongs to the same version of the source.
A folder is copied file by file, each with its own transfer id.
"""

import asyncio
import base64
import hashlib
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID, uuid5

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext

from .direct import (
    DIRECT,
    DIRECT_MAX_BYTES,
    DIRECT_MIN_BYTES,
    Copy,
    DirectBroken,
    Route,
    send_direct,
)
from .protocol import DeviceBridge, DeviceOffline, DeviceView, InvokeOutcome, LogSink, ProgressSink

CHUNK = 512 * 1024
MAX_BYTES = 1024 * 1024 * 1024
CHUNK_TIMEOUT_S = 120.0
HASH_TIMEOUT_S = 1100.0
"""Enough for the largest direct copy; below the 20 minutes after which a copy counts as stale."""
HASH_RATE = 60_000_000
RESUME_WINDOW_S = 300.0
MAX_FOLDER_FILES = 2_000
MAX_FOLDER_BYTES = 4 * 1024 * 1024 * 1024
_TRANSIENT = frozenset({"timeout", "device_unavailable"})
FILES_V2 = "files.v2"
"""The device feature that offers files.stat, needed to hash a source or check a target."""

type Progress = Callable[[int, int], Awaitable[None]]
type Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class CheckedBridge:
    bridge: DeviceBridge
    check: Callable[[], Awaitable[None]]

    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        await self.check()
        return await self.bridge.devices(ctx)

    async def invoke(
        self,
        ctx: TenantContext,
        device_id: UUID,
        op: str,
        args: dict[str, JsonValue],
        *,
        run_id: UUID,
        timeout_s: float,
        on_log: LogSink | None = None,
        on_progress: ProgressSink | None = None,
        lease_epoch: int | None = None,
    ) -> InvokeOutcome:
        if args.get("mode") != "abort":
            await self.check()
        return await self.bridge.invoke(
            ctx,
            device_id,
            op,
            args,
            run_id=run_id,
            timeout_s=timeout_s,
            on_log=on_log,
            on_progress=on_progress,
            lease_epoch=lease_epoch,
        )


class Receipts(Protocol):
    async def summary(self, size: int, digest: str | None, offset: int) -> bool:
        """True if the target should discard an unconfirmed prefix."""
        raise NotImplementedError

    def confirmed(self) -> int:
        raise NotImplementedError

    async def received(self, sha256: str, length: int) -> None:
        raise NotImplementedError

    async def staged(self, sha256: list[str]) -> None:
        """Consecutive chunks a direct copy put on the target's disk."""
        raise NotImplementedError

    async def routed(self, route: Route | Literal["via_server"]) -> None:
        raise NotImplementedError

    async def verify(self) -> None:
        raise NotImplementedError


class TransferFailed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class _Interrupted(Exception):
    """A device dropped off or did not answer; the copy may resume."""


@dataclass(frozen=True, slots=True)
class Copied:
    path: str
    bytes: int
    files: int = 1
    sha256: str | None = None
    """The source hash the copy was checked against; ``None`` for folders or unchecked copies."""
    verified: bool = False
    """Every copied file was checked against its source's SHA-256."""
    folder: bool = False


@dataclass(frozen=True, slots=True)
class LibrarySource:
    """A single immutable object, with the owner's live entry checked before delivery."""

    item: UUID
    version: UUID
    size: int
    sha256: str
    read: Callable[[int, int], Awaitable[bytes]]
    check: Callable[[], Awaitable[None]]


async def copy_file(
    bridge: DeviceBridge,
    ctx: TenantContext,
    *,
    source: UUID | LibrarySource,
    source_path: str,
    target: UUID,
    target_path: str,
    run_id: UUID,
    overwrite: bool = False,
    max_bytes: int = MAX_BYTES,
    progress: Progress | None = None,
    source_root: str | None = None,
    target_root: str | None = None,
    transfer_id: UUID | None = None,
    resume_window_s: float = RESUME_WINDOW_S,
    sleep: Sleep = asyncio.sleep,
    hashed_source: bool = True,
    stat_target: bool = True,
    receipts: Receipts | None = None,
    direct: bool = False,
) -> Copied:
    """Raises ``TransferFailed`` (or ``DeviceOffline``) when the copy cannot finish.

    ``hashed_source`` and ``stat_target`` say whether the devices offer ``files.stat``
    (``files.v2``). Without it on the source the copy cannot be checked against a hash; it is
    still resumable, and its size and version come from the first chunk instead.

    ``direct`` says both devices can copy between themselves (m23 §4). The gateway relays only
    what they could not move that way.
    """
    key = str(transfer_id or run_id)
    staged = False
    committing: tuple[int, str | None] | None = None
    deadline: float | None = None
    pause = 1.0
    loop = asyncio.get_running_loop()
    measured: dict[str, Callable[[int], None]] = {}
    direct_strikes = 0

    async def invoke(
        device: UUID, op: str, args: dict[str, JsonValue], timeout_s: float
    ) -> dict[str, JsonValue]:
        if deadline is not None and args.get("mode") != "abort":
            timeout_s = min(timeout_s, deadline - loop.time())
            if timeout_s <= 0:
                raise _Interrupted
        try:
            async with asyncio.timeout(timeout_s):
                result = await bridge.invoke(
                    ctx, device, op, args, run_id=run_id, timeout_s=timeout_s
                )
        except (DeviceOffline, TimeoutError):
            raise _Interrupted from None
        if not result.ok:
            if result.error_code in _TRANSIENT:
                raise _Interrupted
            raise TransferFailed(result.error_code or "failed", result.error or f"{op} failed")
        if not isinstance(result.data, dict):
            raise TransferFailed("invalid_reply", f"The device returned an invalid {op} result")
        if op in ("files.read", "files.write"):
            measured.pop(op, None)
            if result.measured:
                measured[op] = result.measured
        return result.data

    async def write(mode: str, offset: int = 0, **extra: JsonValue) -> dict[str, JsonValue]:
        args: dict[str, JsonValue] = {
            "path": target_path,
            "data": extra.pop("data", ""),
            "mode": mode,
            "offset": offset,
            "allowed_root": target_root,
            "transfer_id": key,
            "overwrite": overwrite,
            **extra,
        }
        timeout_s = 10 if mode == "abort" else CHUNK_TIMEOUT_S
        if mode == "commit":
            # The target rereads the whole copy before it installs it.
            timeout_s = max(timeout_s, min(offset / HASH_RATE, HASH_TIMEOUT_S))
        return await invoke(target, "files.write", args, timeout_s)

    async def summary() -> tuple[int, JsonValue, str | None]:
        if isinstance(source, LibrarySource):
            return source.size, str(source.version), source.sha256
        if not hashed_source:
            first = await invoke(
                source,
                "files.read",
                {"path": source_path, "offset": 0, "length": 0, "allowed_root": source_root},
                CHUNK_TIMEOUT_S,
            )
            size = first.get("size")
            if type(size) is not int or size < 0:
                raise TransferFailed("invalid_reply", "The source returned an invalid file size")
            return size, first.get("version"), None
        info = await invoke(
            source,
            "files.stat",
            {"path": source_path, "hash": True, "allowed_root": source_root},
            HASH_TIMEOUT_S,
        )
        size, digest = info.get("size"), info.get("content_hash")
        if info.get("kind") != "file":
            raise TransferFailed("not_a_file", "The source is not a regular file")
        if type(size) is not int or size < 0 or not isinstance(digest, str):
            raise TransferFailed("invalid_reply", "The source returned an invalid file summary")
        return size, info.get("version"), digest

    async def read_chunk(offset: int, size: int, version: JsonValue) -> tuple[str, bytes, bool]:
        if isinstance(source, LibrarySource):
            count = min(CHUNK, size - offset)
            try:
                async with asyncio.timeout(CHUNK_TIMEOUT_S):
                    raw = await source.read(offset, count)
            except (TimeoutError, OSError):
                raise TransferFailed("storage_unavailable", "Library content unavailable") from None
            if len(raw) != count:
                raise TransferFailed("corrupt", "The library returned a short range")
            return base64.b64encode(raw).decode("ascii"), raw, offset + count == size
        read = await invoke(
            source,
            "files.read",
            {
                "path": source_path,
                "offset": offset,
                "length": CHUNK,
                "allowed_root": source_root,
                "version": version,
            },
            CHUNK_TIMEOUT_S,
        )
        if read.get("offset") != offset:
            raise TransferFailed("invalid_reply", "The source returned an invalid file range")
        if read.get("size") != size or read.get("version", version) != version:
            raise TransferFailed("source_changed", "The source changed during the copy")
        chunk = read.get("data")
        try:
            if not isinstance(chunk, str):
                raise ValueError("Missing data")
            raw = base64.b64decode(chunk, validate=True)
        except ValueError:
            raise TransferFailed("invalid_reply", "The source returned invalid file data") from None
        return chunk, raw, read.get("eof") is True

    async def attempt() -> Copied:
        nonlocal staged, committing, deadline, pause, direct_strikes
        if committing is not None:
            # A lost commit reply is ambiguous. Check the intended bytes before
            # touching a path that may already have been atomically installed.
            sent, expected = committing
            if not stat_target or expected is None:
                raise TransferFailed("state_conflict", "The destination could not confirm delivery")
            try:
                info = await invoke(
                    target,
                    "files.stat",
                    {"path": target_path, "hash": True, "allowed_root": target_root},
                    HASH_TIMEOUT_S,
                )
            except TransferFailed as error:
                if error.code != "not_found":
                    raise
            else:
                if (
                    info.get("kind") == "file"
                    and info.get("size") == sent
                    and info.get("content_hash") == expected
                ):
                    staged = False
                    return Copied(target_path, sent, 1, expected, verified=True)
                raise TransferFailed("state_conflict", "The destination changed during delivery")
            committing = None
        size, version, digest = await summary()
        by_direct = (
            direct
            and (direct_strikes < 2 or size > max_bytes)
            and isinstance(source, UUID)
            and digest is not None
            and isinstance(version, str)
            and size >= DIRECT_MIN_BYTES
        )
        if size > (max(max_bytes, DIRECT_MAX_BYTES) if by_direct and receipts else max_bytes):
            code = (
                "direct_required"
                if direct and receipts and size <= DIRECT_MAX_BYTES
                else "too_large"
            )
            raise TransferFailed(code, f"The file is larger than {max_bytes} bytes")
        offset = 0
        try:
            status = await write("status")
        except TransferFailed as error:
            if error.code not in {"validation_failed", "not_found", "unsupported"}:
                raise
            if overwrite:
                raise TransferFailed(
                    "state_conflict", "Upgrade the destination to verify before replacing files"
                ) from None
            if staged:
                await write("abort")
            status = {}
        if overwrite and digest is None:
            raise TransferFailed("state_conflict", "Upgrade the source before replacing files")
        held = status.get("offset")
        if type(held) is int and held > 0:
            if status.get("source") == version and held <= size:
                offset = held
            else:
                await write("abort")
        if receipts and await receipts.summary(size, digest, offset):
            if offset:
                await write("abort")
            offset = 0
        # A target may have fsynced the last chunk before its reply was lost.
        # Reread only that unconfirmed range, never resend the verified prefix.
        held_bytes = offset
        if receipts:
            offset = receipts.confirmed()
        if direct and held_bytes and (held_bytes > offset or offset % CHUNK) and offset < size:
            # A direct copy may have staged more than it could still report.
            keep = offset - offset % CHUNK
            if receipts is None or keep == offset:
                back = await write("rewind", keep)
                offset = held_bytes = keep
                status = {**status, "chunk_sha256": back.get("chunk_sha256")}
        if by_direct and size - offset >= DIRECT_MIN_BYTES:
            assert isinstance(source, UUID)
            begun = offset

            async def landed(hashes: list[str]) -> None:
                nonlocal offset, deadline, pause, direct_strikes
                if receipts:
                    await receipts.staged(hashes)
                offset = min(size, offset + len(hashes) * CHUNK)
                deadline, pause, direct_strikes = None, 1.0, 0
                if progress is not None:
                    await progress(offset, size)

            async def routed(route: Route) -> None:
                if receipts:
                    await receipts.routed(route)

            common: dict[str, JsonValue] = {"transfer_id": key, "version": version}
            staged = True
            try:
                moved = await send_direct(
                    bridge,
                    ctx,
                    Copy(
                        source,
                        {**common, "path": source_path, "allowed_root": source_root},
                        target,
                        {
                            **common,
                            "path": target_path,
                            "allowed_root": target_root,
                            "overwrite": overwrite,
                        },
                        CHUNK,
                        size,
                        run_id,
                    ),
                    offset=begun,
                    received=landed,
                    on_route=routed,
                )
            except DirectBroken:
                direct_strikes += 1
                raise _Interrupted from None
            if not moved:
                direct_strikes = 2
                if size > max_bytes:
                    raise TransferFailed(
                        "direct_required", "The devices cannot reach each other directly"
                    )
            held_bytes = offset
        if receipts and offset < size:
            await receipts.routed("via_server")
        while offset < size or size == 0:
            chunk, raw, eof = await read_chunk(offset, size, version)
            length = len(raw)
            end = offset + length
            if (
                (receipts and not eof and length != CHUNK)
                or length > CHUNK
                or end > size
                or eof != (end == size)
                or (length == 0 and not eof)
            ):
                raise TransferFailed(
                    "source_changed", "The source did not return the expected file range"
                )
            # Only a decoded, version-matched chunk of the expected range may be counted.
            if meter := measured.pop("files.read", None):
                meter(length)
            if receipts and offset < held_bytes:
                actual = hashlib.sha256(raw).hexdigest()
                if end != held_bytes or status.get("chunk_sha256") != actual:
                    raise TransferFailed("corrupt", "The staged prefix cannot be confirmed")
                await receipts.received(actual, length)
                offset = end
                continue
            staged = True
            source_version: JsonValue = version if isinstance(version, str) else None
            extra: dict[str, JsonValue] = {}
            if receipts:
                extra["chunk_sha256"] = hashlib.sha256(raw).hexdigest()
            written = await write(
                "stage", offset, data=chunk, source_version=source_version, **extra
            )
            if written.get("written") != length:
                raise TransferFailed("short_write", "The target did not accept the entire chunk")
            if receipts:
                chunk_hash = written.get("chunk_sha256")
                if not isinstance(chunk_hash, str) or chunk_hash != extra["chunk_sha256"]:
                    raise TransferFailed("corrupt", "The destination did not verify the chunk")
                if length:
                    if meter := measured.pop("files.write", None):
                        meter(length)
                    await receipts.received(chunk_hash, length)
            offset = end
            # Charge downtime, not healthy streaming, to the reconnect window.
            deadline = None
            pause = 1.0
            if progress is not None:
                await progress(offset, size)
            if eof:
                break
        if receipts:
            await receipts.verify()
        committing = offset, digest
        committed = await (
            write("commit", offset) if digest is None else write("commit", offset, sha256=digest)
        )
        staged = False
        path = str(committed.get("path", target_path))
        if digest is None:
            return Copied(path, offset)
        if committed.get("content_hash") is None:
            if not stat_target:
                return Copied(path, offset)
            # A device from before M6-05 ignores the hash: check the file it wrote instead.
            installed = await invoke(
                target,
                "files.stat",
                {"path": path, "hash": True, "allowed_root": target_root},
                HASH_TIMEOUT_S,
            )
            if installed.get("content_hash") != digest:
                raise TransferFailed("corrupt", "The copy does not match the source")
        elif committed.get("content_hash") != digest:
            raise TransferFailed("corrupt", "The copy does not match the source")
        return Copied(path, offset, 1, digest, verified=True)

    try:
        while True:
            try:
                return await attempt()
            except _Interrupted:
                if deadline is None:
                    deadline = loop.time() + resume_window_s
                if loop.time() + pause > deadline:
                    raise DeviceOffline from None
                await sleep(pause)
                pause = min(pause * 2, 15.0)
    finally:
        if staged and receipts is None:
            with suppress(_Interrupted, TransferFailed):
                await write("abort")


async def copy_path(
    bridge: DeviceBridge,
    ctx: TenantContext,
    *,
    source: UUID,
    source_path: str,
    target: UUID,
    target_path: str,
    run_id: UUID,
    overwrite: bool = False,
    source_root: str | None = None,
    target_root: str | None = None,
    max_files: int = MAX_FOLDER_FILES,
    max_folder_bytes: int = MAX_FOLDER_BYTES,
    resume_window_s: float = RESUME_WINDOW_S,
    sleep: Sleep = asyncio.sleep,
) -> Copied:
    """Copy a file, or every file under a folder, keeping relative paths."""
    features = {view.id: view.features for view in await bridge.devices(ctx)}
    direct = source != target and all(
        DIRECT in features.get(device, frozenset()) for device in (source, target)
    )
    hashed_source = FILES_V2 in features.get(source, frozenset())
    stat_target = FILES_V2 in features.get(target, frozenset())
    if not hashed_source:
        # Without files.stat a folder cannot be recognised; copy the path as one file.
        return await copy_file(
            bridge,
            ctx,
            source=source,
            source_path=source_path,
            target=target,
            target_path=target_path,
            run_id=run_id,
            overwrite=overwrite,
            source_root=source_root,
            target_root=target_root,
            resume_window_s=resume_window_s,
            sleep=sleep,
            hashed_source=False,
            stat_target=stat_target,
        )
    found = await bridge.invoke(
        ctx,
        source,
        "files.stat",
        {"path": source_path, "allowed_root": source_root},
        run_id=run_id,
        timeout_s=CHUNK_TIMEOUT_S,
    )
    if not found.ok or not isinstance(found.data, dict):
        raise TransferFailed(found.error_code or "failed", found.error or "The source is missing")
    if found.data.get("kind") != "dir":
        return await copy_file(
            bridge,
            ctx,
            source=source,
            source_path=source_path,
            target=target,
            target_path=target_path,
            run_id=run_id,
            overwrite=overwrite,
            source_root=source_root,
            target_root=target_root,
            resume_window_s=resume_window_s,
            sleep=sleep,
            stat_target=stat_target,
            direct=direct,
        )
    # Only the device could prove two roots disjoint across aliases and links.
    if source == target:
        raise TransferFailed("state_conflict", "Folder transfers require two distinct devices")
    files = await _walk(bridge, ctx, source, source_path, source_root, run_id, max_files)
    total = sum(size for _, size in files)
    if total > max_folder_bytes:
        raise TransferFailed("too_large", f"The folder holds more than {max_folder_bytes} bytes")
    copied, verified = 0, True
    for relative, _ in files:
        done = await copy_file(
            bridge,
            ctx,
            source=source,
            source_path=f"{source_path.rstrip('/')}/{relative}",
            target=target,
            target_path=f"{target_path.rstrip('/')}/{relative}",
            max_bytes=min(MAX_BYTES, max_folder_bytes - copied),
            run_id=run_id,
            overwrite=overwrite,
            source_root=source_root,
            target_root=target_root,
            transfer_id=uuid5(run_id, relative),
            resume_window_s=resume_window_s,
            sleep=sleep,
            stat_target=stat_target,
            direct=direct,
        )
        copied += done.bytes
        verified = verified and done.verified
    return Copied(target_path, copied, len(files), verified=verified, folder=True)


async def _walk(
    bridge: DeviceBridge,
    ctx: TenantContext,
    device: UUID,
    root: str,
    allowed_root: str | None,
    run_id: UUID,
    max_files: int,
) -> list[tuple[str, int]]:
    """Every regular file under ``root`` as (relative path, size), breadth first."""
    found: list[tuple[str, int]] = []
    pending = [""]
    seen: set[str] = set()
    while pending:
        folder = pending.pop(0)
        cursor: str | None = None
        cursors: set[str] = set()
        while True:
            args: dict[str, JsonValue] = {
                "path": f"{root.rstrip('/')}/{folder}" if folder else root,
                "allowed_root": allowed_root,
                "cursor": cursor,
            }
            listed = await bridge.invoke(
                ctx, device, "files.list", args, run_id=run_id, timeout_s=CHUNK_TIMEOUT_S
            )
            if not listed.ok or not isinstance(listed.data, dict):
                raise TransferFailed(
                    listed.error_code or "failed", listed.error or "The folder could not be listed"
                )
            entries = listed.data.get("entries")
            if not isinstance(entries, list):
                raise TransferFailed("invalid_reply", "Invalid directory listing")
            for entry in entries:
                if (
                    not isinstance(entry, dict)
                    or not isinstance(name := entry.get("name"), str)
                    or not name
                    or name in (".", "..")
                    or name.endswith((" ", "."))
                    or any(c in name for c in "/\\:\x00")
                ):
                    raise TransferFailed("invalid_reply", "Invalid directory entry")
                relative = f"{folder}/{name}" if folder else name
                if (
                    len(relative) > 1024
                    or relative.casefold() in seen
                    or len(seen) >= MAX_FOLDER_FILES * 4
                ):
                    raise TransferFailed("invalid_reply", "Unsafe or ambiguous directory listing")
                seen.add(relative.casefold())
                if entry.get("kind") == "dir":
                    pending.append(relative)
                elif entry.get("kind") == "file" and type(size := entry.get("size")) is int:
                    if not 0 <= size <= MAX_BYTES:
                        raise TransferFailed("too_large", "Invalid file size")
                    found.append((relative, size))
                    if len(found) > max_files:
                        raise TransferFailed(
                            "too_large", f"The folder holds more than {max_files} files"
                        )
            next_cursor = listed.data.get("next_cursor")
            if not isinstance(next_cursor, str):
                break
            if not next_cursor or next_cursor in cursors or len(cursors) >= MAX_FOLDER_FILES * 4:
                raise TransferFailed("invalid_reply", "Invalid directory cursor")
            cursors.add(next_cursor)
            cursor = next_cursor
    return found
