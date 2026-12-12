"""Tenant-bound library metadata and upload manifests. No file contents in events."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_protocol import EventDraft
from .jobs_protocol import JobDraft
from .protocol import UnitOfWork

PART_SIZE = 8 * 1024 * 1024
EXTRACT = "library.extract_text"
PREVIEW = "library.preview"
PURGE = "library.purge_trash"
GC = "library.gc_blobs"
COMPACT = "document.compact"
SNAPSHOT = "document.snapshot"
LIBRARY_JOBS = (EXTRACT, PREVIEW, PURGE, GC, COMPACT, SNAPSHOT)
type DocumentFormat = Literal["markdown", "richtext"]
type Kind = Literal["file", "folder", "link"]


class LibraryError(Exception):
    """Library operation rejected."""


class Missing(LibraryError):
    """Target is missing, expired or inaccessible."""


class Invalid(LibraryError):
    """Malformed input or invalid destination."""


class Conflict(LibraryError):
    """Version or upload manifest changed."""


class Duplicate(LibraryError):
    """A live sibling already has that name."""


class QuotaExceeded(LibraryError):
    """Upload exceeds the owner's available quota."""


class StorageUnavailable(LibraryError):
    """The object backend is unavailable."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Item:
    id: UUID
    scope_id: str
    parent_id: UUID | None
    name: str
    kind: Kind
    created_at: datetime
    updated_at: datetime
    provenance: JsonObject
    trust: Literal["untrusted"] = "untrusted"
    tags: tuple[str, ...] = ()
    url: str | None = None
    current_version_id: UUID | None = None
    version: int = 1
    deleted_at: datetime | None = None
    trash_root: UUID | None = None


@dataclass(frozen=True, slots=True)
class Blob:
    sha256: str
    size: int
    media_type: str
    storage_key: str
    refcount: int
    zero_since: datetime | None
    preview: str | None = None
    extracted: bool = False


@dataclass(frozen=True, slots=True)
class FileVersion:
    id: UUID
    item_id: UUID
    blob_sha256: str
    author: JsonObject
    message: str
    created_at: datetime
    size: int
    media_type: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Upload:
    id: UUID
    scope_id: str
    parent_id: UUID | None
    name: str
    size: int
    expires_at: datetime
    expected_sha256: str | None = None
    item_id: UUID | None = None
    expected_version: int | None = None
    part_size: int = PART_SIZE
    received: dict[str, str] = field(default_factory=dict)
    prepared_sha256: str | None = None
    completed_id: UUID | None = None

    @property
    def parts(self) -> int:
        return (self.size + self.part_size - 1) // self.part_size

    def length(self, n: int) -> int:
        if n < 1 or n > self.parts:
            raise Invalid
        return min(self.part_size, self.size - (n - 1) * self.part_size)


@dataclass(frozen=True, slots=True, kw_only=True)
class Document:
    id: UUID
    format: DocumentFormat
    snapshot_version_id: UUID
    updated_at: datetime
    seq: int = 0
    compacted: int = 0
    snapshot_seq: int = 0
    ydoc_state: bytes = field(default=b"\x00\x00", repr=False)
    state_vector: bytes = field(default=b"\x00", repr=False)
    pending: tuple[bytes, ...] = field(default=(), repr=False)


class LibraryUnit(Protocol):
    """Bound to one user for its entire lifetime. Writes take a per-owner lock."""

    async def document(self, key: UUID, *, include_trashed: bool = False) -> Document: ...
    async def documents(
        self, scope: str, after: UUID | None, limit: int
    ) -> list[tuple[Item, DocumentFormat]]: ...
    async def save_document(
        self, row: Document, delta: bytes | None, event: EventDraft | None
    ) -> None: ...
    async def scope(self, scope: str) -> None: ...
    async def items(
        self,
        scope: str,
        parent: UUID | None,
        trash: bool,
        after: UUID | None,
        limit: int,
        search: str,
    ) -> list[Item]: ...
    async def item(self, key: UUID) -> Item: ...
    async def save(self, row: Item, event: EventDraft) -> None: ...
    async def versions(self, key: UUID, before: UUID | None, limit: int) -> list[FileVersion]: ...
    async def version(self, key: UUID, version: UUID) -> FileVersion: ...
    async def append(self, row: FileVersion) -> None: ...
    async def blob(self, sha: str) -> Blob | None: ...
    async def reserve(self, row: Blob, now: datetime) -> None: ...
    async def usage(self, now: datetime) -> tuple[int, int]: ...
    async def upload(self, key: UUID) -> Upload: ...
    async def manifest(self, row: Upload) -> None: ...
    async def enqueue(self, draft: JobDraft, now: datetime) -> None: ...
    async def cache(self, sha: str, text: str, preview: bool) -> None: ...
    async def purge(self, cutoff: datetime, now: datetime) -> int: ...
    async def expired(self, now: datetime) -> list[UUID]: ...
    async def unreferenced(self, cutoff: datetime) -> list[Blob]: ...


class LibraryStore(Protocol):
    def transaction(
        self, ctx: TenantContext, *, write: bool = False, work: UnitOfWork | None = None
    ) -> AbstractAsyncContextManager[LibraryUnit]: ...
