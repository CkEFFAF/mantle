"""Recurring exam plans (m31 §4.12.4; L-11).

A plan never starts an exam. At its time it says how many questions wait; the user starts it.
Rows of other accounts raise ``LearningNotFound``.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .jobs_protocol import JobDraft

EXAM_DUE = "learning.exam.due"
type PlanKind = Literal["quiz", "monthly", "sprint"]


@dataclass(frozen=True, slots=True)
class ExamPlan:
    id: UUID
    kind: PlanKind
    enabled: bool
    at_time: str
    time_zone: str
    minutes: int = 10
    weekday: int | None = None
    """Quiz only. ``None`` means every day; Monday is 0."""
    book_id: UUID | None = None
    target_date: date | None = None
    next_due_at: datetime | None = None
    due_at: datetime | None = None
    """Set while an exam waits for the user, cleared when they start it."""
    due_count: int = 0
    version: int = 1


def due_job(ctx: TenantContext, plan: ExamPlan) -> JobDraft:
    assert plan.next_due_at is not None
    at = plan.next_due_at
    return JobDraft(
        "background",
        EXAM_DUE,
        at,
        f"{EXAM_DUE}:{plan.id}:{plan.version}:{int(at.timestamp())}",
        ctx.user_id,
        {"plan": str(plan.id), "version": str(plan.version), "at": str(int(at.timestamp()))},
    )


class ExamPlanStore(Protocol):
    async def list_plans(self, ctx: TenantContext) -> list[ExamPlan]: ...

    async def get_plan(self, ctx: TenantContext, plan_id: UUID) -> ExamPlan: ...

    async def save_plan(
        self, ctx: TenantContext, plan: ExamPlan, now: datetime, *, expected: int | None
    ) -> ExamPlan:
        """Create (``expected=None``) or replace one plan and queue its next occurrence."""
        ...

    async def fire(
        self,
        ctx: TenantContext,
        plan: ExamPlan,
        count: int,
        next_due_at: datetime | None,
        now: datetime,
    ) -> bool:
        """Settle the occurrence ``plan`` was read with, once. ``False`` when it changed."""
        ...

    async def clear_due(self, ctx: TenantContext, plan_id: UUID, now: datetime) -> None: ...
