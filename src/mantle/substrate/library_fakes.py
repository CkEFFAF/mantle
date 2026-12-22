"""Transactional, owner-isolated fake for the library contract."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .events_protocol import EventDraft
from .jobs_protocol import JobDraft
from .library_protocol import (
    Blob,
    CatalogFile,
    Comment,
    Conflict,
    Document,
    DocumentFormat,
    Duplicate,
    FileCatalog,
    FileFilter,
    FileVersion,
    Item,
    LibraryUnit,
    Missing,
    OfficeHandle,
    OfficeLock,
    OfficePreview,
    Upload,
)
from .protocol import InvalidUnitOfWork, UnitOfWork


@dataclass
class FakeLibraryUnit:
    scopes: set[str]
    owner: UUID
    rows: dict[UUID, Item] = field(default_factory=dict)
    attachments: dict[tuple[str, UUID], set[UUID]] = field(default_factory=dict)
    history: dict[tuple[UUID, UUID], FileVersion] = field(default_factory=dict)
    objects: dict[str, Blob] = field(default_factory=dict)
    sessions: dict[UUID, Upload] = field(default_factory=dict)
    text: dict[str, str] = field(default_factory=dict)
    device_bytes: int = 0
    jobs: dict[str, JobDraft] = field(default_factory=dict)
    events: list[EventDraft] = field(default_factory=list)

    docs: dict[UUID, Document] = field(default_factory=dict)

    annotations: dict[UUID, Comment] = field(default_factory=dict)

    locks: dict[UUID, OfficeLock] = field(default_factory=dict)
    handles: dict[UUID, OfficeHandle] = field(default_factory=dict)
    conversions: dict[tuple[UUID, UUID], OfficePreview] = field(default_factory=dict)

    async def office_lock(self, key: UUID) -> OfficeLock | None:
        return self.locks.get(key)

    async def set_office_lock(self, key: UUID, row: OfficeLock | None) -> None:
        if row is None:
            self.locks.pop(key, None)
        elif key not in self.rows:
            raise Conflict
        else:
            self.locks[key] = row

    async def office_locked(self, key: UUID, now: datetime) -> bool:
        active = {item for item, lock in self.locks.items() if lock.until > now}
        while active:
            if key in active:
                return True
            active = {parent for item in active if (parent := self.rows[item].parent_id)}
        return False

    async def office_handle(self, key: UUID) -> OfficeHandle:
        if key not in self.handles:
            raise Missing
        return self.handles[key]

    async def save_office_handle(self, row: OfficeHandle, now: datetime) -> None:
        if row.expires_at <= now:
            raise Missing
        self.handles = {k: v for k, v in self.handles.items() if v.expires_at > now}
        old = self.handles.get(row.id)
        if (row.item_id, row.version_id) not in self.history or (
            old and (old.item_id != row.item_id or old.expires_at != row.expires_at)
        ):
            raise Conflict
        self.handles[row.id] = row

    async def office_preview(self, key: UUID, version: UUID) -> OfficePreview | None:
        return self.conversions.get((key, version))

    async def save_office_preview(self, row: OfficePreview) -> None:
        key = (row.item_id, row.version_id)
        old = self.conversions.get(key)
        if (
            key not in self.history
            or bool(row.pdf_sha) != (row.state == "ready")
            or (
                old
                and (
                    old.state == "ready"
                    or row.state != "pending"
                    and (old.attempt != row.attempt or old.state != "pending")
                )
            )
        ):
            raise Conflict
        if row.pdf_sha:
            if row.pdf_sha not in self.objects:
                raise Conflict
            blob = self.objects[row.pdf_sha]
            self.objects[row.pdf_sha] = replace(blob, refcount=blob.refcount + 1, zero_since=None)
        self.conversions[key] = row

    async def comment(self, key: UUID) -> Comment:
        if key not in self.annotations:
            raise Missing
        return self.annotations[key]

    async def comments(self, target: str, after: UUID | None, limit: int) -> list[Comment]:
        return [
            c
            for c in sorted(self.annotations.values(), key=lambda row: row.id)
            if c.target_key == target and (after is None or c.id > after)
        ][:limit]

    async def save_comment(self, row: Comment, event: EventDraft) -> None:
        old = self.annotations.get(row.id)
        if row.version == 1:
            if old:
                raise Duplicate
            if row.author_kind == "user" and row.author_id != self.owner:
                raise Conflict
            if row.item_id and row.item_id not in self.rows:
                raise Conflict
            parent = self.annotations.get(row.thread_root) if row.thread_root else None
            if row.thread_root and (not parent or parent.target_key != row.target_key):
                raise Conflict
        elif not old or old.target_key != row.target_key or old.version != row.version - 1:
            raise Conflict
        else:
            row = replace(
                old,
                body=row.body,
                suggestion=row.suggestion,
                bot_status="cancelled" if old.bot_status == "pending" else old.bot_status,
                status=row.status,
                version=row.version,
                updated_at=row.updated_at,
            )
        self.annotations[row.id] = row
        self.events.append(event)

    async def finish_comment_bot(self, key: UUID, replied: bool) -> None:
        old = self.annotations.get(key)
        if old and not old.thread_root and old.bot_status == "pending":
            self.annotations[key] = replace(old, bot_status="replied" if replied else "cancelled")

    async def reserve_device_acceptance(self, row: Comment) -> None:
        old = self.annotations.get(row.id)
        if (
            not old
            or old.item_id
            or old.target_key != row.target_key
            or old.version != row.version
            or old.status != "open"
            or not old.suggestion
            or not row.suggestion
            or (
                "transfer" in old.suggestion
                and old.suggestion["transfer"] != row.suggestion.get("transfer")
            )
        ):
            raise Conflict
        self.annotations[row.id] = replace(old, suggestion=row.suggestion)

    async def pending_device_acceptance(self, root: UUID) -> UUID | None:
        return next(
            (
                r.id
                for r in self.annotations.values()
                if (r.id == root or r.thread_root == root)
                and r.status == "open"
                and r.item_id is None
                and r.suggestion
                and "transfer" in r.suggestion
            ),
            None,
        )

    async def delete_comment(self, row: Comment, event: EventDraft) -> None:
        old = self.annotations.get(row.id)
        if not old or old.version != row.version:
            raise Conflict
        self.annotations = {
            k: c for k, c in self.annotations.items() if k != row.id and c.thread_root != row.id
        }
        self.events.append(event)

    async def document(self, key: UUID, *, include_trashed: bool = False) -> Document:
        if key not in self.docs or ((await self.item(key)).deleted_at and not include_trashed):
            raise Missing
        return self.docs[key]

    async def documents(
        self, scope: str, after: UUID | None, limit: int
    ) -> list[tuple[Item, DocumentFormat]]:
        return [
            (row, self.docs[row.id].format)
            for row in sorted(self.rows.values(), key=lambda row: row.id)
            if row.id in self.docs
            and not row.deleted_at
            and row.scope_id == scope
            and (after is None or row.id > after)
        ][:limit]

    async def save_document(
        self, row: Document, delta: bytes | None, event: EventDraft | None
    ) -> None:
        old = self.docs.get(row.id)
        if not row.seq and old:
            raise Duplicate
        if (row.id, row.snapshot_version_id) not in self.history or (
            row.seq
            and (
                not old
                or old.seq != row.seq - int(delta is not None)
                or old.compacted > row.compacted
                or old.snapshot_seq > row.snapshot_seq
            )
        ):
            raise Conflict
        self.docs[row.id] = row
        if event:
            self.events.append(event)

    async def scope(self, scope: str) -> None:
        if scope not in self.scopes:
            raise Missing

    async def catalog(
        self, root: str, source: FileFilter, after: UUID | None, limit: int, search: str = ""
    ) -> FileCatalog:
        items: list[CatalogFile] = []
        files = size = attached = 0
        for row in sorted(self.rows.values(), key=lambda x: x.id, reverse=True):
            if row.deleted_at or row.kind != "file" or not row.current_version_id:
                continue
            if row.scope_id not in self.scopes or not (
                row.scope_id == root or row.scope_id.startswith(root + "/")
            ):
                continue
            parents = [row.name]
            entry = row
            while entry.parent_id:
                parent = self.rows.get(entry.parent_id)
                if (
                    not parent
                    or parent.deleted_at
                    or parent.kind != "folder"
                    or parent.scope_id != row.scope_id
                    or len(parents) > len(self.rows)
                ):
                    break
                parents.append(parent.name)
                entry = parent
            if entry.parent_id:
                continue
            version = self.history[row.id, row.current_version_id]
            chats = len(self.attachments.get((row.scope_id, row.id), set()))
            uploaded = (
                row.provenance.get("ref") == f"library:{row.id}"
                and version.author.get("kind") == "user"
                and version.author.get("id") == str(self.owner)
                and version.author.get("via") == "session"
            )
            files += 1
            size += version.size
            attached += int(bool(chats))
            if (after and row.id >= after) or len(items) >= limit:
                continue
            if search.lower() not in " / ".join(reversed(parents)).lower():
                continue
            if source == "up" and not uploaded or source == "chat" and not chats:
                continue
            items.append(
                CatalogFile(
                    row.id,
                    row.scope_id,
                    " / ".join(reversed(parents)),
                    version.id,
                    row.updated_at,
                    version.size,
                    uploaded,
                    chats,
                )
            )
        return FileCatalog(files, size, attached, items)

    async def items(
        self,
        scope: str,
        parent: UUID | None,
        trash: bool,
        after: UUID | None,
        limit: int,
        search: str,
    ) -> list[Item]:
        result = []
        for row in sorted(self.rows.values(), key=lambda x: x.id):
            if row.scope_id != scope or (after and row.id <= after):
                continue
            if trash:
                if row.trash_root != row.id:
                    continue
            elif row.deleted_at or row.parent_id != parent:
                continue
            body = ""
            if row.current_version_id:
                revision = self.history[row.id, row.current_version_id]
                body = self.text.get(revision.blob_sha256, "")
            if search.lower() in row.name.lower() or search.lower() in body.lower():
                result.append(row)
        return result[:limit]

    async def item(self, key: UUID) -> Item:
        if key not in self.rows:
            raise Missing
        return self.rows[key]

    async def save(self, row: Item, event: EventDraft) -> None:
        await self.scope(row.scope_id)
        old = self.rows.get(row.id)
        if (old.version + 1 if old else 1) != row.version:
            raise Conflict
        if not row.deleted_at and any(
            entry.id != row.id
            and not entry.deleted_at
            and (entry.scope_id, entry.parent_id, entry.name)
            == (row.scope_id, row.parent_id, row.name)
            for entry in self.rows.values()
        ):
            raise Duplicate
        self.rows[row.id] = row
        self.events.append(event)
        if row.kind == "folder" and (row.deleted_at or (old and old.deleted_at)):
            affected = {row.id}
            while affected:
                children = [
                    child
                    for child in self.rows.values()
                    if child.parent_id in affected
                    and (
                        (row.deleted_at and child.deleted_at is None)
                        or (not row.deleted_at and child.trash_root == row.id)
                    )
                ]
                for child in children:
                    self.rows[child.id] = replace(
                        child,
                        deleted_at=row.deleted_at,
                        trash_root=row.trash_root,
                        updated_at=row.updated_at,
                        version=child.version + 1,
                    )
                affected = {child.id for child in children}

    async def versions(self, key: UUID, before: UUID | None, limit: int) -> list[FileVersion]:
        return sorted(
            [
                v
                for v in self.history.values()
                if v.item_id == key and (before is None or v.id < before)
            ],
            key=lambda x: x.id,
            reverse=True,
        )[:limit]

    async def version(self, key: UUID, version: UUID) -> FileVersion:
        if (key, version) not in self.history:
            raise Missing
        return self.history[key, version]

    async def append(self, row: FileVersion) -> None:
        await self.item(row.item_id)
        blob = self.objects.get(row.blob_sha256)
        if not blob:
            raise Missing
        self.history[row.item_id, row.id] = row
        self.objects[blob.sha256] = replace(blob, refcount=blob.refcount + 1, zero_since=None)

    async def blob(self, sha: str) -> Blob | None:
        return self.objects.get(sha)

    async def reserve(self, row: Blob, now: datetime) -> None:
        current = self.objects.get(row.sha256)
        if not current or not current.refcount:
            self.objects[row.sha256] = replace(row, zero_since=now)

    async def usage(self, now: datetime) -> tuple[int, int]:
        return sum(b.size for b in self.objects.values() if b.refcount), sum(
            r.size for r in self.sessions.values() if not r.completed_id and r.expires_at > now
        )

    async def capacity(self) -> int:
        return self.device_bytes

    async def upload(self, key: UUID) -> Upload:
        if key not in self.sessions:
            raise Missing
        return self.sessions[key]

    async def manifest(self, row: Upload) -> None:
        await self.scope(row.scope_id)
        self.sessions[row.id] = row

    async def enqueue(self, draft: JobDraft, now: datetime) -> None:
        self.jobs.setdefault(draft.idempotency_key, draft)

    async def cache(self, sha: str, text: str, preview: bool) -> None:
        blob = self.objects.get(sha)
        if blob and blob.refcount:
            if preview:
                self.objects[sha] = replace(blob, preview=text)
            else:
                self.text[sha] = text
                self.objects[sha] = replace(blob, extracted=True)

    async def purge(self, cutoff: datetime, now: datetime) -> int:
        doomed = {r.id for r in self.rows.values() if r.deleted_at and r.deleted_at <= cutoff}
        for key, rev in list(self.history.items()):
            if rev.item_id in doomed:
                del self.history[key]
                blob = self.objects[rev.blob_sha256]
                self.objects[blob.sha256] = replace(
                    blob, refcount=blob.refcount - 1, zero_since=now if blob.refcount == 1 else None
                )
        self.handles = {k: v for k, v in self.handles.items() if v.item_id not in doomed}
        for pair, preview in list(self.conversions.items()):
            if preview.item_id in doomed:
                del self.conversions[pair]
                if preview.pdf_sha:
                    blob = self.objects[preview.pdf_sha]
                    self.objects[preview.pdf_sha] = replace(
                        blob,
                        refcount=blob.refcount - 1,
                        zero_since=now if blob.refcount == 1 else None,
                    )
        self.annotations = {k: c for k, c in self.annotations.items() if c.item_id not in doomed}
        for item in doomed:
            self.locks.pop(item, None)
            self.docs.pop(item, None)
            del self.rows[item]
        return len(doomed)

    async def expired(self, now: datetime) -> list[UUID]:
        expired = [r.id for r in self.sessions.values() if r.expires_at <= now]
        for key in expired:
            del self.sessions[key]
        return expired

    async def unreferenced(self, cutoff: datetime) -> list[Blob]:
        stale = [b for b in self.objects.values() if b.zero_since and b.zero_since <= cutoff]
        for blob in stale:
            del self.objects[blob.sha256]
            self.text.pop(blob.sha256, None)
        return stale


class FakeLibraryStore:
    def __init__(self) -> None:
        self.data: dict[UUID, FakeLibraryUnit] = {}
        self.lock = asyncio.Lock()

    @asynccontextmanager
    async def transaction(
        self, ctx: TenantContext, *, write: bool = False, work: UnitOfWork | None = None
    ) -> AsyncIterator[LibraryUnit]:
        if work is not None:
            raise InvalidUnitOfWork
        async with self.lock:
            unit = deepcopy(
                self.data.get(ctx.user_id, FakeLibraryUnit({f"user:{ctx.user_id}"}, ctx.user_id))
            )
            yield unit
            if write:
                self.data[ctx.user_id] = unit
