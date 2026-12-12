"""Personal recall regressions. A rejected memory is a separate negative control."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .jobs_protocol import JobDraft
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

    def observe(self, case: EvaluationCase, matches: bool) -> "EvaluationMetrics":
        if case.created_from == "feedback":
            return EvaluationMetrics(
                self.positive, self.hits, self.negative + 1, self.false_hits + matches
            )
        return EvaluationMetrics(
            self.positive + 1, self.hits + matches, self.negative, self.false_hits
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
