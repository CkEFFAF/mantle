"""Exams (m31 §4.12; L-11): question bank, sessions, server-side grading, reports.

Questions come from the writer (``learning.question.write``) or the user as drafts and enter
exams only after the user approves them. A first wrong answer gets partial feedback and one more
try; the answer and explanation are revealed on a correct answer, the second try, or giving up.
Finishing writes the report and the evidence: nodes at ≥ 80 % pass, < 70 % fail and come back for
review tomorrow, ≥ 70 % count as a good review.
"""

from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_content_protocol import ContentStore
from mantle.substrate.learning_exam_protocol import (
    TIME_LIMIT_SECONDS,
    Attempt,
    ExamReview,
    ExamSession,
    ExamStore,
    Question,
    Settlement,
)
from mantle.substrate.learning_practice_protocol import Evidence, ReviewState
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound
from mantle.substrate.protocol import UnitOfWork

from .grading import TYPES, check_question, grade, score
from .practice import Practice, Rating, angles_of, schedule


def _short_target(question: Question, sub_idx: int) -> JsonObject | None:
    """The short-answer body to grade: the question itself or a short sub-question of a case."""
    if question.type == "short":
        return dict(question.body)
    if question.type == "case":
        subs = question.body.get("subs")
        if isinstance(subs, list) and 0 <= sub_idx < len(subs):
            sub = subs[sub_idx]
            if isinstance(sub, dict) and sub.get("type") == "short":
                return sub
    return None


@dataclass(frozen=True, slots=True)
class Result:
    part: float
    score: float
    correct: bool
    final: bool
    feedback: str
    hints_used: int
    reveal: JsonObject | None
    attempt_id: UUID | None = None
    # A short answer the learning coach can grade (learning.grade, 0009 LS-3-3).
    coach_gradable: bool = False


_PUBLIC_FIELDS = {
    "hot": ("figure", "selectable"),
    "blank": ("text",),
    "order": ("items",),
    "match": ("left", "right"),
    "grid": ("rows", "cols"),
    "tf": ("statement", "reasons"),
    "single": ("options",),
    "multi": ("options",),
    "crash": ("steps",),
    "short": (),
    "case": ("scenario",),
}


def _public_value(value: JsonValue) -> JsonValue:
    """Also strip private metadata nested in diagram descriptions."""
    if isinstance(value, dict):
        return {
            key: _public_value(child)
            for key, child in value.items()
            if key.casefold()
            not in {
                "answer",
                "answers",
                "points_answer",
                "points",
                "rubric",
                "hints",
                "hint",
                "explain",
                "explanation",
                "outcomes",
                "solution",
                "correct",
                "response",
            }
        }
    if isinstance(value, list):
        return [_public_value(item) for item in value]
    return value


def _part(question: Question, sub_idx: int) -> Question:
    if not 0 <= sub_idx < question.parts:
        raise InvalidLearning("sub_idx")
    if question.type != "case":
        return question
    subs, answers = question.body.get("subs"), question.answer
    if not isinstance(subs, list) or not isinstance(answers, list) or len(answers) != len(subs):
        raise InvalidLearning("subs")
    sub = subs[sub_idx]
    if not isinstance(sub, dict) or sub.get("type") not in TYPES or sub["type"] == "case":
        raise InvalidLearning("subs")
    hints = sub.get("hints", list(question.hints))
    if not isinstance(hints, list) or len(hints) > 3 or any(not isinstance(h, str) for h in hints):
        raise InvalidLearning("hints")
    return replace(
        question,
        type=str(sub["type"]),
        body=sub,
        answer=answers[sub_idx],
        hints=tuple(str(h) for h in hints),
        explain=str(sub.get("explain") or ""),
    )


def public_body(question: Question) -> JsonObject:
    """Only fields needed to render this question. Rubrics and outcomes are private."""
    body: JsonObject = {"type": question.type}
    for key in ("q", *_PUBLIC_FIELDS[question.type]):
        if key in question.body:
            body[key] = _public_value(question.body[key])
    if question.type == "case":
        subs: list[JsonValue] = []
        for index in range(question.parts):
            sub = _part(question, index)
            subs.append({**public_body(sub), "hint_count": len(sub.hints)})
        body["subs"] = subs
    return body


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
        if not -1 <= chapter_idx <= 49:
            raise InvalidLearning("chapter_idx")
        if (
            len(hints) > 3
            or any(not h.strip() or len(h) > 200 or "\x00" in h for h in hints)
            or len(explain) > 800
            or "\x00" in explain
        ):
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
        self,
        ctx: TenantContext,
        question_id: UUID,
        approved: bool,
        expected: int,
        *,
        work: UnitOfWork | None = None,
    ) -> Question:
        question = await self.store.get_question(ctx, question_id)
        status: Literal["approved", "retired"] = "approved" if approved else "retired"
        saved = await self.store.save_question(
            ctx, replace(question, status=status), self._now(), expected=expected, work=work
        )
        old = question.source.get("replaces")
        if approved and isinstance(old, str):
            # The new version is in; the one it was made from leaves the pool.
            with suppress(LearningNotFound, LearningConflict):
                previous = await self.store.get_question(ctx, UUID(old))
                if previous.status == "approved" and previous.book_id == saved.book_id:
                    await self.store.save_question(
                        ctx,
                        replace(previous, status="retired"),
                        self._now(),
                        expected=previous.version,
                    )
        return saved

    async def start(
        self,
        ctx: TenantContext,
        kind: Literal["chapter", "comprehensive", "retry", "periodic"],
        *,
        book_id: UUID | None = None,
        chapter_idx: int | None = None,
        count: int = 8,
        allow_hints: bool = True,
        timed: bool = False,
        retry_of: UUID | None = None,
        preferred_types: tuple[str, ...] = (),
    ) -> ExamSession:
        if timed and kind != "comprehensive":
            raise InvalidLearning("timed")
        if any(t not in TYPES for t in preferred_types):
            raise InvalidLearning("preferred_types")
        if kind == "retry":
            if retry_of is None:
                raise InvalidLearning("retry_of")
            previous = await self.store.get_session(ctx, retry_of)
            if previous.state != "finished":
                raise LearningConflict(previous.version)
            # A timeout can leave an entire question or part of a case unattempted.
            full_marks = Counter(
                a.question_id
                for a in await self.store.attempts(ctx, retry_of)
                if a.final and a.score == 1
            )
            chosen = []
            for qid in previous.question_ids:
                question = await self.store.get_question(ctx, qid)
                if question.status == "approved" and full_marks[qid] < question.parts:
                    chosen.append(qid)
            book_id = previous.book_id
        else:
            if kind == "chapter":
                if book_id is None:
                    raise InvalidLearning("book_id")
                if chapter_idx is None:
                    raise InvalidLearning("chapter_idx")
                pool = await self.store.questions(ctx, book_id, chapter_idx=chapter_idx)
                chosen = [q.id for q in pool][:5]
            else:
                picked = await self.choose(
                    ctx, kind, book_id, count if kind == "comprehensive" else 6, preferred_types
                )
                if not picked and kind == "periodic":
                    raise InvalidLearning("due_questions")
                chosen = [q.id for q in picked]
        if not chosen:
            raise InvalidLearning("questions")
        config: JsonObject = {"allow_hints": allow_hints, "count": len(chosen)}
        if chapter_idx is not None and kind == "chapter":
            config["chapter_idx"] = chapter_idx
        if kind == "comprehensive":
            config["requested_count"] = count
            if timed:
                config["time_limit_seconds"] = TIME_LIMIT_SECONDS
        if kind == "comprehensive" and preferred_types:
            config["preferred_types"] = list[JsonValue](dict.fromkeys(preferred_types))
        if kind == "retry":
            config["retry_of"] = str(retry_of)
        return await self.store.save_session(
            ctx, ExamSession(self._ids(), kind, tuple(chosen[:30]), book_id, config), self._now()
        )

    async def choose(
        self,
        ctx: TenantContext,
        kind: Literal["comprehensive", "periodic"],
        book_id: UUID | None,
        count: int,
        preferred_types: tuple[str, ...] = (),
        *,
        fill: bool = False,
    ) -> list[Question]:
        """Pick questions from one book, or from every book in use when ``book_id`` is None.

        A periodic exam asks about points due for review. ``fill`` tops it up with the weakest
        other points, so a sprint has something to ask every day.
        """
        pool = await (
            self.store.all_questions(ctx) if book_id is None else self.store.questions(ctx, book_id)
        )
        levels = {m.node_id: m.level for m in await self.practice.mastery(ctx, None)}

        def weakness(q: Question) -> tuple[bool, int, str]:
            level = levels.get(q.node_id, 0) if q.node_id else 5
            return q.type not in preferred_types, level, str(q.id)

        plain = sorted((q for q in pool if q.type != "case"), key=weakness)
        if kind == "comprehensive":
            cases = [q for q in pool if q.type == "case"][:1]
            return plain[: max(1, count - len(cases))] + cases
        due = {
            n.id: i
            for i, (n, card, _) in enumerate(await self.practice.due(ctx, None, 5000))
            if card is not None
        }
        ready = [(due[q.node_id], q) for q in pool if q.node_id in due and q.node_id is not None]
        chosen = [q for _, q in sorted(ready, key=lambda pair: pair[0])][:count]
        if fill:
            taken = {q.id for q in chosen}
            chosen += [q for q in plain if q.id not in taken][: count - len(chosen)]
        return chosen

    async def open(
        self,
        ctx: TenantContext,
        kind: Literal["comprehensive", "periodic"],
        book_id: UUID | None,
        questions: list[Question],
        config: JsonObject,
    ) -> ExamSession:
        ids = tuple(q.id for q in questions[:30])
        return await self.store.save_session(
            ctx,
            ExamSession(self._ids(), kind, ids, book_id, {**config, "count": len(ids)}),
            self._now(),
        )

    async def _running(
        self,
        ctx: TenantContext,
        session_id: UUID,
        question_id: UUID,
        sub_idx: int,
        expected_tries: int | None,
        expected_hints_used: int | None,
    ) -> tuple[ExamSession, Question, Attempt | None]:
        session = await self.store.get_session(ctx, session_id)
        if question_id not in session.question_ids:
            raise LearningNotFound
        if session.state != "running" or session.remaining_seconds(self._now()) == 0:
            raise LearningConflict(session.version)
        question = _part(await self.store.get_question(ctx, question_id), sub_idx)
        current = next(
            (
                a
                for a in await self.store.attempts(ctx, session_id)
                if a.question_id == question_id and a.sub_idx == sub_idx
            ),
            None,
        )
        if (
            (current and current.final)
            or (
                expected_tries is not None
                and expected_tries != (current.submitted if current else 0)
            )
            or (
                expected_hints_used is not None
                and expected_hints_used != (current.hints_used if current else 0)
            )
        ):
            raise LearningConflict(session.version)
        return session, question, current

    async def hint(
        self,
        ctx: TenantContext,
        session_id: UUID,
        question_id: UUID,
        sub_idx: int = 0,
        *,
        expected_tries: int | None = None,
        expected_hints_used: int | None = None,
    ) -> tuple[str, int]:
        session, question, current = await self._running(
            ctx, session_id, question_id, sub_idx, expected_tries, expected_hints_used
        )
        if not session.config.get("allow_hints", True):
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
            clock=self._now,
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
        expected_tries: int | None = None,
        expected_hints_used: int | None = None,
    ) -> Result:
        _, question, current = await self._running(
            ctx, session_id, question_id, sub_idx, expected_tries, expected_hints_used
        )
        hints_used = current.hints_used if current else 0
        tries = current.submitted + 1 if current else 1
        if give_up:
            response = None
            part, feedback, points = 0.0, "看了答案，这题记 0 分", None
        else:
            graded = grade(question.type, question.body, question.answer, response)
            part, feedback, points = graded.part, graded.feedback, graded.points
        correct = part >= 1
        final = correct or give_up or tries >= 2
        points_score = score(part, hints_used, gave_up=give_up)
        attempt_id = current.id if current else self._ids()
        await self.store.save_attempt(
            ctx,
            Attempt(
                attempt_id,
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
            clock=self._now,
        )
        reveal: JsonObject | None = None
        if final:
            reveal = {"answer": question.answer, "explain": question.explain}
            if question.type == "crash" and isinstance(question.body.get("outcomes"), list):
                reveal["outcomes"] = question.body["outcomes"]
            if points is not None:
                reveal["points"] = list[JsonValue](points)
        return Result(
            round(part, 4),
            points_score,
            correct,
            final,
            feedback,
            hints_used,
            reveal,
            attempt_id=attempt_id,
            coach_gradable=not give_up and _short_target(question, sub_idx) is not None,
        )

    async def review_input(self, ctx: TenantContext, attempt_id: UUID) -> JsonObject:
        """What the coach sees to grade one short answer: the prompt, points and the answer."""
        attempt = await self.store.get_attempt(ctx, attempt_id)
        session = await self.store.get_session(ctx, attempt.session_id)
        question = await self.store.get_question(ctx, attempt.question_id)
        target = _short_target(question, attempt.sub_idx)
        if session.state != "running" or target is None or attempt.gave_up:
            raise LearningConflict(session.version)
        response = attempt.response
        if question.type == "case":
            response = response.get("response") if isinstance(response, dict) else None
        text = str(response.get("text", "")) if isinstance(response, dict) else ""
        rubric = target.get("points")
        points = [
            {"idx": i, "label": str(p.get("label", "")), "rubric": p.get("rubric", [])}
            for i, p in enumerate(rubric if isinstance(rubric, list) else [])
            if isinstance(p, dict)
        ]
        return {
            "prompt": str(target.get("q", ""))[:2000],
            "points": list[JsonValue](points),
            "rings": len(points),
            "text": text[:4000],
            "response": attempt.response,
            "tries": attempt.tries,
            "hints_used": attempt.hints_used,
        }

    async def apply_review(
        self, ctx: TenantContext, attempt_id: UUID, data: JsonObject, output: JsonObject, by: str
    ) -> Attempt:
        points = output.get("points")
        labels = data.get("points")
        if not isinstance(points, list) or not isinstance(labels, list) or not labels:
            raise InvalidLearning("points")
        tries, hints = data.get("tries"), data.get("hints_used")
        if type(tries) is not int or type(hints) is not int:
            raise InvalidLearning("submission")
        names = {int(str(p["idx"])): str(p["label"]) for p in labels if isinstance(p, dict)}
        judged = [
            {**p, "label": names.get(int(str(p["idx"])), "")} for p in points if isinstance(p, dict)
        ]
        hits = sum(1 for p in judged if p.get("covered"))
        part = round(hits / len(labels), 4)
        review: JsonObject = {
            "points": list[JsonValue](judged),
            "feedback": str(output.get("feedback", ""))[:600],
            "by": by[:80],
        }
        return await self.store.review_attempt(
            ctx,
            attempt_id,
            data.get("response"),
            part,
            score(part, hints),
            review,
            expected_submission=(tries, hints),
        )

    async def finish(self, ctx: TenantContext, session_id: UUID, expected: int) -> ExamSession:
        session = await self.store.get_session(ctx, session_id)
        if session.state != "running" or session.version != expected:
            raise LearningConflict(session.version)
        now = self._now()
        timed_out = session.remaining_seconds(now) == 0
        attempts = {
            (a.question_id, a.sub_idx): a for a in await self.store.attempts(ctx, session_id)
        }
        hints = 0
        by_node: dict[str, list[float]] = {}
        by_type: dict[str, list[float]] = {}
        by_chapter: dict[str, list[float]] = {}
        total = 0.0
        for qid in session.question_ids:
            question = await self.store.get_question(ctx, qid)
            earned_total = 0.0
            for index in range(question.parts):
                attempt = attempts.get((qid, index))
                if attempt is not None:
                    hints += attempt.hints_used
                if attempt is not None and attempt.final:
                    earned_total += attempt.score
                elif not timed_out:
                    raise LearningConflict(session.version)
            value = earned_total / question.parts
            total += value
            # Chapter numbers repeat across books, so an exam over several books names both.
            chapter = str(question.chapter_idx)
            if session.book_id is None:
                chapter = f"{question.book_id}:{chapter}"
            for bucket, key in ((by_type, question.type), (by_chapter, chapter)):
                bucket.setdefault(key, [0.0, 0.0])
                bucket[key][0] += value
                bucket[key][1] += 1
            if question.node_id is not None:
                pair = by_node.setdefault(str(question.node_id), [0.0, 0.0])
                pair[0] += value
                pair[1] += 1
        overall = round(total / len(session.question_ids), 4)
        weak = [node for node, (earned, n) in by_node.items() if earned / n < 0.7]
        node_ids = tuple(UUID(node) for node in by_node)
        history = (
            {item.node_id: item for item in await self.practice.store.reviews(ctx, node_ids)}
            if node_ids
            else {}
        )
        links = await self.practice.web.links(ctx, node_ids=node_ids) if node_ids else []
        reviews: list[ExamReview] = []
        scheduled: list[JsonValue] = []
        for node, (earned, n) in by_node.items():
            share = earned / n
            node_id = UUID(node)
            outcome = None
            if share >= 0.8 or share < 0.7:
                outcome = Evidence(
                    self._ids(),
                    node_id,
                    "exam_pass" if share >= 0.8 else "exam_fail",
                    {"session_id": str(session.id), "exam_kind": session.kind},
                    now,
                )
            rating: Rating = 3 if share >= 0.7 else 1
            previous = history.get(node_id)
            state = schedule(
                previous or ReviewState(node_id), rating, now, len(angles_of(node_id, links))
            )
            if share < 0.7:
                state = replace(state, due_at=now + timedelta(days=1))
            if state.due_at is not None:
                scheduled.append({"node_id": node, "due": state.due_at.date().isoformat()})
            reviews.append(
                ExamReview(
                    previous,
                    state,
                    Evidence(self._ids(), node_id, "review", {"rating": rating}, now),
                    outcome,
                )
            )
        report: JsonObject = {
            "score": overall,
            "minutes": TIME_LIMIT_SECONDS // 60
            if timed_out
            else max(0, round((now - (session.started_at or now)).total_seconds() / 60)),
            "timed_out": timed_out,
            "hints": hints,
            "by_node": {k: [round(v[0], 3), int(v[1])] for k, v in by_node.items()},
            "by_type": {k: [round(v[0], 3), int(v[1])] for k, v in by_type.items()},
            "by_chapter": {k: [round(v[0], 3), int(v[1])] for k, v in by_chapter.items()},
            "weak": list[JsonValue](weak),
            "scheduled": scheduled,
        }
        return await self.store.save_session(
            ctx,
            replace(session, state="finished", score=overall, report=report, finished_at=now),
            now,
            expected=expected,
            settlement=Settlement(self.practice.store, tuple(reviews), tuple(attempts.values())),
        )
