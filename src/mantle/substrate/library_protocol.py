"""Tenant-bound library metadata and upload manifests. No file contents in events."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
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
CONVERT = "office.convert_pdf"
REVISE = "library.research_revision"
REVISION_DELAY = timedelta(seconds=30)
LIBRARY_JOBS = (EXTRACT, PREVIEW, PURGE, GC, COMPACT, SNAPSHOT, CONVERT, REVISE)


def revision_job(owner: UUID, row: "Document", *, followup: bool = False) -> JobDraft:
    # During an edit burst only the first enqueue in a time bucket wins. If
    # the worker finds a newer edit, one follow-up waits for that sequence.
    window = int(row.updated_at.timestamp()) // int(REVISION_DELAY.total_seconds())
    key = f"seq:{row.seq}" if followup else f"window:{window}"
    return JobDraft(
        "background",
        REVISE,
        row.updated_at + REVISION_DELAY,
        f"{REVISE}:{owner}:{row.id}:{key}",
        owner,
        {"item": str(row.id)},
    )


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
    cached: bool = True
    """False once only devices hold the content."""


type FileFilter = Literal["all", "up", "chat"]


@dataclass(frozen=True, slots=True)
class CatalogFile:
    id: UUID
    scope_id: str
    path: str
    version_id: UUID
    updated_at: datetime
    size: int
    uploaded: bool
    conversation_count: int
    cached: bool = True
    devices: list[UUID] = field(default_factory=list)
    """The owner's devices that hold a verified copy."""


@dataclass(frozen=True, slots=True)
class FileCatalog:
    files: int
    size: int
    attachments: int
    items: list[CatalogFile]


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


type CommentStatus = Literal["open", "resolved", "accepted", "rejected", "orphaned"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Comment:
    id: UUID
    target_key: str
    item_id: UUID | None
    target: JsonObject = field(repr=False)
    anchor: JsonObject = field(repr=False)
    thread_root: UUID | None
    author_kind: Literal["user", "bot"]
    author_id: UUID
    body: str = field(repr=False)
    kind: Literal["comment", "suggestion"]
    suggestion: JsonObject | None = field(repr=False)
    bot_status: Literal["pending", "replied", "cancelled"] | None = None
    status: CommentStatus
    trust: Literal["untrusted"] = "untrusted"
    version: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class OfficeLock:
    value: str = field(repr=False)
    until: datetime


@dataclass(frozen=True, slots=True)
class OfficeHandle:
    id: UUID
    item_id: UUID
    version_id: UUID
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class OfficePreview:
    item_id: UUID
    version_id: UUID
    attempt: UUID
    state: Literal["pending", "ready", "failed"]
    updated_at: datetime
    pdf_sha: str | None = None


class LibraryUnit(Protocol):
    """Bound to one user for its entire lifetime. Writes take a per-owner lock."""

    async def office_lock(self, key: UUID) -> OfficeLock | None:
        """Read a lock including its expiry."""

    async def set_office_lock(self, key: UUID, row: OfficeLock | None) -> None:
        """Replace or release a lock inside the owner write transaction."""

    async def office_locked(self, key: UUID, now: datetime) -> bool:
        """Return whether the item or a descendant has a live editor lock."""

    async def office_handle(self, key: UUID) -> OfficeHandle:
        """Look up the expected version for this editing session."""

    async def save_office_handle(self, row: OfficeHandle, now: datetime) -> None:
        """Open a session or advance its version without extending its expiry."""

    async def office_preview(self, key: UUID, version: UUID) -> OfficePreview | None:
        """Read the status of a version-specific conversion."""

    async def save_office_preview(self, row: OfficePreview) -> None:
        """Keep an immutable reference to a successfully converted PDF."""

    async def comment(self, key: UUID) -> Comment:
        """Return an owned comment or raise Missing."""

    async def comments(self, target: str, after: UUID | None, limit: int) -> list[Comment]:
        """Page over one target in creation order."""

    async def save_comment(self, row: Comment, event: EventDraft) -> None:
        """Insert or update a comment and append its event atomically."""

    async def finish_comment_bot(self, key: UUID, replied: bool) -> None:
        """Record one terminal outcome for an outstanding review request."""

    async def reserve_device_acceptance(self, row: Comment) -> None:
        """Persist a recoverable intent before a confirmed device write."""

    async def pending_device_acceptance(self, root: UUID) -> UUID | None:
        """Return the suggestion blocking changes to this discussion, if any."""

    async def delete_comment(self, row: Comment, event: EventDraft) -> None:
        """Remove a comment and its replies, checking the expected version."""

    async def document(self, key: UUID, *, include_trashed: bool = False) -> Document: ...
    async def documents(
        self, scope: str, after: UUID | None, limit: int
    ) -> list[tuple[Item, DocumentFormat]]: ...
    async def save_document(
        self, row: Document, delta: bytes | None, event: EventDraft | None
    ) -> None: ...
    async def scope(self, scope: str) -> None: ...

    async def catalog(
        self, root: str, source: FileFilter, after: UUID | None, limit: int, search: str = ""
    ) -> FileCatalog: ...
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

    async def capacity(self) -> int:
        """How much fits on the devices that keep library files, with the wanted copies."""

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
