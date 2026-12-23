"""Versioned Office files. Every final write takes the same lock as library uploads."""

from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.substrate.library_protocol import (
    Conflict,
    Invalid,
    LibraryUnit,
    Missing,
    OfficeHandle,
    OfficeLock,
    QuotaExceeded,
)

from .documents import Documents
from .office_access import Access
from .office_locks import Action, LockConflict, active, require_write, transition
from .office_metadata import MAX_FILE, OfficeFile, snapshot
from .service import Library, _live


class Office:
    def __init__(self, lib: Library, access: Access) -> None:
        self.lib = lib
        self.access = access

    async def open(self, version: UUID, expires: datetime) -> OfficeFile:
        file = await snapshot(self.lib, self.access, "read")
        if version != file.item.current_version_id:
            raise Conflict
        async with self.lib.store.transaction(self.lib.ctx, write=True) as tx:
            file.check(await _live(tx, self.access.file))
            await tx.save_office_handle(
                OfficeHandle(self.access.launch, self.access.file, version, expires),
                self.lib.clock.now(),
            )
        return file

    async def _handle(self, tx: LibraryUnit, file: OfficeFile) -> OfficeHandle:
        handle = await tx.office_handle(self.access.launch)
        if (
            self.access.user != self.lib.user
            or handle.item_id != self.access.file
            or self.access != file.access
            or handle.expires_at <= self.lib.clock.now()
        ):
            raise Missing
        file.check(await _live(tx, self.access.file))
        return handle

    async def read(self) -> OfficeFile:
        file = await snapshot(self.lib, self.access, "read")
        async with self.lib.store.transaction(self.lib.ctx) as tx:
            await self._handle(tx, file)
        return file

    async def contents(self, file: OfficeFile) -> AsyncIterator[bytes]:
        async with self.lib.store.transaction(self.lib.ctx) as tx:
            handle = await self._handle(tx, file)
        data = await self.lib.stream(file.blob, 0, file.blob.size)

        async def deliver() -> AsyncIterator[bytes]:
            sent = 0
            async for part in data:
                sent += len(part)
                yield part
            # A failed or interrupted download must not authorize overwriting a new version.
            if sent != file.blob.size or handle.version_id == file.item.current_version_id:
                return
            with suppress(Conflict, Missing):
                async with self.lib.store.transaction(self.lib.ctx, write=True) as tx:
                    current = await self._handle(tx, file)
                    if current == handle:
                        assert file.item.current_version_id
                        await tx.save_office_handle(
                            replace(current, version_id=file.item.current_version_id),
                            self.lib.clock.now(),
                        )

        return deliver()

    async def lock(
        self, action: Action, value: str | None, old: str | None = None, seconds: int = 1800
    ) -> OfficeLock | None:
        file = await snapshot(self.lib, self.access, "write")
        async with self.lib.store.transaction(self.lib.ctx, write=True) as tx:
            handle = await self._handle(tx, file)
            now = self.lib.clock.now()
            existing = await tx.office_lock(self.access.file)
            if action == "LOCK" and handle.version_id != file.item.current_version_id:
                raise LockConflict(active(existing, now))
            result = transition(existing, now, action, value, old=old, seconds=seconds)
            if action != "GET_LOCK":
                await tx.set_office_lock(self.access.file, result)
            return result

    async def _writable(self, tx: LibraryUnit, file: OfficeFile, lock: str | None) -> OfficeHandle:
        if not self.access.write:
            raise Missing
        handle = await self._handle(tx, file)
        existing = await tx.office_lock(self.access.file)
        now = self.lib.clock.now()
        require_write(existing, now, lock, size=file.blob.size)
        if handle.version_id != file.item.current_version_id:
            raise LockConflict(active(existing, now))
        return handle

    async def prepare(self, lock: str | None) -> OfficeFile:
        file = await snapshot(self.lib, self.access, "write")
        async with self.lib.store.transaction(self.lib.ctx) as tx:
            await self._writable(tx, file, lock)
        return file

    async def stage(self, data: bytes) -> str:
        # Only support zipped OOXML and OpenDocument. Never unpack a document in the gateway.
        if not data.startswith(b"PK\x03\x04"):
            raise Invalid
        if len(data) > MAX_FILE:
            raise QuotaExceeded
        return await Documents(self.lib).stage(data)

    async def publish(self, file: OfficeFile, lock: str | None, digest: str) -> UUID:
        async with self.lib.store.transaction(self.lib.ctx, write=True) as tx:
            handle = await self._writable(tx, file, lock)
            if file.blob.sha256 == digest:
                return handle.version_id
            now = self.lib.clock.now()
            blob = await tx.blob(digest)
            if not blob or blob.size > MAX_FILE or blob.media_type != "application/zip":
                raise Conflict
            if not blob.refcount and await self.lib.full(tx, (await tx.usage(now))[0] + blob.size):
                raise QuotaExceeded
            updated = await self.lib._revision(
                tx,
                replace(file.item, version=file.item.version + 1, updated_at=now),
                blob,
                "",
                office=True,
            )
            assert updated.current_version_id
            await tx.save_office_handle(replace(handle, version_id=updated.current_version_id), now)
            return updated.current_version_id
