"""In-memory exam plans with the same behaviour as ``PostgresExamPlanStore``."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .jobs_protocol import JobDraft
from .learning_exam_plans_protocol import ExamPlan, due_job
from .learning_protocol import LearningConflict, LearningNotFound


class InMemoryExamPlanStore:
    def __init__(self, books: set[tuple[UUID, UUID]] | None = None) -> None:
        self.books = books if books is not None else set()
        self.jobs: list[JobDraft] = []
        self._plans: dict[tuple[UUID, UUID], ExamPlan] = {}

    async def list_plans(self, ctx: TenantContext) -> list[ExamPlan]:
        found = [p for (owner, _), p in self._plans.items() if owner == ctx.user_id]
        return sorted(found, key=lambda p: p.kind)

    async def get_plan(self, ctx: TenantContext, plan_id: UUID) -> ExamPlan:
        found = self._plans.get((ctx.user_id, plan_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_plan(
        self, ctx: TenantContext, plan: ExamPlan, now: datetime, *, expected: int | None
    ) -> ExamPlan:
        if plan.book_id is not None and (ctx.user_id, plan.book_id) not in self.books:
            raise LearningNotFound
        if expected is None:
            if any(p.kind == plan.kind for p in await self.list_plans(ctx)):
                raise LearningConflict(1)
            saved = replace(plan, version=1, due_at=None, due_count=0)
        else:
            current = await self.get_plan(ctx, plan.id)
            if current.version != expected or current.kind != plan.kind:
                raise LearningConflict(current.version)
            saved = replace(plan, version=expected + 1, due_at=None, due_count=0)
        self._plans[(ctx.user_id, plan.id)] = saved
        if saved.next_due_at is not None:
            self.jobs.append(due_job(ctx, saved))
        return saved

    async def fire(
        self,
        ctx: TenantContext,
        plan: ExamPlan,
        count: int,
        next_due_at: datetime | None,
        now: datetime,
    ) -> bool:
        current = self._plans.get((ctx.user_id, plan.id))
        if (
            current is None
            or not current.enabled
            or (current.version, current.next_due_at) != (plan.version, plan.next_due_at)
        ):
            return False
        saved = replace(
            current,
            next_due_at=next_due_at,
            due_at=current.next_due_at if count else None,
            due_count=count,
        )
        self._plans[(ctx.user_id, plan.id)] = saved
        if saved.next_due_at is not None:
            self.jobs.append(due_job(ctx, saved))
        return True

    async def clear_due(self, ctx: TenantContext, plan_id: UUID, now: datetime) -> None:
        current = self._plans.get((ctx.user_id, plan_id))
        if current is not None:
            self._plans[(ctx.user_id, plan_id)] = replace(current, due_at=None, due_count=0)
