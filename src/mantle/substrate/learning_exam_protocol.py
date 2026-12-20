"""Learning exams: questions, sessions and attempts (m31 §2.7, L-11).

Sessions never hand out answers; grading happens in the service. Rows of other accounts raise
``LearningNotFound``.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type QuestionStatus = Literal["draft", "approved", "retired"]
type SessionKind = Literal["chapter", "comprehensive", "periodic", "retry"]
type SessionState = Literal["running", "finished", "abandoned"]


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


class ExamStore(Protocol):
    async def questions(
        self,
        ctx: TenantContext,
        book_id: UUID,
        *,
        statuses: tuple[QuestionStatus, ...] = ("approved",),
        chapter_idx: int | None = None,
    ) -> list[Question]: ...

    async def get_question(self, ctx: TenantContext, question_id: UUID) -> Question: ...

    async def save_question(
        self, ctx: TenantContext, question: Question, now: datetime, *, expected: int | None = None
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
    ) -> ExamSession: ...

    async def attempts(self, ctx: TenantContext, session_id: UUID) -> list[Attempt]: ...

    async def save_attempt(self, ctx: TenantContext, attempt: Attempt) -> Attempt:
        """Insert or replace the attempt for (session, question, sub question)."""
        ...
