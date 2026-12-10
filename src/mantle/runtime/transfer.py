"""Copy a file from one of the owner's devices to another through the gateway (focus F-05).

The gateway relays the file in chunks: it reads one chunk from the source and appends it on
the target, holding at most one chunk in memory. Nothing is stored on the server. Each
device still confines the paths to the folders its owner allowed there.
"""

import base64
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext

if TYPE_CHECKING:
    from .devices import DeviceBridge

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
    bridge: "DeviceBridge",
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
) -> Copied:
    """Raises ``TransferFailed`` (or ``DeviceOffline``) when the copy cannot finish."""
    offset = 0
    size: int | None = None
    written_path = target_path
    while True:
        read = await bridge.invoke(
            ctx,
            source,
            "files.read",
            {"path": source_path, "offset": offset, "length": CHUNK},
            run_id=run_id,
            timeout_s=CHUNK_TIMEOUT_S,
        )
        if not read.ok:
            raise TransferFailed(read.error_code or "failed", read.error or "The read failed")
        data = cast(dict[str, JsonValue], read.data)
        if size is None:
            size = int(cast(int, data.get("size", 0)))
            if size > max_bytes:
                raise TransferFailed("too_large", f"The file is larger than {max_bytes} bytes")
        chunk = str(data.get("data", ""))
        length = len(base64.b64decode(chunk, validate=True))
        if offset == 0 or length:
            mode = ("overwrite" if overwrite else "create") if offset == 0 else "append"
            wrote = await bridge.invoke(
                ctx,
                target,
                "files.write",
                {"path": target_path, "data": chunk, "mode": mode},
                run_id=run_id,
                timeout_s=CHUNK_TIMEOUT_S,
            )
            if not wrote.ok:
                raise TransferFailed(
                    wrote.error_code or "failed", wrote.error or "The write failed"
                )
            reply = cast(dict[str, JsonValue], wrote.data)
            written_path = str(reply.get("path", target_path))
        offset += length
        if progress is not None:
            await progress(offset, size)
        if data.get("eof") or length == 0:
            return Copied(written_path, offset)
