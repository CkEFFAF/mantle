"""In-memory learning content with the same behaviour as ``PostgresContentStore``."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .learning_content_protocol import (
    Book,
    BookStatus,
    Chapter,
    Note,
    Revision,
    Section,
    book_progress,
)
from .learning_protocol import LearningConflict, LearningNotFound

type _Key = tuple[UUID, UUID]


def _put[T: (Book, Chapter, Note)](
    rows: dict[_Key, T], owner: UUID, item: T, expected: int | None, extra: dict[str, object]
) -> T:
    key = (owner, item.id)
    current = rows.get(key)
    if expected is None:
        if current is not None:
            raise LearningConflict(1)
        saved = replace(item, version=1, **extra)  # type: ignore[arg-type]
    else:
        if current is None:
            raise LearningNotFound
        if current.version != expected:
            raise LearningConflict(current.version)
        saved = replace(item, version=expected + 1)
    rows[key] = saved
    return saved


class InMemoryContentStore:
    def __init__(self, spaces: set[tuple[UUID, UUID]] | None = None) -> None:
        self.spaces = spaces if spaces is not None else set()
        """(owner, space_id) pairs that exist; tests add to it as the knowledge web would."""
        self._books: dict[_Key, Book] = {}
        self._chapters: dict[_Key, Chapter] = {}
        self._sections: dict[_Key, Section] = {}
        self._revisions: dict[_Key, list[Revision]] = {}
        self._notes: dict[_Key, Note] = {}

    async def books(self, ctx: TenantContext, space_id: UUID | None = None) -> list[Book]:
        found = [
            b
            for (owner, _), b in self._books.items()
            if owner == ctx.user_id and (space_id is None or b.space_id == space_id)
        ]
        return sorted(
            found,
            key=lambda b: (b.created_at.timestamp() if b.created_at else 0.0, str(b.id)),
            reverse=True,
        )

    async def get_book(self, ctx: TenantContext, book_id: UUID) -> Book:
        found = self._books.get((ctx.user_id, book_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_book(
        self, ctx: TenantContext, book: Book, now: datetime, *, expected: int | None = None
    ) -> Book:
        if (ctx.user_id, book.space_id) not in self.spaces:
            raise LearningNotFound
        if expected is not None and book.status != "archived":
            book = replace(book, status=self._progress(ctx, book.id))
        return _put(self._books, ctx.user_id, book, expected, {"created_at": now})

    def _progress(self, ctx: TenantContext, book_id: UUID) -> BookStatus:
        return book_progress(
            {
                c.status
                for (owner, _), c in self._chapters.items()
                if owner == ctx.user_id and c.book_id == book_id
            }
        )

    async def delete_book(self, ctx: TenantContext, book_id: UUID) -> None:
        book = await self.get_book(ctx, book_id)
        if book.status != "archived":
            raise LearningConflict(book.version)
        owner = ctx.user_id
        chapters = {k for k, c in self._chapters.items() if k[0] == owner and c.book_id == book_id}
        inside = {
            k
            for k, s in self._sections.items()
            if k[0] == owner and (owner, s.chapter_id) in chapters
        }
        for key in inside:
            del self._sections[key]
            self._revisions.pop(key, None)
        for key in chapters:
            del self._chapters[key]
        del self._books[owner, book_id]

    async def chapters(self, ctx: TenantContext, book_id: UUID) -> list[Chapter]:
        await self.get_book(ctx, book_id)
        found = [
            c
            for (owner, _), c in self._chapters.items()
            if owner == ctx.user_id and c.book_id == book_id
        ]
        return sorted(found, key=lambda c: c.idx)

    async def get_chapter(self, ctx: TenantContext, chapter_id: UUID) -> Chapter:
        found = self._chapters.get((ctx.user_id, chapter_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_chapter(
        self,
        ctx: TenantContext,
        chapter: Chapter,
        now: datetime,
        *,
        expected: int | None = None,
        expected_sections: dict[UUID, int] | None = None,
    ) -> Chapter:
        book = await self.get_book(ctx, chapter.book_id)
        if expected is not None:
            current = await self.get_chapter(ctx, chapter.id)
            if expected_sections is not None:
                versions = {s.id: s.version for s in await self.sections(ctx, chapter.id)}
                if expected_sections != versions:
                    raise LearningConflict(current.version)
            if current.book_id != chapter.book_id:
                raise LearningConflict(current.version)
        if expected is None and any(
            owner == ctx.user_id and c.book_id == chapter.book_id and c.idx == chapter.idx
            for (owner, _), c in self._chapters.items()
        ):
            raise LearningConflict(1)
        saved = _put(self._chapters, ctx.user_id, chapter, expected, {})
        if book.status != "archived":
            status = self._progress(ctx, book.id)
            if status != book.status:
                self._books[ctx.user_id, book.id] = replace(
                    book, status=status, version=book.version + 1
                )
        return saved

    async def sections(self, ctx: TenantContext, chapter_id: UUID) -> list[Section]:
        await self.get_chapter(ctx, chapter_id)
        found = [
            s
            for (owner, _), s in self._sections.items()
            if owner == ctx.user_id and s.chapter_id == chapter_id
        ]
        return sorted(found, key=lambda s: s.idx)

    async def get_section(self, ctx: TenantContext, section_id: UUID) -> Section:
        found = self._sections.get((ctx.user_id, section_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_section(
        self,
        ctx: TenantContext,
        section: Section,
        now: datetime,
        *,
        expected: int | None = None,
        source: str = "user",
    ) -> Section:
        chapter = await self.get_chapter(ctx, section.chapter_id)
        key = (ctx.user_id, section.id)
        current = self._sections.get(key)
        if expected is None:
            if chapter.status == "final":
                raise LearningConflict(chapter.version)
            if current is not None or any(
                owner == ctx.user_id and s.chapter_id == section.chapter_id and s.idx == section.idx
                for (owner, _), s in self._sections.items()
            ):
                raise LearningConflict(1)
            saved = replace(section, version=1, revision=1)
            self._revisions[key] = [Revision(1, section.blocks, source, now)]
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected or current.chapter_id != section.chapter_id:
                raise LearningConflict(current.version)
            if chapter.status == "final" and (
                section.read_at is None or replace(current, read_at=section.read_at) != section
            ):
                raise LearningConflict(current.version)
            changed = section.blocks != current.blocks
            saved = replace(
                section,
                version=expected + 1,
                revision=current.revision + 1 if changed else current.revision,
            )
            if changed:
                self._revisions[key].append(Revision(saved.revision, section.blocks, source, now))
        self._sections[key] = saved
        return saved

    async def revisions(self, ctx: TenantContext, section_id: UUID) -> list[Revision]:
        await self.get_section(ctx, section_id)
        return list(reversed(self._revisions.get((ctx.user_id, section_id), [])))

    async def notes(self, ctx: TenantContext, space_id: UUID | None = None) -> list[Note]:
        found = [
            n
            for (owner, _), n in self._notes.items()
            if owner == ctx.user_id and (space_id is None or n.space_id == space_id)
        ]
        return sorted(
            found,
            key=lambda n: (n.created_at.timestamp() if n.created_at else 0.0, str(n.id)),
            reverse=True,
        )

    async def get_note(self, ctx: TenantContext, note_id: UUID) -> Note:
        row = self._notes.get((ctx.user_id, note_id))
        if row is None:
            raise LearningNotFound
        return row

    async def save_note(
        self, ctx: TenantContext, note: Note, now: datetime, *, expected: int | None = None
    ) -> Note:
        if (ctx.user_id, note.space_id) not in self.spaces:
            raise LearningNotFound
        return _put(self._notes, ctx.user_id, note, expected, {"created_at": now})

    async def delete_note(
        self, ctx: TenantContext, note_id: UUID, *, expected: int | None = None
    ) -> None:
        row = await self.get_note(ctx, note_id)
        if expected is not None and expected != row.version:
            raise LearningConflict(row.version)
        del self._notes[ctx.user_id, note_id]
