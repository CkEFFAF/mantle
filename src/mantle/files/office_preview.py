"""On-demand, immutable previews. Only a worker talks to the isolated converter."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import httpx2

from mantle.substrate.jobs_protocol import JobDraft
from mantle.substrate.library_protocol import (
    CONVERT,
    Blob,
    Invalid,
    LibraryError,
    LibraryUnit,
    Missing,
    OfficePreview,
    QuotaExceeded,
)

from .documents import Documents
from .office_discovery import FORMATS
from .office_metadata import MAX_FILE
from .service import Library, _live

_TIMEOUT = timedelta(minutes=10)
_CONVERTER = "http://office-preview:3000/forms/libreoffice/convert"
type Converter = Callable[[bytes, str], Awaitable[bytes]]


async def pdf(data: bytes, extension: str) -> bytes:
    if extension not in FORMATS:
        raise Invalid
    async with (
        asyncio.timeout(90),
        httpx2.AsyncClient(timeout=80, trust_env=False, follow_redirects=False) as client,
        client.stream(
            "POST",
            _CONVERTER,
            files={"files": ("source." + extension, data, "application/octet-stream")},
            data={"exportFormFields": "false"},
            headers={"Accept-Encoding": "identity"},
        ) as response,
    ):
        if (
            response.status_code != 200
            or response.headers.get("content-type", "").split(";")[0] != "application/pdf"
        ):
            raise Invalid
        output = bytearray()
        async for chunk in response.aiter_raw():
            if len(output) + len(chunk) > MAX_FILE:
                raise QuotaExceeded
            output.extend(chunk)
        return bytes(output)


async def _source(tx: LibraryUnit, key: UUID, version: UUID) -> tuple[Blob, str]:
    item = await _live(tx, key)
    name, _, ext = item.name.rpartition(".")
    if (
        not name
        or ext.lower() not in FORMATS
        or item.kind != "file"
        or item.provenance.get("ref") == f"document:{key}"
    ):
        raise Missing
    row = await tx.version(key, version)
    blob = await tx.blob(row.blob_sha256)
    if not blob or not blob.refcount or blob.media_type != "application/zip":
        raise Invalid
    if blob.size > MAX_FILE:
        raise QuotaExceeded
    return blob, ext.lower()


def _expired(lib: Library, row: OfficePreview) -> bool:
    return row.state == "pending" and row.updated_at + _TIMEOUT <= lib.clock.now()


async def request_preview(
    lib: Library, key: UUID, version: UUID, *, retry: bool = False
) -> OfficePreview:
    async with lib.store.transaction(lib.ctx, write=True) as tx:
        await _source(tx, key, version)
        old = await tx.office_preview(key, version)
        if old and not (retry and (old.state == "failed" or _expired(lib, old))):
            return replace(old, state="failed") if _expired(lib, old) else old
        now = lib.clock.now()
        row = OfficePreview(key, version, lib.ids(), "pending", now)
        await tx.save_office_preview(row)
        await tx.enqueue(
            JobDraft(
                "background",
                CONVERT,
                now,
                f"{CONVERT}:{lib.user}:{row.attempt}",
                lib.user,
                {"item": str(key), "version": str(version), "attempt": str(row.attempt)},
                max_attempts=3,
            ),
            now,
        )
        return row


async def get_preview(lib: Library, key: UUID, version: UUID) -> tuple[OfficePreview, Blob | None]:
    async with lib.store.transaction(lib.ctx) as tx:
        await _source(tx, key, version)
        row = await tx.office_preview(key, version)
        if not row:
            raise Missing
        if _expired(lib, row):
            return replace(row, state="failed"), None
        if not row.pdf_sha:
            return row, None
        blob = await tx.blob(row.pdf_sha)
        if not blob or not blob.refcount or blob.media_type != "application/pdf":
            raise Missing
        return row, blob


async def convert(
    lib: Library, key: UUID, version: UUID, attempt: UUID, converter: Converter = pdf
) -> None:
    async with lib.store.transaction(lib.ctx) as tx:
        row = await tx.office_preview(key, version)
        if not row or row.attempt != attempt or row.state != "pending":
            return
    try:
        async with lib.store.transaction(lib.ctx) as tx:
            source, ext = await _source(tx, key, version)
        content = await lib.stream(source, 0, source.size)
        data = b"".join([part async for part in content])
        if len(data) != source.size:
            raise Invalid
        result = await converter(data, ext)
        if not result.startswith(b"%PDF-") or len(result) > MAX_FILE:
            raise Invalid
        digest = await Documents(lib).stage(result)
        async with lib.store.transaction(lib.ctx, write=True) as tx:
            if await tx.office_preview(key, version) != row:
                return
            _, current_ext = await _source(tx, key, version)
            now = lib.clock.now()
            blob = await tx.blob(digest)
            if not blob or current_ext != ext or blob.media_type != "application/pdf":
                raise Invalid
            if not blob.refcount and await lib.full(tx, (await tx.usage(now))[0] + blob.size):
                raise QuotaExceeded
            await tx.save_office_preview(
                replace(row, state="ready", pdf_sha=digest, updated_at=now)
            )
    except (LibraryError, httpx2.HTTPError, TimeoutError):
        async with lib.store.transaction(lib.ctx, write=True) as tx:
            if await tx.office_preview(key, version) == row:
                await tx.save_office_preview(
                    replace(row, state="failed", updated_at=lib.clock.now())
                )
