"""Library rules shared by the gateway, workers and storage contract tests."""

import asyncio
import hashlib
import re
import unicodedata
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.jobs_protocol import JobDraft
from mantle.substrate.library_protocol import (
    EXTRACT,
    GC,
    PREVIEW,
    PURGE,
    Blob,
    CatalogFile,
    Conflict,
    FileFilter,
    FileVersion,
    Invalid,
    Item,
    LibraryStore,
    LibraryUnit,
    Missing,
    QuotaExceeded,
    StorageUnavailable,
    Upload,
)
from mantle.substrate.protocol import Owner, UnitOfWork
from mantle.substrate.workspaces_protocol import WorkspaceStore

from .objects import BlobStore, Staging, object_key

DAY = timedelta(days=1)
TRASH = timedelta(days=30)


def _part_hash(chunks: tuple[bytes, ...]) -> str:
    sha = hashlib.sha256()
    for chunk in chunks:
        sha.update(chunk)
    return sha.hexdigest()


def filename(name: str) -> str:
    value = unicodedata.normalize("NFC", name)
    if (
        not value
        or value in (".", "..")
        or value.strip() != value
        or not value.isprintable()
        or len(value.encode()) > 255
        or "/" in value
        or "\\" in value
    ):
        raise Invalid
    return value


def tags_for(tags: tuple[str, ...]) -> tuple[str, ...]:
    if len(tags) > 32 or any(
        not tag.strip() or len(tag) > 64 or not tag.isprintable() for tag in tags
    ):
        raise Invalid
    return tuple(dict.fromkeys(tag.strip() for tag in tags))


def link_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        valid = parts.port is None or parts.port > 0
    except ValueError:
        raise Invalid from None
    if (
        not valid
        or parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or "\\" in url
        or len(url) > 2048
        or not url.isprintable()
        or any(c.isspace() for c in url)
    ):
        raise Invalid
    return url


def byte_range(value: str | None, total: int) -> tuple[int, int]:
    """Return (offset, byte count) for a single range, including open ends and suffixes."""
    if value is None:
        return 0, total
    match = re.fullmatch(r"bytes=([0-9]{0,19})-([0-9]{0,19})", value)
    if not match or not any(match.groups()) or not total:
        raise Invalid
    first, last = match.groups()
    offset = int(first) if first else max(0, total - int(last))
    end = min(total - 1, int(last)) if first and last else total - 1
    if offset > end:
        raise Invalid
    return offset, end - offset + 1


async def _parent(
    tx: LibraryUnit, scope: str, parent: UUID | None, key: UUID | None = None
) -> None:
    seen: set[UUID] = set()
    while parent:
        if parent == key or parent in seen:
            raise Invalid
        seen.add(parent)
        folder = await tx.item(parent)
        if folder.scope_id != scope or folder.deleted_at or folder.kind != "folder":
            raise Missing
        if key is None:
            return
        parent = folder.parent_id


async def _live(tx: LibraryUnit, key: UUID) -> Item:
    row = await tx.item(key)
    if row.deleted_at:
        raise Missing
    await tx.scope(row.scope_id)
    return row


@dataclass(frozen=True, slots=True)
class LibraryOverview:
    workspace_id: UUID | None
    source: FileFilter
    files: int
    attachments: int
    size: int
    stored: int | None
    quota: int | None
    items: list[CatalogFile]
    next_cursor: UUID | None


class Library:
    def __init__(
        self,
        store: LibraryStore,
        objects: BlobStore,
        staging: Staging,
        ctx: TenantContext,
        clock: Clock,
        ids: IdSource,
        quota: int,
        via: Literal["session", "pat"] = "session",
    ) -> None:
        self.store = store
        self.objects = objects
        self.staging = staging
        self.ctx = ctx
        self.user = ctx.user_id
        self.clock = clock
        self.ids = ids
        self.quota = quota
        self.via = via

    async def limit(self, tx: LibraryUnit) -> int:
        """The server's allowance, or what the owner's devices can hold when that is more."""
        return max(self.quota, await tx.capacity())

    async def full(self, tx: LibraryUnit, size: int) -> bool:
        """Whether this much is too much. The devices matter only past the server's allowance."""
        return size > self.quota and size > await tx.capacity()

    async def _schedule(self, tx: LibraryUnit, kind: str, after: datetime) -> None:
        # One job per owner and due day. No unscoped tenant directory or global sweep.
        when = (after.astimezone(UTC) + DAY).replace(hour=0, minute=0, second=0, microsecond=0)
        key = f"{kind}:{self.user}:{when.date()}"
        await tx.enqueue(JobDraft("background", kind, when, key, self.user), self.clock.now())

    async def _save(self, tx: LibraryUnit, row: Item, *, restored: bool = False) -> Item:
        action = "deleted" if row.deleted_at else "created" if row.version == 1 else "updated"
        payload: JsonObject = {
            "user_id": str(self.user),
            "item_id": str(row.id),
            "version": row.version,
        }
        if restored:
            payload["restored"] = True
        event = EventDraft(
            Owner.user(self.user),
            EventActor("user", self.user, self.via),
            f"library.item_{action}",
            payload,
            scope_id=row.scope_id,
            trust="untrusted",
            provenance=row.provenance,
        )
        await tx.save(row, event)
        if row.deleted_at:
            await self._schedule(tx, PURGE, row.deleted_at + TRASH)
        return row

    async def overview(
        self,
        workspaces: WorkspaceStore,
        workspace_id: UUID | None,
        source: FileFilter,
        after: UUID | None,
        limit: int,
        search: str = "",
    ) -> LibraryOverview:
        """Personal active files. Workspace views never include global storage totals."""
        if self.via != "session" or not 1 <= limit <= 100 or len(search) > 200 or "\0" in search:
            raise Invalid
        root = f"user:{self.user}"
        if workspace_id is not None:
            rows = await workspaces.list_workspaces(self.ctx)
            space = next((w for w in rows if w.id == workspace_id), None)
            if not space or space.scope_id != f"{root}/domain:{space.key}":
                raise Missing
            root = space.scope_id
        async with self.store.transaction(self.ctx) as tx:
            page = await tx.catalog(root, source, after, limit + 1, search.strip())
            quota = await self.limit(tx) if workspace_id is None else None
            stored = (await tx.usage(self.clock.now()))[0] if workspace_id is None else None
        return LibraryOverview(
            workspace_id,
            source,
            page.files,
            page.attachments,
            page.size,
            stored,
            quota,
            page.items[:limit],
            page.items[limit - 1].id if len(page.items) > limit else None,
        )

    async def list_items(
        self,
        scope: str,
        parent: UUID | None = None,
        *,
        trash: bool = False,
        after: UUID | None = None,
        limit: int = 100,
        search: str = "",
    ) -> list[Item]:
        if not 1 <= limit <= 1001 or len(search) > 500 or "\0" in search or (trash and parent):
            raise Invalid
        async with self.store.transaction(self.ctx) as tx:
            await tx.scope(scope)
            await _parent(tx, scope, parent)
            return await tx.items(scope, parent, trash, after, limit, search.strip())

    async def get(self, key: UUID, *, include_trash: bool = False) -> Item:
        async with self.store.transaction(self.ctx) as tx:
            row = await tx.item(key)
            await tx.scope(row.scope_id)
            if row.deleted_at and not include_trash:
                raise Missing
            return row

    async def create(
        self,
        scope: str,
        name: str,
        *,
        parent: UUID | None = None,
        url: str | None = None,
        tags: tuple[str, ...] = (),
        work: UnitOfWork | None = None,
    ) -> Item:
        async with self.store.transaction(self.ctx, write=True, work=work) as tx:
            await tx.scope(scope)
            await _parent(tx, scope, parent)
            now = self.clock.now()
            key = self.ids()
            return await self._save(
                tx,
                Item(
                    id=key,
                    scope_id=scope,
                    parent_id=parent,
                    name=filename(name),
                    kind="link" if url is not None else "folder",
                    url=link_url(url) if url is not None else None,
                    tags=tags_for(tags),
                    created_at=now,
                    updated_at=now,
                    provenance=origin("file", f"library:{key}"),
                ),
            )

    async def change(
        self,
        key: UUID,
        expected: int,
        *,
        action: Literal["update", "delete", "restore"] = "update",
        name: str | None = None,
        parent: UUID | None = None,
        move: bool = False,
        tags: tuple[str, ...] | None = None,
        work: UnitOfWork | None = None,
    ) -> Item:
        async with self.store.transaction(self.ctx, write=True, work=work) as tx:
            row = await tx.item(key)
            await tx.scope(row.scope_id)
            restoring = action == "restore"
            if bool(row.deleted_at) != restoring or (restoring and row.trash_root != key):
                raise Missing
            if row.version != expected:
                raise Conflict
            now = self.clock.now()
            if await tx.office_locked(row.id, now):
                raise Conflict
            if restoring and row.deleted_at and row.deleted_at + TRASH <= now:
                raise Missing
            dest = parent if move else row.parent_id
            await _parent(tx, row.scope_id, dest, row.id)
            return await self._save(
                tx,
                replace(
                    row,
                    name=filename(name) if name is not None else row.name,
                    tags=tags_for(tags) if tags is not None else row.tags,
                    parent_id=dest,
                    deleted_at=now if action == "delete" else None,
                    trash_root=key if action == "delete" else None,
                    version=row.version + 1,
                    updated_at=now,
                ),
                restored=restoring,
            )

    async def versions(
        self, key: UUID, before: UUID | None = None, limit: int = 101
    ) -> list[FileVersion]:
        async with self.store.transaction(self.ctx) as tx:
            if (await _live(tx, key)).kind != "file":
                raise Missing
            return await tx.versions(key, before, limit)

    async def content(self, key: UUID, version: UUID | None = None) -> tuple[Item, Blob]:
        async with self.store.transaction(self.ctx) as tx:
            row = await _live(tx, key)
            if row.current_version_id is None:
                raise Missing
            revision = await tx.version(key, version or row.current_version_id)
            blob = await tx.blob(revision.blob_sha256)
            if blob is None or not blob.refcount:
                raise Missing
            return row, blob

    async def stream(self, blob: Blob, start: int, size: int) -> AsyncIterator[bytes]:
        if (
            blob.storage_key != object_key(self.user, blob.sha256)
            or min(start, size) < 0
            or start + size > blob.size
        ):
            raise Missing
        try:
            return await self.objects.open(self.user, blob.sha256, start, size)
        except OSError:
            raise StorageUnavailable from None

    async def begin(
        self,
        scope: str,
        name: str,
        size: int,
        *,
        parent: UUID | None = None,
        item: UUID | None = None,
        expected: int | None = None,
        sha: str | None = None,
        work: UnitOfWork | None = None,
    ) -> Upload:
        if (
            size < 0
            or (sha is not None and not re.fullmatch(r"[a-f0-9]{64}", sha))
            or (item is None) != (expected is None)
        ):
            raise Invalid
        async with self.store.transaction(self.ctx, write=True, work=work) as tx:
            await tx.scope(scope)
            if item:
                old = await _live(tx, item)
                if old.scope_id != scope or old.kind != "file":
                    raise Missing
                if old.provenance.get("ref") == f"document:{item}" or await tx.office_locked(
                    item, self.clock.now()
                ):
                    raise Conflict
                if expected != old.version:
                    raise Conflict
                parent, name = old.parent_id, old.name
            await _parent(tx, scope, parent)
            now = self.clock.now()
            stored, pending = await tx.usage(now)
            known = await tx.blob(sha) if sha else None
            reused = known and known.refcount and known.size == size
            # What is still arriving waits on the server, whatever the devices can hold.
            if pending + size > self.quota or (
                not reused and await self.full(tx, stored + pending + size)
            ):
                raise QuotaExceeded
            row = Upload(
                id=self.ids(),
                scope_id=scope,
                parent_id=parent,
                name=filename(name),
                size=size,
                expires_at=now + DAY,
                expected_sha256=sha,
                item_id=item,
                expected_version=expected,
            )
            await tx.manifest(row)
            await self._schedule(tx, GC, row.expires_at)
            return row

    async def _session(self, tx: LibraryUnit, key: UUID) -> Upload:
        upload = await tx.upload(key)
        if upload.expires_at <= self.clock.now():
            raise Missing
        await tx.scope(upload.scope_id)
        return upload

    async def status(self, key: UUID) -> Upload:
        async with self.store.transaction(self.ctx) as tx:
            return await self._session(tx, key)

    async def part(
        self, key: UUID, n: int, data: bytes | tuple[bytes, ...], expected: str | None = None
    ) -> str:
        chunks = (data,) if isinstance(data, bytes) else data
        digest = await asyncio.to_thread(_part_hash, chunks)
        if expected is not None and digest != expected:
            raise Invalid
        async with self.store.transaction(self.ctx, write=True) as tx:
            row = await self._session(tx, key)
            if row.completed_id:
                raise Conflict
            if row.length(n) != sum(map(len, chunks)):
                raise Invalid
            previous = row.received.get(str(n))
            if previous and previous != digest:
                raise Conflict
            try:
                await asyncio.to_thread(self.staging.part, self.user, key, n, chunks)
            except OSError:
                raise StorageUnavailable from None
            if not previous:
                await tx.manifest(replace(row, received={**row.received, str(n): digest}))
            return digest

    async def cancel(self, key: UUID) -> None:
        async with self.store.transaction(self.ctx, write=True) as tx:
            row = await self._session(tx, key)
            if row.completed_id:
                raise Conflict
            await tx.manifest(replace(row, expires_at=self.clock.now()))
            await asyncio.to_thread(self.staging.discard, self.user, key)

    async def prepare(self, key: UUID) -> str | None:
        """Verify every byte before deduplication. No transaction while assembling or putting."""
        upload = await self.status(key)
        if upload.completed_id:
            return None
        if len(upload.received) != upload.parts:
            raise Conflict
        try:
            file = await asyncio.to_thread(self.staging.assemble, self.user, upload)
            try:
                sha = file.sha256
                async with self.store.transaction(self.ctx, write=True) as tx:
                    current = await self._session(tx, key)
                    if current.completed_id:
                        return None
                    if current.received != upload.received:
                        raise Conflict
                    known = await tx.blob(sha)
                    now = self.clock.now()
                    if not known or not known.refcount:
                        await tx.reserve(
                            Blob(
                                sha, file.size, file.media_type, object_key(self.user, sha), 0, now
                            ),
                            now,
                        )
                        await self._schedule(tx, GC, now + DAY)
                if not known or not known.refcount or not known.cached:
                    await self.objects.put(self.user, file)
                # Never expose a publishable manifest before the object write succeeds.
                async with self.store.transaction(self.ctx, write=True) as tx:
                    current = await self._session(tx, key)
                    if current.completed_id:
                        return None
                    if current.received != upload.received:
                        raise Conflict
                    await tx.manifest(replace(current, prepared_sha256=sha))
                return sha
            finally:
                file.path.unlink(missing_ok=True)
        except OSError:
            # A concurrent completion may already have removed the staging directory.
            if (await self.status(key)).completed_id:
                return None
            raise StorageUnavailable from None

    async def discard_parts(self, key: UUID) -> None:
        # The expiry job retries any failed post-commit cleanup.
        with suppress(OSError):
            await asyncio.to_thread(self.staging.discard, self.user, key)

    async def _revision(
        self,
        tx: LibraryUnit,
        row: Item,
        blob: Blob,
        message: str,
        *,
        restored_from: UUID | None = None,
        office: bool = False,
    ) -> Item:
        # A part upload can predate the editor lock. Fence every publishing
        # path here (including revert and suggestions) under the owner lock.
        if not office and row.version > 1 and await tx.office_locked(row.id, self.clock.now()):
            raise Conflict
        if len(message) > 500 or "\0" in message:
            raise Invalid
        revision = self.ids()
        entry = replace(row, current_version_id=revision)
        await self._save(tx, entry)
        author: JsonObject = {"kind": "user", "id": str(self.user), "via": self.via}
        if restored_from is not None:
            author["restored_from"] = str(restored_from)
        await tx.append(
            FileVersion(
                revision,
                row.id,
                blob.sha256,
                author,
                message,
                row.updated_at,
                blob.size,
                blob.media_type,
            )
        )
        if blob.media_type == "text/plain":
            for kind, done in ((EXTRACT, blob.extracted), (PREVIEW, blob.preview is not None)):
                if not done:
                    await tx.enqueue(
                        JobDraft(
                            "background",
                            kind,
                            row.updated_at,
                            f"{kind}:{self.user}:{revision}",
                            self.user,
                            {"item": str(row.id), "version": str(revision)},
                        ),
                        row.updated_at,
                    )
        return entry

    async def publish(
        self, key: UUID, sha: str | None, message: str = "", *, work: UnitOfWork | None = None
    ) -> Item:
        async with self.store.transaction(self.ctx, write=True, work=work) as tx:
            upload = await self._session(tx, key)
            if upload.completed_id:
                return await _live(tx, upload.completed_id)
            if sha is None or sha != upload.prepared_sha256:
                raise Conflict
            blob = await tx.blob(sha)
            if not blob or blob.size != upload.size:
                raise Missing
            stored = (await tx.usage(self.clock.now()))[0]
            if not blob.refcount and await self.full(tx, stored + blob.size):
                raise QuotaExceeded
            await _parent(tx, upload.scope_id, upload.parent_id)
            now = self.clock.now()
            if upload.item_id:
                old = await _live(tx, upload.item_id)
                if (
                    old.version != upload.expected_version
                    or old.scope_id != upload.scope_id
                    or old.kind != "file"
                ):
                    raise Conflict
                row = replace(old, version=old.version + 1, updated_at=now)
            else:
                item = self.ids()
                row = Item(
                    id=item,
                    scope_id=upload.scope_id,
                    parent_id=upload.parent_id,
                    name=upload.name,
                    kind="file",
                    created_at=now,
                    updated_at=now,
                    provenance=origin("file", f"library:{item}"),
                )
            result = await self._revision(tx, row, blob, message)
            await tx.manifest(replace(upload, completed_id=result.id))
            return result

    async def revert(
        self, key: UUID, revision: UUID, expected: int, *, work: UnitOfWork | None = None
    ) -> Item:
        async with self.store.transaction(self.ctx, write=True, work=work) as tx:
            row = await _live(tx, key)
            if row.version != expected:
                raise Conflict
            if row.provenance.get("ref") == f"document:{key}":
                raise Conflict
            previous = await tx.version(key, revision)
            blob = await tx.blob(previous.blob_sha256)
            if not blob or not blob.refcount:
                raise Missing
            return await self._revision(
                tx,
                replace(row, updated_at=self.clock.now(), version=row.version + 1),
                blob,
                "",
                restored_from=revision,
            )

    async def derive(self, key: UUID, revision: UUID, *, preview: bool) -> None:
        try:
            _, blob = await self.content(key, revision)
        except Missing:
            return
        if blob.media_type != "text/plain" or (
            blob.preview is not None if preview else blob.extracted
        ):
            return
        chunks = await self.stream(blob, 0, min(blob.size, 4096 if preview else 1024 * 1024))
        text = (
            b"".join([part async for part in chunks])
            .decode("utf-8-sig", errors="replace")
            .replace("\0", "")
        )
        async with self.store.transaction(self.ctx, write=True) as tx:
            await tx.cache(blob.sha256, text, preview)

    async def maintain(self, *, purge: bool) -> tuple[int, int]:
        now = self.clock.now()
        async with self.store.transaction(self.ctx, write=True) as tx:
            for key in await tx.expired(now):
                await asyncio.to_thread(self.staging.discard, self.user, key)
            count = await tx.purge(now - TRASH, now) if purge else 0
            if count:
                await self._schedule(tx, GC, now + DAY)
            blobs = await tx.unreferenced(now - DAY)
            for blob in blobs:
                await self.objects.delete(self.user, blob.sha256)
            return count, len(blobs)
