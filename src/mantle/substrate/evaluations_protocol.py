"""Personal recall regressions. A rejected memory is a separate negative control."""

import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .jobs_protocol import Job, JobDraft
from .protocol import UnitOfWork

EVAL_RUN = "eval.run"
BATCH_SIZE = 24
type CaseSource = Literal["user", "feedback", "repeat"]
type Trigger = Literal["manual", "nightly"]
_REPEAT = re.compile(
    r"^(?:我(?:之前|以前|已经|早就)?说过(?:了)?|我(?:之前|已经)?告诉过你|"
    r"(?:as )?i (?:already |previously )?(?:said|told you)\b)[，,：:。\s]*",
    re.IGNORECASE,
)


def repeated_statement(text: str) -> str | None:
    plain = text.strip()
    match = _REPEAT.match(plain)
    if match is None:
        return None
    statement = plain[match.end() :].strip().rstrip("。.!！").strip()
    return statement if 4 <= len(statement) <= 2000 else None


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    id: UUID
    memory_id: UUID
    scope_id: str
    query: str
    created_from: CaseSource
    created_at: datetime


@dataclass(frozen=True, slots=True)
class EvaluationMetrics:
    positive: int = 0
    hits: int = 0
    negative: int = 0
    false_hits: int = 0

    independent: int = 0
    independent_hits: int = 0

    def observe(
        self, case: EvaluationCase, matches: bool, *, independent: bool = False
    ) -> "EvaluationMetrics":
        if case.created_from == "feedback":
            return replace(self, negative=self.negative + 1, false_hits=self.false_hits + matches)
        count = case.created_from == "user" and independent
        return replace(
            self,
            positive=self.positive + 1,
            hits=self.hits + matches,
            independent=self.independent + count,
            independent_hits=self.independent_hits + (count and matches),
        )


@dataclass(frozen=True, slots=True)
class EvaluationRun:
    id: UUID
    trigger: Trigger
    metrics: EvaluationMetrics
    started_at: datetime
    ended_at: datetime | None


@dataclass(frozen=True, slots=True)
class EvaluationPage:
    run: EvaluationRun
    cursor: UUID | None
    cases: tuple[EvaluationCase, ...]
    more: bool
    independent_ids: frozenset[UUID] = frozenset()


def evaluation_job(
    owner: UUID, run_id: UUID, now: datetime, cursor: UUID | None = None
) -> JobDraft:
    return JobDraft(
        "background",
        EVAL_RUN,
        now,
        f"eval:{owner}:{run_id}:{cursor or 'start'}",
        owner_id=owner,
        payload={"run_id": str(run_id), "cursor": str(cursor) if cursor else "start"},
    )


def nightly_job(owner: UUID, now: datetime) -> JobDraft:
    now = now.astimezone(UTC)
    start = now.replace(hour=3, minute=0, second=0, microsecond=0)
    if start <= now:
        start += timedelta(days=1)
    day = start.date().isoformat()
    return JobDraft(
        "background",
        EVAL_RUN,
        start,
        f"eval:nightly:{owner}:{day}",
        owner_id=owner,
        payload={"nightly": day},
    )


@dataclass(frozen=True, slots=True)
class EvaluationSignals:
    uses: int
    wrong: int
    questions: int
    questions_median: float
    contexts: int
    tokens_median: float | None
    tokens_latest: int | None


class EvaluationStore(Protocol):
    async def signals(self, ctx: TenantContext, now: datetime) -> EvaluationSignals: ...

    async def cases(
        self, ctx: TenantContext, *, before: UUID | None = None, limit: int = 100
    ) -> list[EvaluationCase]: ...

    async def add(
        self,
        ctx: TenantContext,
        case_id: UUID,
        memory_id: UUID,
        query: str,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> bool: ...

    async def remove(self, ctx: TenantContext, case_id: UUID) -> bool: ...

    async def start(
        self,
        ctx: TenantContext,
        run_id: UUID,
        now: datetime,
        *,
        trigger: Trigger = "manual",
        work: UnitOfWork | None = None,
    ) -> bool: ...

    async def runs(self, ctx: TenantContext) -> list[EvaluationRun]: ...

    async def page(
        self, ctx: TenantContext, run_id: UUID, cursor: UUID | None
    ) -> EvaluationPage | None: ...

    async def advance(
        self, ctx: TenantContext, page: EvaluationPage, metrics: EvaluationMetrics, now: datetime
    ) -> bool: ...


def scheduled_week(now: datetime) -> date:
    shifted = now.astimezone(UTC) - timedelta(hours=3)
    return shifted.date() - timedelta(days=shifted.weekday())


def weekly_job(day: date) -> JobDraft:
    if day.weekday() != 0:
        raise ValueError("A benchmark week begins on Monday")
    slot = day.isoformat()
    return JobDraft(
        "background",
        EVAL_RUN,
        datetime(day.year, day.month, day.day, 3, tzinfo=UTC),
        f"eval:public:{slot}",
        payload={"week": slot},
        priority=-1,
    )


@dataclass(frozen=True, slots=True)
class WeeklyScore:
    id: UUID
    week: date
    started_at: datetime
    ended_at: datetime
    recall_ppm: int
    previous_ppm: int
    hits: int
    complete: int

    def matches(self, job: Job) -> bool:
        slot = weekly_job(self.week)
        return (
            job.kind == EVAL_RUN
            and job.owner_id is None
            and job.payload == slot.payload
            and job.idempotency_key == slot.idempotency_key
            and job.lane == slot.lane
            and slot.run_after <= self.started_at <= self.ended_at
            and 0 <= self.complete <= self.hits <= 120
            and 0 <= self.recall_ppm <= 1_000_000
            and 0 <= self.previous_ppm <= 1_000_000
            and self.complete * 1_000_000 - 60
            <= self.recall_ppm * 120
            <= self.hits * 1_000_000 + 60
        )


class WeeklyStore(Protocol):
    async def record(self, job: Job, result: WeeklyScore) -> bool: ...
