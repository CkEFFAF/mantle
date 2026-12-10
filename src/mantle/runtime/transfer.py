"""Copy a file from one of the owner's devices to another through the gateway (focus F-05).

The gateway relays the file in chunks: it reads one chunk from the source and appends it on
the target, holding at most one chunk in memory. Nothing is stored on the server. Each
device still confines the paths to the folders its owner allowed there.
"""

import base64
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext

from .protocol import DeviceBridge, DeviceOffline

CHUNK = 512 * 1024
MAX_BYTES = 1024 * 1024 * 1024
CHUNK_TIMEOUT_S = 120.0

type Progress = Callable[[int, int], Awaitable[None]]


class TransferFailed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class Copied:
    path: str
    bytes: int


async def copy_file(
    bridge: DeviceBridge,
    ctx: TenantContext,
    *,
    source: UUID,
    source_path: str,
    target: UUID,
    target_path: str,
    run_id: UUID,
    overwrite: bool = False,
    max_bytes: int = MAX_BYTES,
    progress: Progress | None = None,
    source_root: str | None = None,
    target_root: str | None = None,
) -> Copied:
    """Raises ``TransferFailed`` (or ``DeviceOffline``) when the copy cannot finish."""
    offset = 0
    size: int | None = None
    version: JsonValue = None
    staged = False

    async def write(mode: str, data: str = "") -> dict[str, JsonValue]:
        result = await bridge.invoke(
            ctx,
            target,
            "files.write",
            {
                "path": target_path,
                "data": data,
                "mode": mode,
                "offset": offset,
                "allowed_root": target_root,
                "transfer_id": str(run_id),
                "overwrite": overwrite,
            },
            run_id=run_id,
            timeout_s=10 if mode == "abort" else CHUNK_TIMEOUT_S,
        )
        if not result.ok:
            raise TransferFailed(result.error_code or "failed", result.error or "The write failed")
        if not isinstance(result.data, dict):
            raise TransferFailed("invalid_reply", "The target returned an invalid write result")
        return result.data

    try:
        while True:
            read = await bridge.invoke(
                ctx,
                source,
                "files.read",
                {
                    "path": source_path,
                    "offset": offset,
                    "length": CHUNK,
                    "allowed_root": source_root,
                },
                run_id=run_id,
                timeout_s=CHUNK_TIMEOUT_S,
            )
            if not read.ok:
                raise TransferFailed(read.error_code or "failed", read.error or "The read failed")
            if not isinstance(read.data, dict) or read.data.get("offset") != offset:
                raise TransferFailed("invalid_reply", "The source returned an invalid file range")
            data = read.data
            total = data.get("size")
            if type(total) is not int or total < 0:
                raise TransferFailed("invalid_reply", "The source returned an invalid file size")
            if total > max_bytes:
                raise TransferFailed("too_large", f"The file is larger than {max_bytes} bytes")
            if size is None:
                size, version = total, data.get("version")
            elif total != size or version != data.get("version"):
                raise TransferFailed("source_changed", "The source changed during the copy")
            chunk = data.get("data")
            try:
                if not isinstance(chunk, str):
                    raise ValueError("Missing data")
                length = len(base64.b64decode(chunk, validate=True))
            except ValueError:
                raise TransferFailed(
                    "invalid_reply", "The source returned invalid file data"
                ) from None
            end = offset + length
            eof = data.get("eof") is True
            if length > CHUNK or end > size or eof != (end == size) or (length == 0 and not eof):
                raise TransferFailed(
                    "source_changed", "The source did not return the expected file range"
                )
            staged = True
            written = await write("stage", chunk)
            if written.get("written") != length:
                raise TransferFailed("short_write", "The target did not accept the entire chunk")
            offset = end
            if progress is not None:
                await progress(offset, size)
            if eof:
                committed = await write("commit")
                staged = False
                return Copied(str(committed.get("path", target_path)), offset)
    finally:
        if staged:
            with suppress(DeviceOffline, TransferFailed):
                await write("abort")
