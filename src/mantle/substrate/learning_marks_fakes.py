"""In-memory annotations, edits and additions with the same behaviour as ``PostgresMarkStore``."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .learning_content_protocol import ContentStore, Note, Section
from .learning_marks_protocol import (
    CHANGE_LIMIT,
    Addition,
    Annotation,
    Edit,
    SectionChanges,
    draft_addition,
    filed_addition,
    review_edit,
)
from .learning_protocol import LearningConflict, LearningNotFound


class InMemoryMarkStore:
    def __init__(
        self,
        books: set[tuple[UUID, UUID]] | None = None,
        sections: set[tuple[UUID, UUID]] | None = None,
        *,
        content: ContentStore | None = None,
    ) -> None:
        self._content = content
        self.books = books if books is not None else set()
        self.sections = sections if sections is not None else set()
        self._notes: dict[tuple[UUID, UUID], Annotation] = {}
        self._edits: dict[tuple[UUID, UUID], Edit] = {}
        self._adds: dict[tuple[UUID, UUID], Addition] = {}

    async def annotations(self, ctx: TenantContext, book_id: UUID) -> list[Annotation]:
        if (ctx.user_id, book_id) not in self.books:
            raise LearningNotFound
        return [a for (o, _), a in self._notes.items() if o == ctx.user_id and a.book_id == book_id]

    async def save_annotation(
        self, ctx: TenantContext, item: Annotation, now: datetime, *, expected: int | None = None
    ) -> Annotation:
        if (ctx.user_id, item.book_id) not in self.books:
            raise LearningNotFound
        key = (ctx.user_id, item.id)
        current = self._notes.get(key)
        if expected is None:
            if self._content is None:
                if (ctx.user_id, item.section_id()) not in self.sections:
                    raise LearningNotFound
                revision = 1
            else:
                section = await self._content.get_section(ctx, item.section_id())
                chapter = await self._content.get_chapter(ctx, section.chapter_id)
                if chapter.book_id != item.book_id:
                    raise LearningNotFound
                revision = section.revision
            if revision != item.section_revision:
                raise LearningConflict(revision)
            if current is not None:
                raise LearningConflict(1)
            saved = replace(item, version=1, created_at=now)
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected:
                raise LearningConflict(current.version)
            saved = replace(item, version=expected + 1, created_at=current.created_at)
        self._notes[key] = saved
        return saved

    async def delete_annotation(
        self, ctx: TenantContext, annotation_id: UUID, *, expected: int | None = None
    ) -> None:
        key = (ctx.user_id, annotation_id)
        current = self._notes.get(key)
        if current is None:
            raise LearningNotFound
        if expected is not None and current.version != expected:
            raise LearningConflict(current.version)
        del self._notes[key]

    async def _section(self, ctx: TenantContext, section_id: UUID) -> tuple[Section, bool]:
        if self._content is None:
            raise LearningNotFound
        section = await self._content.get_section(ctx, section_id)
        chapter = await self._content.get_chapter(ctx, section.chapter_id)
        return section, chapter.status == "final"

    async def edits(self, ctx: TenantContext, section_id: UUID) -> list[Edit]:
        if self._content is not None:
            await self._section(ctx, section_id)
        elif (ctx.user_id, section_id) not in self.sections:
            raise LearningNotFound
        rows = [
            e
            for (o, _), e in self._edits.items()
            if o == ctx.user_id and e.section_id == section_id
        ]
        return deepcopy(
            sorted(rows, key=lambda e: (e.state == "pending", _recent(e)), reverse=True)[:500]
        )

    async def get_edit(self, ctx: TenantContext, edit_id: UUID) -> Edit:
        found = self._edits.get((ctx.user_id, edit_id))
        if found is None:
            raise LearningNotFound
        return deepcopy(found)

    async def save_edit(
        self, ctx: TenantContext, item: Edit, now: datetime, *, expected_revision: int | None = None
    ) -> Edit:
        key = (ctx.user_id, item.id)
        current = self._edits.get(key)
        if self._content is None:
            # Lightweight duty fixtures register section ownership only. Such
            # stores can collect suggestions but never commit body changes.
            if (ctx.user_id, item.section_id) not in self.sections:
                raise LearningNotFound
            if current or item.state != "pending":
                raise LearningConflict(1)
            saved = replace(item, created_at=now)
        else:
            section, final = await self._section(ctx, item.section_id)
            saved, updated = review_edit(section, final, item, current, now, expected_revision)
            if (
                current is None
                and sum(e.state == "pending" for e in await self.edits(ctx, section.id))
                >= CHANGE_LIMIT - 1
            ):
                raise LearningConflict(section.revision)
            if updated is not None:
                source = "edit" if saved.state == "kept" else "revert"
                await self._content.save_section(
                    ctx, updated, now, expected=section.version, source=f"{source}:{saved.id}"
                )
        # The original includes nested sentences/citations. Callers must not
        # mutate either the stored snapshot or a live section by changing it.
        self._edits[key] = deepcopy(saved)
        return deepcopy(saved)

    async def additions(self, ctx: TenantContext, section_id: UUID) -> list[Addition]:
        await self._section(ctx, section_id)
        rows = [
            a for (o, _), a in self._adds.items() if o == ctx.user_id and a.section_id == section_id
        ]
        return sorted(
            [await self._linked(ctx, a) for a in rows],
            key=lambda a: (a.state == "draft", _recent(a)),
            reverse=True,
        )[:500]

    async def _linked(self, ctx: TenantContext, addition: Addition) -> Addition:
        if addition.note_id is not None and self._content is not None:
            try:
                await self._content.get_note(ctx, addition.note_id)
            except LearningNotFound:
                addition = replace(addition, note_id=None)
                self._adds[ctx.user_id, addition.id] = addition
        return addition

    async def save_addition(self, ctx: TenantContext, item: Addition, now: datetime) -> Addition:
        section, _ = await self._section(ctx, item.section_id)
        key = (ctx.user_id, item.id)
        if (
            key in self._adds
            or sum(a.state == "draft" for a in await self.additions(ctx, section.id))
            >= CHANGE_LIMIT
        ):
            raise LearningConflict(section.revision)
        saved = draft_addition(section, item, now)
        self._adds[key] = saved
        return saved

    async def file_addition(
        self,
        ctx: TenantContext,
        section_id: UUID,
        addition_id: UUID,
        now: datetime,
        *,
        expected_revision: int,
        note_id: UUID | None,
    ) -> Addition:
        key = (ctx.user_id, addition_id)
        item = self._adds.get(key)
        if item is None or self._content is None:
            raise LearningNotFound
        section, final = await self._section(ctx, section_id)
        chapter = await self._content.get_chapter(ctx, section.chapter_id)
        book = await self._content.get_book(ctx, chapter.book_id)
        saved, target = filed_addition(
            section, final, item, expected_revision, book.space_id, note_id
        )
        if isinstance(target, Note):
            await self._content.save_note(ctx, target, now)
        else:
            await self._content.save_section(
                ctx, target, now, expected=section.version, source=f"addition:{item.id}"
            )
        self._adds[key] = saved
        return saved

    async def delete_addition(self, ctx: TenantContext, addition_id: UUID) -> None:
        key = (ctx.user_id, addition_id)
        item = self._adds.get(key)
        if item is None:
            raise LearningNotFound
        if item.state != "draft":
            raise LearningConflict(1)
        del self._adds[key]

    async def changes(self, ctx: TenantContext, chapter_id: UUID) -> list[SectionChanges]:
        if self._content is None:
            raise LearningNotFound
        changes = []
        for section in await self._content.sections(ctx, chapter_id):
            edits = sorted(
                await self.edits(ctx, section.id),
                key=lambda e: (
                    e.state == "pending",
                    e.state == "kept" and e.section_revision == section.revision,
                    _recent(e),
                ),
                reverse=True,
            )
            additions = await self.additions(ctx, section.id)
            changes.append(
                SectionChanges(
                    section.id,
                    section.revision,
                    tuple(sorted(edits[:CHANGE_LIMIT], key=_recent, reverse=True)),
                    tuple(sorted(additions[:CHANGE_LIMIT], key=_recent, reverse=True)),
                )
            )
        return changes


def _recent(item: Edit | Addition) -> tuple[float, UUID]:
    return (item.created_at.timestamp() if item.created_at else 0.0, item.id)
