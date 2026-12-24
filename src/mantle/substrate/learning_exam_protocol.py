"""Learning exams: questions, sessions and attempts (m31 §2.7, L-11).

Sessions never hand out answers; grading happens in the service. Rows of other accounts raise
``LearningNotFound``.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from math import ceil
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .learning_practice_protocol import Evidence, PracticeStore, ReviewState
from .learning_protocol import InvalidLearning, LearningConflict
from .protocol import UnitOfWork

type QuestionStatus = Literal["draft", "approved", "retired"]
type SessionKind = Literal["chapter", "comprehensive", "periodic", "retry"]
type SessionState = Literal["running", "finished", "abandoned"]

TIME_LIMIT_SECONDS = 20 * 60


@dataclass(frozen=True, slots=True)
class Question:
    id: UUID
    book_id: UUID
    chapter_idx: int
    node_id: UUID | None
    type: str
    body: JsonObject
    answer: JsonValue
    hints: tuple[str, ...] = ()
    explain: str = ""
    status: QuestionStatus = "draft"
    source: JsonObject = field(default_factory=dict)
    version: int = 1

    @property
    def parts(self) -> int:
        if self.type != "case":
            return 1
        subs = self.body.get("subs")
        if not isinstance(subs, list) or not 2 <= len(subs) <= 4:
            raise InvalidLearning("subs")
        return len(subs)


@dataclass(frozen=True, slots=True)
class ExamSession:
    id: UUID
    kind: SessionKind
    question_ids: tuple[UUID, ...]
    book_id: UUID | None = None
    config: JsonObject = field(default_factory=dict)
    state: SessionState = "running"
    score: float | None = None
    report: JsonObject | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    version: int = 1

    def remaining_seconds(self, now: datetime) -> int | None:
        """Round up until the exact deadline. A submitted exam freezes its clock."""
        if "time_limit_seconds" not in self.config:
            return None
        if self.started_at is None or self.config["time_limit_seconds"] != TIME_LIMIT_SECONDS:
            return 0
        elapsed = ((self.finished_at or now) - self.started_at).total_seconds()
        return max(0, ceil(TIME_LIMIT_SECONDS - max(0, elapsed)))


@dataclass(frozen=True, slots=True)
class Attempt:
    id: UUID
    session_id: UUID
    question_id: UUID
    sub_idx: int = 0
    response: JsonValue = None
    tries: int = 1
    hints_used: int = 0
    gave_up: bool = False
    part: float = 0.0
    score: float = 0.0
    created_at: datetime | None = None
    # The learning coach's grading of a short answer (learning.grade), when it has run.
    review: JsonObject | None = None

    @property
    def submitted(self) -> int:
        # 0061 requires tries >= 1, even for a hint-only row.
        return self.tries if self.response is not None or self.gave_up else 0

    @property
    def final(self) -> bool:
        return self.gave_up or self.part >= 1 or self.tries >= 2


def check_attempt(
    session: ExamSession,
    question: Question,
    previous: Attempt | None,
    new: Attempt,
    clock: Callable[[], datetime] | None,
) -> None:
    """Validate the slot transition under the session lock in both stores."""
    if not 0 <= new.sub_idx < question.parts:
        raise InvalidLearning("sub_idx")
    if session.state != "running" or (previous and previous.final):
        raise LearningConflict(session.version)
    # A request admitted before the deadline may have waited on the session lock.
    if "time_limit_seconds" in session.config and (
        clock is None or session.remaining_seconds(clock()) == 0
    ):
        raise LearningConflict(session.version)
    tries = previous.submitted if previous else 0
    hints = previous.hints_used if previous else 0
    if new.hints_used == hints + 1:
        if (
            not session.config.get("allow_hints", True)
            or new.submitted != tries
            or new.gave_up
            or new.response != (previous.response if previous else None)
        ):
            raise LearningConflict(session.version)
    elif new.hints_used != hints or new.submitted != tries + 1:
        raise LearningConflict(session.version)


@dataclass(frozen=True, slots=True)
class ExamReview:
    previous: ReviewState | None
    state: ReviewState
    rating: Evidence
    outcome: Evidence | None


@dataclass(frozen=True, slots=True)
class Settlement:
    """Commit the report together with every review and both kinds of evidence."""

    practice: PracticeStore
    reviews: tuple[ExamReview, ...]
    expected_attempts: tuple[Attempt, ...]

    def check_attempts(self, current: list[Attempt], version: int) -> None:
        """Check under the session lock that no slot changed during grading."""
        expected = {(a.question_id, a.sub_idx): a for a in self.expected_attempts}
        if expected != {(a.question_id, a.sub_idx): a for a in current}:
            raise LearningConflict(version)


class ExamStore(Protocol):
    async def questions(
        self,
        ctx: TenantContext,
        book_id: UUID,
        *,
        statuses: tuple[QuestionStatus, ...] = ("approved",),
        chapter_idx: int | None = None,
    ) -> list[Question]: ...

    async def all_questions(self, ctx: TenantContext) -> list[Question]:
        """Approved questions of every book that is not archived, for exams across books."""
        ...

    async def get_question(self, ctx: TenantContext, question_id: UUID) -> Question: ...

    async def save_question(
        self,
        ctx: TenantContext,
        question: Question,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Question: ...

    async def get_session(self, ctx: TenantContext, session_id: UUID) -> ExamSession: ...

    async def sessions(self, ctx: TenantContext, *, limit: int = 50) -> list[ExamSession]: ...

    async def save_session(
        self,
        ctx: TenantContext,
        session: ExamSession,
        now: datetime,
        *,
        expected: int | None = None,
        settlement: Settlement | None = None,
    ) -> ExamSession: ...

    async def attempts(self, ctx: TenantContext, session_id: UUID) -> list[Attempt]: ...

    async def get_attempt(self, ctx: TenantContext, attempt_id: UUID) -> Attempt: ...

    async def review_attempt(
        self,
        ctx: TenantContext,
        attempt_id: UUID,
        response: JsonValue,
        part: float,
        score: float,
        review: JsonObject,
        *,
        expected_submission: tuple[int, int] | None = None,
    ) -> Attempt:
        """Re-score the same, still-open answer with the coach's grading."""
        ...

    async def save_attempt(
        self, ctx: TenantContext, attempt: Attempt, *, clock: Callable[[], datetime] | None = None
    ) -> Attempt:
        """Advance by one hint or answer in the active slot, rejecting stale writes."""
        ...
