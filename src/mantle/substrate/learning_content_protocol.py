"""Learning content: books, chapters, sections with sourced sentences, revisions, notes (m31 §2.2, L-03).

Section ``blocks`` follow m31a §1; the service validates them before they reach the store.
Rows of other accounts raise ``LearningNotFound``.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type Goal = Literal["interview", "research", "work", "hobby"]
type Depth = Literal["quick", "system", "deep"]
type BookStatus = Literal["generating", "awaiting_approval", "done", "archived"]
type ChapterStatus = Literal["outline", "queued", "writing", "draft", "final"]
type Review = Literal["pending", "ok", "wrong"]
type NoteFrom = Literal["reading", "feynman", "review", "interview", "manual", "answer"]

MAX_BLOCKS = 64
MAX_BLOCK_BYTES = 65_536


def book_progress(statuses: set[ChapterStatus]) -> BookStatus:
    """Derive the active shelf state from chapters, independently of archiving."""
    if not statuses or "outline" in statuses:
        return "awaiting_approval"
    return "done" if statuses == {"final"} else "generating"


@dataclass(frozen=True, slots=True)
class Book:
    id: UUID
    space_id: UUID
    title: str
    goal: Goal = "hobby"
    depth: Depth = "system"
    desc: str = ""
    status: BookStatus = "awaiting_approval"
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Chapter:
    id: UUID
    book_id: UUID
    idx: int
    title: str
    node_ids: tuple[UUID, ...] = ()
    status: ChapterStatus = "outline"
    outline: JsonObject = field(default_factory=dict)
    read_minutes: int = 0
    finalized_snapshot: JsonObject | None = None
    version: int = 1


@dataclass(frozen=True, slots=True)
class Section:
    id: UUID
    chapter_id: UUID
    idx: int
    title: str
    blocks: tuple[JsonObject, ...] = ()
    authors: tuple[JsonObject, ...] = ()
    review: Review = "pending"
    feedback: str = ""
    rewrites: int = 0
    revision: int = 1
    read_at: datetime | None = None
    version: int = 1


@dataclass(frozen=True, slots=True)
class Revision:
    revision: int
    blocks: tuple[JsonObject, ...]
    source: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Note:
    id: UUID
    space_id: UUID
    title: str
    body: str
    origin: NoteFrom = "manual"
    public: bool = False
    version: int = 1
    created_at: datetime | None = None


class ContentStore(Protocol):
    async def books(self, ctx: TenantContext, space_id: UUID | None = None) -> list[Book]: ...

    async def get_book(self, ctx: TenantContext, book_id: UUID) -> Book: ...

    async def save_book(
        self, ctx: TenantContext, book: Book, now: datetime, *, expected: int | None = None
    ) -> Book:
        """On update only the archive flag is explicit. Live progress comes from chapters."""
        ...

    async def delete_book(self, ctx: TenantContext, book_id: UUID) -> None:
        """For good, with everything in it. Only an archived book; any other is a conflict."""
        ...

    async def chapters(self, ctx: TenantContext, book_id: UUID) -> list[Chapter]: ...

    async def get_chapter(self, ctx: TenantContext, chapter_id: UUID) -> Chapter: ...

    async def save_chapter(
        self,
        ctx: TenantContext,
        chapter: Chapter,
        now: datetime,
        *,
        expected: int | None = None,
        expected_sections: dict[UUID, int] | None = None,
    ) -> Chapter:
        """Check supplied section versions atomically and update aggregate book progress."""
        ...

    async def sections(self, ctx: TenantContext, chapter_id: UUID) -> list[Section]: ...

    async def get_section(self, ctx: TenantContext, section_id: UUID) -> Section: ...

    async def save_section(
        self,
        ctx: TenantContext,
        section: Section,
        now: datetime,
        *,
        expected: int | None = None,
        source: str = "user",
    ) -> Section:
        """Create or replace; when the blocks change the revision goes up and is kept."""
        ...

    async def revisions(self, ctx: TenantContext, section_id: UUID) -> list[Revision]: ...

    async def notes(self, ctx: TenantContext, space_id: UUID | None = None) -> list[Note]: ...

    async def get_note(self, ctx: TenantContext, note_id: UUID) -> Note: ...

    async def save_note(
        self, ctx: TenantContext, note: Note, now: datetime, *, expected: int | None = None
    ) -> Note: ...

    async def delete_note(
        self, ctx: TenantContext, note_id: UUID, *, expected: int | None = None
    ) -> None: ...
