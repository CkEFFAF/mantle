"""When a recurring exam comes round, and what it asks (m31 §4.12.4; L-11)."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_exam_plans_protocol import ExamPlan, ExamPlanStore, PlanKind
from mantle.substrate.learning_exam_protocol import ExamSession, Question
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict

from .exams import Exams

# About a minute and a half for a question.
QUESTIONS = {5: 4, 10: 6, 20: 12}
MONTHLY_QUESTIONS = 16
SPRINT_EXAM_QUESTIONS = 12
SPRINT_EXAM_DAYS = 2
MAX_SPRINT = timedelta(days=366)


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise InvalidLearning("time_zone") from None


def _on(day: date, plan: ExamPlan, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time.fromisoformat(plan.at_time), zone).astimezone(UTC)


def next_due(plan: ExamPlan, after: datetime) -> datetime | None:
    """The first occurrence strictly later than ``after``, in the plan's own time zone."""
    if not plan.enabled:
        return None
    zone = _zone(plan.time_zone)
    day = after.astimezone(zone).date()
    # A month and a day covers every rule: some later 1st is always inside it.
    for offset in range(33):
        found = day + timedelta(days=offset)
        if plan.kind == "quiz" and plan.weekday not in (None, found.weekday()):
            continue
        if plan.kind == "monthly" and found.day != 1:
            continue
        if plan.kind == "sprint" and (plan.target_date is None or found >= plan.target_date):
            return None
        at = _on(found, plan, zone)
        if at > after:
            return at
    return None


def occurrence(plan: ExamPlan, at: datetime) -> tuple[Literal["periodic", "comprehensive"], int]:
    """What the occurrence at ``at`` asks for."""
    if plan.kind == "monthly":
        return "comprehensive", MONTHLY_QUESTIONS
    if plan.kind == "sprint" and plan.target_date is not None:
        day = at.astimezone(_zone(plan.time_zone)).date()
        if (plan.target_date - day).days == SPRINT_EXAM_DAYS:
            return "comprehensive", SPRINT_EXAM_QUESTIONS
    return "periodic", QUESTIONS[plan.minutes]


class ExamPlans:
    def __init__(
        self,
        store: ExamPlanStore,
        exams: Exams,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
    ) -> None:
        self.store, self.exams, self._ids, self._now = store, exams, ids, now

    async def save(
        self,
        ctx: TenantContext,
        kind: PlanKind,
        *,
        enabled: bool,
        at_time: str,
        time_zone: str,
        minutes: int = 10,
        weekday: int | None = None,
        book_id: UUID | None = None,
        target_date: date | None = None,
        expected: int | None = None,
    ) -> ExamPlan:
        now = self._now()
        today = now.astimezone(_zone(time_zone)).date()
        if minutes not in QUESTIONS:
            raise InvalidLearning("minutes")
        if weekday is not None and (kind != "quiz" or not 0 <= weekday <= 6):
            raise InvalidLearning("weekday")
        if kind == "sprint":
            if book_id is None:
                raise InvalidLearning("book_id")
            if target_date is None or (enabled and not today < target_date <= today + MAX_SPRINT):
                raise InvalidLearning("target_date")
        elif target_date is not None or book_id is not None:
            raise InvalidLearning("book_id" if book_id is not None else "target_date")
        if book_id is not None:
            await self.exams.content.get_book(ctx, book_id)
        existing = next((p for p in await self.store.list_plans(ctx) if p.kind == kind), None)
        if (existing.version if existing else None) != expected:
            raise LearningConflict(existing.version if existing else 0)
        plan = ExamPlan(
            existing.id if existing else self._ids(),
            kind,
            enabled,
            at_time,
            time_zone,
            minutes,
            weekday,
            book_id,
            target_date,
        )
        plan = replace(plan, next_due_at=next_due(plan, now))
        return await self.store.save_plan(ctx, plan, now, expected=expected)

    async def _questions(self, ctx: TenantContext, plan: ExamPlan, at: datetime) -> list[Question]:
        kind, count = occurrence(plan, at)
        return await self.exams.choose(ctx, kind, plan.book_id, count, fill=plan.kind == "sprint")

    async def fire(self, ctx: TenantContext, plan_id: UUID, version: int, at: int) -> bool:
        """Run by the queue at the due time. A changed or disabled plan is left alone."""
        plan = await self.store.get_plan(ctx, plan_id)
        if (
            not plan.enabled
            or plan.version != version
            or plan.next_due_at is None
            or int(plan.next_due_at.timestamp()) != at
        ):
            return False
        now = self._now()
        count = len(await self._questions(ctx, plan, plan.next_due_at))
        # After downtime the missed occurrences collapse into the one that is waiting now.
        return await self.store.fire(ctx, plan, count, next_due(plan, now), now)

    async def start(self, ctx: TenantContext, plan_id: UUID) -> ExamSession:
        """Start what waits, or the plan's next exam early."""
        plan = await self.store.get_plan(ctx, plan_id)
        now = self._now()
        at = plan.due_at or plan.next_due_at or now
        chosen = await self._questions(ctx, plan, at)
        if not chosen:
            raise InvalidLearning("due_questions")
        kind, _ = occurrence(plan, at)
        made = await self.exams.open(
            ctx, kind, plan.book_id, chosen, {"allow_hints": True, "plan": plan.kind}
        )
        await self.store.clear_due(ctx, plan_id, now)
        return made
