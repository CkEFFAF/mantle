"""In-memory visuals and lessons with the same behaviour as ``PostgresVisualStore``."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .learning_protocol import LearningConflict, LearningNotFound
from .learning_visuals_protocol import Lesson, Visual, VisualStatus
from .protocol import UnitOfWork


class InMemoryVisualStore:
    def __init__(
        self,
        spaces: set[tuple[UUID, UUID]] | None = None,
        sections: set[tuple[UUID, UUID]] | None = None,
    ) -> None:
        self.spaces = spaces if spaces is not None else set()
        self.sections = sections if sections is not None else set()
        self._visuals: dict[tuple[UUID, UUID], Visual] = {}
        self._lessons: dict[tuple[UUID, UUID], Lesson] = {}

    async def visuals(
        self,
        ctx: TenantContext,
        space_id: UUID | None = None,
        *,
        status: VisualStatus | None = None,
    ) -> list[Visual]:
        return [
            v
            for (o, _), v in self._visuals.items()
            if o == ctx.user_id
            and (space_id is None or v.space_id == space_id)
            and (status is None or v.status == status)
        ]

    async def get_visual(self, ctx: TenantContext, visual_id: UUID) -> Visual:
        found = self._visuals.get((ctx.user_id, visual_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_visual(
        self,
        ctx: TenantContext,
        visual: Visual,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Visual:
        if (ctx.user_id, visual.space_id) not in self.spaces:
            raise LearningNotFound
        key = (ctx.user_id, visual.id)
        current = self._visuals.get(key)
        if expected is None:
            if current is not None or any(
                o == ctx.user_id and v.space_id == visual.space_id and v.key == visual.key
                for (o, _), v in self._visuals.items()
            ):
                raise LearningConflict(1)
            saved = replace(visual, version=1, created_at=now)
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected:
                raise LearningConflict(current.version)
            saved = replace(visual, version=expected + 1, created_at=current.created_at)
        self._visuals[key] = saved
        return saved

    async def replace_visual(
        self, ctx: TenantContext, candidate: Visual, now: datetime, *, expected: int
    ) -> Visual:
        current = self._visuals.get((ctx.user_id, candidate.id))
        if current is None:
            raise LearningNotFound
        if current.version != expected or current.status != "candidate" or current.replaces is None:
            raise LearningConflict(current.version)
        old = self._visuals.get((ctx.user_id, current.replaces))
        if old is None or old.status != "approved":
            raise LearningNotFound
        saved = replace(
            old,
            title=candidate.title,
            kind=candidate.kind,
            spec=candidate.spec,
            explanation=candidate.explanation,
            node_ids=candidate.node_ids,
            executor=candidate.executor,
            version=old.version + 1,
        )
        del self._visuals[(ctx.user_id, candidate.id)]
        self._visuals[(ctx.user_id, old.id)] = saved
        return saved

    async def lessons(self, ctx: TenantContext, section_id: UUID) -> list[Lesson]:
        if (ctx.user_id, section_id) not in self.sections:
            raise LearningNotFound
        return [
            x
            for (o, _), x in self._lessons.items()
            if o == ctx.user_id and x.section_id == section_id
        ]

    async def save_lesson(
        self, ctx: TenantContext, lesson: Lesson, now: datetime, *, expected: int | None = None
    ) -> Lesson:
        if (ctx.user_id, lesson.section_id) not in self.sections:
            raise LearningNotFound
        key = (ctx.user_id, lesson.id)
        current = self._lessons.get(key)
        if expected is None:
            if current is not None:
                raise LearningConflict(1)
            saved = replace(lesson, version=1)
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected:
                raise LearningConflict(current.version)
            saved = replace(lesson, version=expected + 1)
        self._lessons[key] = saved
        return saved

    async def delete_lesson(self, ctx: TenantContext, lesson_id: UUID) -> None:
        if self._lessons.pop((ctx.user_id, lesson_id), None) is None:
            raise LearningNotFound
