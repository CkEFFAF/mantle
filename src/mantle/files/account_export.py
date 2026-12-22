"""Write everything a person owns into one zip while it downloads.

Rows go to a temporary file first, so no database transaction waits for a slow download.
Stored files are then copied straight from object storage. Nothing stays on the server.
"""

import json
from asyncio import to_thread
from collections.abc import AsyncIterator
from io import RawIOBase
from pathlib import PurePosixPath
from tempfile import TemporaryFile
from typing import IO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.account_export_protocol import EXPORTED, AccountExportStore
from mantle.substrate.library_protocol import LibraryError

from .objects import BlobStore

_CHUNK = 1 << 20
_README = """Mantle 数据导出

data/   每个文件是一类数据，一行一条 JSON（JSONL）。
files/  资料库里的文件（当前版本），按原来的文件夹存放。
manifest.json  导出时间、每类数据的条数，以及没能读出的文件。

不包含密码、API 密钥、连接器令牌和设备证书。回收站里的文件不在 files/ 中。
"""


class _Pipe(RawIOBase):
    """A write-only sink: zipfile appends, the response takes what has gathered."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def writable(self) -> bool:
        return True

    def write(self, data: object) -> int:
        block = bytes(data)  # type: ignore[call-overload]
        self._parts.append(block)
        return len(block)

    def take(self) -> bytes:
        block = b"".join(self._parts)
        self._parts.clear()
        return block


def _unique(path: str, taken: set[str]) -> str:
    name, n = path, 1
    while name.casefold() in taken:
        n += 1
        parts = PurePosixPath(path)
        name = str(parts.with_name(f"{parts.stem} ({n}){parts.suffix}"))
    taken.add(name.casefold())
    return name


class AccountExport:
    def __init__(self, store: AccountExportStore, objects: BlobStore, clock: Clock) -> None:
        self._store = store
        self._objects = objects
        self._clock = clock

    async def stream(self, ctx: TenantContext) -> AsyncIterator[bytes]:
        started = self._clock.now()
        stamp = started.timetuple()[:6]
        counts: dict[str, int] = {}
        missing: list[str] = []
        pipe = _Pipe()

        def info(name: str, method: int) -> ZipInfo:
            entry = ZipInfo(name, stamp)
            entry.compress_type = method
            entry.external_attr = 0o600 << 16
            return entry

        with ZipFile(pipe, "w") as archive, TemporaryFile() as spool:
            archive.writestr(info("README.txt", ZIP_DEFLATED), _README)
            for folder, tables in EXPORTED.items():
                for table in tables.split():
                    counts[table] = await self._rows(
                        ctx, table, archive, info(f"data/{folder}/{table}.jsonl", ZIP_DEFLATED)
                    )
                    await to_thread(spool.write, pipe.take())
            files = await self._store.files(ctx)
            await to_thread(spool.seek, 0)
            while block := await to_thread(spool.read, _CHUNK):
                yield block
            taken: set[str] = set()
            for file in files:
                name = _unique("files/" + file.path, taken)
                try:
                    source = await self._objects.open(ctx.user_id, file.sha256, 0, file.size)
                except (LibraryError, OSError):
                    missing.append(name)
                    continue
                with archive.open(info(name, ZIP_STORED), "w", force_zip64=True) as entry:
                    async for chunk in source:
                        await to_thread(entry.write, chunk)
                        yield pipe.take()
            manifest = {
                "format": "mantle-account-export",
                "version": 1,
                "exported_at": started.isoformat(),
                "rows": {name: count for name, count in counts.items() if count},
                "files": len(files) - len(missing),
                "unreadable_files": missing,
            }
            archive.writestr(
                info("manifest.json", ZIP_DEFLATED),
                json.dumps(manifest, ensure_ascii=False, indent=2),
            )
        yield pipe.take()

    async def _rows(self, ctx: TenantContext, table: str, archive: ZipFile, entry: ZipInfo) -> int:
        """Empty tables leave no entry, so the archive lists only what exists."""
        count = 0
        out: IO[bytes] | None = None
        try:
            async for page in self._store.rows(ctx, table):
                out = out or archive.open(entry, "w", force_zip64=True)
                await to_thread(out.write, ("\n".join(page) + "\n").encode())
                count += len(page)
        finally:
            if out is not None:
                out.close()
        return count
