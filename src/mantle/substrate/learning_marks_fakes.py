"""In-memory annotations, edits and additions with the same behaviour as ``PostgresMarkStore``."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .learning_content_protocol import ContentStore
from .learning_marks_protocol import Addition, Annotation, Edit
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

    async def edits(self, ctx: TenantContext, section_id: UUID) -> list[Edit]:
        if (ctx.user_id, section_id) not in self.sections:
            raise LearningNotFound
        return [
            e
            for (o, _), e in self._edits.items()
            if o == ctx.user_id and e.section_id == section_id
        ]

    async def get_edit(self, ctx: TenantContext, edit_id: UUID) -> Edit:
        found = self._edits.get((ctx.user_id, edit_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_edit(self, ctx: TenantContext, item: Edit, now: datetime) -> Edit:
        if (ctx.user_id, item.section_id) not in self.sections:
            raise LearningNotFound
        current = self._edits.get((ctx.user_id, item.id))
        saved = replace(item, created_at=current.created_at if current else now)
        self._edits[(ctx.user_id, item.id)] = saved
        return saved

    async def additions(self, ctx: TenantContext, section_id: UUID) -> list[Addition]:
        if (ctx.user_id, section_id) not in self.sections:
            raise LearningNotFound
        return [
            a for (o, _), a in self._adds.items() if o == ctx.user_id and a.section_id == section_id
        ]

    async def save_addition(self, ctx: TenantContext, item: Addition, now: datetime) -> Addition:
        if (ctx.user_id, item.section_id) not in self.sections:
            raise LearningNotFound
        current = self._adds.get((ctx.user_id, item.id))
        saved = replace(item, created_at=current.created_at if current else now)
        self._adds[(ctx.user_id, item.id)] = saved
        return saved

    async def delete_addition(self, ctx: TenantContext, addition_id: UUID) -> None:
        if self._adds.pop((ctx.user_id, addition_id), None) is None:
            raise LearningNotFound
