"""In-memory exam store with the same behaviour as ``PostgresExamStore``."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .learning_exam_protocol import (
    Attempt,
    ExamSession,
    Question,
    QuestionStatus,
    Settlement,
    check_attempt,
)
from .learning_practice_fakes import InMemoryPracticeStore
from .learning_protocol import LearningConflict, LearningNotFound
from .protocol import UnitOfWork


class InMemoryExamStore:
    def __init__(self, books: set[tuple[UUID, UUID]] | None = None) -> None:
        self.books = books if books is not None else set()
        self.archived: set[tuple[UUID, UUID]] = set()
        self._questions: dict[tuple[UUID, UUID], Question] = {}
        self._sessions: dict[tuple[UUID, UUID], ExamSession] = {}
        self._attempts: dict[tuple[UUID, UUID, UUID, int], Attempt] = {}

    async def questions(
        self,
        ctx: TenantContext,
        book_id: UUID,
        *,
        statuses: tuple[QuestionStatus, ...] = ("approved",),
        chapter_idx: int | None = None,
    ) -> list[Question]:
        if (ctx.user_id, book_id) not in self.books:
            raise LearningNotFound
        return [
            q
            for (owner, _), q in self._questions.items()
            if owner == ctx.user_id
            and q.book_id == book_id
            and q.status in statuses
            and (chapter_idx is None or q.chapter_idx == chapter_idx)
        ]

    async def all_questions(self, ctx: TenantContext) -> list[Question]:
        found = [
            q
            for (owner, _), q in self._questions.items()
            if owner == ctx.user_id
            and q.status == "approved"
            and (owner, q.book_id) not in self.archived
        ]
        return sorted(found, key=lambda q: (q.book_id, q.chapter_idx))

    async def get_question(self, ctx: TenantContext, question_id: UUID) -> Question:
        found = self._questions.get((ctx.user_id, question_id))
        if found is None:
            raise LearningNotFound
        return found

    async def save_question(
        self,
        ctx: TenantContext,
        question: Question,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Question:
        if (ctx.user_id, question.book_id) not in self.books:
            raise LearningNotFound
        key = (ctx.user_id, question.id)
        current = self._questions.get(key)
        if expected is None:
            if current is not None:
                raise LearningConflict(1)
            saved = replace(question, version=1)
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected:
                raise LearningConflict(current.version)
            saved = replace(question, version=expected + 1)
        self._questions[key] = saved
        return saved

    async def get_session(self, ctx: TenantContext, session_id: UUID) -> ExamSession:
        found = self._sessions.get((ctx.user_id, session_id))
        if found is None:
            raise LearningNotFound
        return found

    async def sessions(self, ctx: TenantContext, *, limit: int = 50) -> list[ExamSession]:
        found = [s for (owner, _), s in self._sessions.items() if owner == ctx.user_id]
        found.sort(
            key=lambda s: (s.started_at.timestamp() if s.started_at else 0.0, str(s.id)),
            reverse=True,
        )
        return found[:limit]

    async def save_session(
        self,
        ctx: TenantContext,
        session: ExamSession,
        now: datetime,
        *,
        expected: int | None = None,
        settlement: Settlement | None = None,
    ) -> ExamSession:
        if session.book_id is not None and (ctx.user_id, session.book_id) not in self.books:
            raise LearningNotFound
        key = (ctx.user_id, session.id)
        current = self._sessions.get(key)
        if expected is None:
            if current is not None:
                raise LearningConflict(1)
            if len(session.question_ids) != len(set(session.question_ids)):
                raise LearningNotFound
            for qid in session.question_ids:
                item = await self.get_question(ctx, qid)
                if item.status != "approved" or (
                    session.book_id is not None and item.book_id != session.book_id
                ):
                    raise LearningNotFound
            saved = replace(session, version=1, started_at=now)
        else:
            if current is None:
                raise LearningNotFound
            if current.version != expected or current.state != "running":
                raise LearningConflict(current.version)
            saved = replace(session, version=expected + 1, started_at=current.started_at)
            if settlement is not None:
                settlement.check_attempts(await self.attempts(ctx, session.id), current.version)
                practice = settlement.practice
                if not isinstance(practice, InMemoryPracticeStore):
                    raise TypeError("in-memory practice required")
                staged = InMemoryPracticeStore(practice.nodes)
                staged._reviews = practice._reviews.copy()
                staged._evidence = practice._evidence.copy()
                for entry in sorted(settlement.reviews, key=lambda r: r.state.node_id):
                    await staged.save_review(
                        ctx, entry.state, expected=entry.previous, evidence=entry.rating
                    )
                    if entry.outcome is not None:
                        if (ctx.user_id, entry.outcome.id) in staged._evidence:
                            raise LearningConflict(current.version)
                        await staged.add_evidence(ctx, entry.outcome)
                practice._reviews = staged._reviews
                practice._evidence = staged._evidence
        self._sessions[key] = saved
        return saved

    async def attempts(self, ctx: TenantContext, session_id: UUID) -> list[Attempt]:
        await self.get_session(ctx, session_id)
        return [
            a
            for (owner, sid, _, _), a in self._attempts.items()
            if owner == ctx.user_id and sid == session_id
        ]

    async def get_attempt(self, ctx: TenantContext, attempt_id: UUID) -> Attempt:
        for (owner, *_), a in self._attempts.items():
            if owner == ctx.user_id and a.id == attempt_id:
                return a
        raise LearningNotFound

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
        for key, a in self._attempts.items():
            if key[0] != ctx.user_id or a.id != attempt_id:
                continue
            session = self._sessions.get((ctx.user_id, a.session_id))
            if (
                a.response != response
                or a.gave_up
                or session is None
                or session.state != "running"
                or (
                    expected_submission is not None
                    and expected_submission != (a.tries, a.hints_used)
                )
            ):
                break
            updated = replace(a, part=part, score=score, review=dict(review))
            self._attempts[key] = updated
            return updated
        raise LearningConflict(0)

    async def save_attempt(
        self, ctx: TenantContext, attempt: Attempt, *, clock: Callable[[], datetime] | None = None
    ) -> Attempt:
        session = await self.get_session(ctx, attempt.session_id)
        if attempt.question_id not in session.question_ids:
            raise LearningNotFound
        question = await self.get_question(ctx, attempt.question_id)
        key = (ctx.user_id, attempt.session_id, attempt.question_id, attempt.sub_idx)
        previous = self._attempts.get(key)
        check_attempt(session, question, previous, attempt, clock)
        if previous:
            attempt = replace(attempt, id=previous.id, created_at=previous.created_at)
        elif any(
            owner == ctx.user_id and a.id == attempt.id for (owner, *_), a in self._attempts.items()
        ):
            raise LearningConflict(session.version)
        self._attempts[key] = attempt
        return attempt
