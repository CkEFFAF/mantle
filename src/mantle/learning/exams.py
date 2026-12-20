"""Exams (m31 §4.12; L-11): question bank, sessions, server-side grading, reports.

Questions come from the writer (``learning.question.write``) or the user as drafts and enter
exams only after the user approves them. A first wrong answer gets partial feedback and one more
try; the answer and explanation are revealed on a correct answer, the second try, or giving up.
Finishing writes the report and the evidence: nodes at ≥ 80 % pass, < 70 % fail and come back for
review tomorrow, ≥ 70 % count as a good review.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_content_protocol import ContentStore
from mantle.substrate.learning_exam_protocol import Attempt, ExamSession, ExamStore, Question
from mantle.substrate.learning_practice_protocol import Evidence
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound

from .grading import check_question, grade, score
from .practice import Practice


@dataclass(frozen=True, slots=True)
class Result:
    part: float
    score: float
    correct: bool
    final: bool
    feedback: str
    hints_used: int
    reveal: JsonObject | None


def public_body(question: Question) -> JsonObject:
    """What a learner sees: the body without anything that gives the answer away."""
    return {
        "type": question.type,
        **{k: v for k, v in question.body.items() if k not in ("answer", "points_answer")},
    }


class Exams:
    def __init__(
        self,
        store: ExamStore,
        content: ContentStore,
        practice: Practice,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
    ) -> None:
        self.store, self.content, self.practice, self._ids, self._now = (
            store,
            content,
            practice,
            ids,
            now,
        )

    def now(self) -> datetime:
        return self._now()

    async def add_question(
        self,
        ctx: TenantContext,
        book_id: UUID,
        chapter_idx: int,
        kind: str,
        body: JsonObject,
        answer: JsonValue,
        *,
        node_id: UUID | None = None,
        hints: tuple[str, ...] = (),
        explain: str = "",
        source: JsonObject | None = None,
    ) -> Question:
        await self.content.get_book(ctx, book_id)
        check_question(kind, body, answer)
        if len(hints) > 3 or any(len(h) > 200 for h in hints) or len(explain) > 800:
            raise InvalidLearning("hints")
        if node_id is not None and not await self.practice.web.nodes(ctx, ids=(node_id,)):
            raise LearningNotFound
        return await self.store.save_question(
            ctx,
            Question(
                self._ids(),
                book_id,
                chapter_idx,
                node_id,
                kind,
                body,
                answer,
                hints,
                explain,
                "draft",
                source or {},
            ),
            self._now(),
        )

    async def set_status(
        self, ctx: TenantContext, question_id: UUID, approved: bool, expected: int
    ) -> Question:
        question = await self.store.get_question(ctx, question_id)
        status: Literal["approved", "retired"] = "approved" if approved else "retired"
        return await self.store.save_question(
            ctx, replace(question, status=status), self._now(), expected=expected
        )

    async def start(
        self,
        ctx: TenantContext,
        kind: Literal["chapter", "comprehensive", "retry"],
        *,
        book_id: UUID | None = None,
        chapter_idx: int | None = None,
        count: int = 8,
        allow_hints: bool = True,
        retry_of: UUID | None = None,
    ) -> ExamSession:
        if kind == "retry":
            if retry_of is None:
                raise InvalidLearning("retry_of")
            previous = await self.store.get_session(ctx, retry_of)
            wrong = {a.question_id for a in await self.store.attempts(ctx, retry_of) if a.score < 1}
            chosen = [qid for qid in previous.question_ids if qid in wrong]
            book_id = previous.book_id
        else:
            if book_id is None:
                raise InvalidLearning("book_id")
            pool = await self.store.questions(
                ctx, book_id, chapter_idx=chapter_idx if kind == "chapter" else None
            )
            if kind == "chapter":
                chosen = [q.id for q in pool][:5]
            else:
                levels = {m.node_id: m.level for m in await self.practice.mastery(ctx, None)}
                plain = sorted(
                    (q for q in pool if q.type != "case"),
                    key=lambda q: (levels.get(q.node_id, 0) if q.node_id else 5, str(q.id)),
                )
                cases = [q for q in pool if q.type == "case"]
                chosen = [q.id for q in plain][: max(1, count - (1 if cases else 0))] + [
                    q.id for q in cases[:1]
                ]
        if not chosen:
            raise InvalidLearning("questions")
        config: JsonObject = {"allow_hints": allow_hints, "count": len(chosen)}
        if chapter_idx is not None:
            config["chapter_idx"] = chapter_idx
        return await self.store.save_session(
            ctx, ExamSession(self._ids(), kind, tuple(chosen[:30]), book_id, config), self._now()
        )

    async def _running(
        self, ctx: TenantContext, session_id: UUID, question_id: UUID
    ) -> tuple[ExamSession, Question]:
        session = await self.store.get_session(ctx, session_id)
        if session.state != "running":
            raise LearningConflict(session.version)
        if question_id not in session.question_ids:
            raise LearningNotFound
        return session, await self.store.get_question(ctx, question_id)

    async def hint(
        self, ctx: TenantContext, session_id: UUID, question_id: UUID, sub_idx: int = 0
    ) -> tuple[str, int]:
        session, question = await self._running(ctx, session_id, question_id)
        if not session.config.get("allow_hints", True):
            raise LearningConflict(session.version)
        attempts = {
            (a.question_id, a.sub_idx): a for a in await self.store.attempts(ctx, session_id)
        }
        current = attempts.get((question_id, sub_idx))
        if current is not None and (current.score >= 1 or current.tries >= 2 or current.gave_up):
            raise LearningConflict(session.version)
        used = (current.hints_used if current else 0) + 1
        if used > len(question.hints):
            raise InvalidLearning("hints")
        await self.store.save_attempt(
            ctx,
            current
            and replace(current, hints_used=used)
            or Attempt(
                self._ids(), session_id, question_id, sub_idx, None, 1, used, created_at=self._now()
            ),
        )
        return question.hints[used - 1], used

    async def answer(
        self,
        ctx: TenantContext,
        session_id: UUID,
        question_id: UUID,
        response: JsonValue,
        *,
        sub_idx: int = 0,
        give_up: bool = False,
    ) -> Result:
        _, question = await self._running(ctx, session_id, question_id)
        attempts = {
            (a.question_id, a.sub_idx): a for a in await self.store.attempts(ctx, session_id)
        }
        current = attempts.get((question_id, sub_idx))
        if (
            current is not None
            and current.response is not None
            and (current.score >= 1 or current.tries >= 2 or current.gave_up)
        ):
            raise LearningConflict(1)
        hints_used = current.hints_used if current else 0
        tries = (current.tries + 1) if current is not None and current.response is not None else 1
        if give_up:
            part, feedback, points = 0.0, "看了答案，这题记 0 分", None
        else:
            wrapped: JsonValue = (
                {"sub_idx": sub_idx, "response": response} if question.type == "case" else response
            )
            graded = grade(question.type, question.body, question.answer, wrapped)
            part, feedback, points = graded.part, graded.feedback, graded.points
        correct = part >= 1
        final = correct or give_up or tries >= 2
        points_score = score(part, hints_used, gave_up=give_up)
        await self.store.save_attempt(
            ctx,
            Attempt(
                current.id if current else self._ids(),
                session_id,
                question_id,
                sub_idx,
                response,
                min(tries, 2),
                hints_used,
                give_up,
                part,
                points_score,
                self._now(),
            ),
        )
        reveal: JsonObject | None = None
        if final:
            reveal = {"answer": question.answer, "explain": question.explain}
            if points is not None:
                reveal["points"] = list[JsonValue](points)
        return Result(round(part, 4), points_score, correct, final, feedback, hints_used, reveal)

    async def finish(self, ctx: TenantContext, session_id: UUID, expected: int) -> ExamSession:
        session = await self.store.get_session(ctx, session_id)
        if session.state != "running":
            raise LearningConflict(session.version)
        attempts = await self.store.attempts(ctx, session_id)
        by_question: dict[UUID, list[float]] = {}
        hints = 0
        for attempt in attempts:
            by_question.setdefault(attempt.question_id, []).append(attempt.score)
            hints += attempt.hints_used
        by_node: dict[str, list[float]] = {}
        by_type: dict[str, list[float]] = {}
        by_chapter: dict[str, list[float]] = {}
        total = 0.0
        for qid in session.question_ids:
            question = await self.store.get_question(ctx, qid)
            got = by_question.get(qid, [])
            subs = len(question.body.get("subs", []) or []) if question.type == "case" else 1  # type: ignore[arg-type]
            value = sum(got) / max(1, subs)
            total += value
            for bucket, key in ((by_type, question.type), (by_chapter, str(question.chapter_idx))):
                bucket.setdefault(key, [0.0, 0.0])
                bucket[key][0] += value
                bucket[key][1] += 1
            if question.node_id is not None:
                pair = by_node.setdefault(str(question.node_id), [0.0, 0.0])
                pair[0] += value
                pair[1] += 1
        overall = round(total / len(session.question_ids), 4)
        weak = [node for node, (earned, n) in by_node.items() if earned / n < 0.7]
        now = self._now()
        for node, (earned, n) in by_node.items():
            share = earned / n
            node_id = UUID(node)
            if share >= 0.8:
                await self.practice.store.add_evidence(
                    ctx,
                    Evidence(
                        self._ids(),
                        node_id,
                        "exam_pass",
                        {"session_id": str(session.id), "exam_kind": session.kind},
                        now,
                    ),
                )
            elif share < 0.7:
                await self.practice.store.add_evidence(
                    ctx,
                    Evidence(
                        self._ids(), node_id, "exam_fail", {"session_id": str(session.id)}, now
                    ),
                )
            try:
                await self.practice.review(ctx, node_id, 3 if share >= 0.7 else 1)
            except LearningNotFound:
                continue
        report: JsonObject = {
            "score": overall,
            "minutes": max(0, round((now - (session.started_at or now)).total_seconds() / 60)),
            "hints": hints,
            "by_node": {k: [round(v[0], 3), int(v[1])] for k, v in by_node.items()},
            "by_type": {k: [round(v[0], 3), int(v[1])] for k, v in by_type.items()},
            "by_chapter": {k: [round(v[0], 3), int(v[1])] for k, v in by_chapter.items()},
            "weak": list[JsonValue](weak),
        }
        return await self.store.save_session(
            ctx,
            replace(session, state="finished", score=overall, report=report, finished_at=now),
            now,
            expected=expected,
        )
