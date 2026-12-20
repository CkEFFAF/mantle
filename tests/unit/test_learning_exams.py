"""Exams: drafts need approval, two tries, hints cost, answers only with grades, evidence (L-11)."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.learning.exams import Exams, public_body
from mantle.learning.practice import Practice, interview_recap, level_of
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_content_protocol import Book
from mantle.substrate.learning_exam_fakes import InMemoryExamStore
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_practice_fakes import InMemoryPracticeStore
from mantle.substrate.learning_practice_protocol import Evidence, Interview, ReviewState
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Link,
    LinkType,
    Node,
    Space,
)

ME, THEM = TenantContext(UUID(int=6201)), TenantContext(UUID(int=6202))
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


async def world(clock: FakeClock | None = None) -> tuple[Exams, Book, Node]:
    counter = iter(range(1, 10_000))

    def ids() -> UUID:
        return UUID(int=0x6200_0000 + next(counter))

    web = InMemoryLearningStore()
    content = InMemoryContentStore()
    practice_store = InMemoryPracticeStore()
    now = (clock or FakeClock(NOW)).now
    exams = Exams(
        InMemoryExamStore(),
        content,
        Practice(practice_store, web, ids, now),
        ids,
        now,
    )
    space = await web.save_space(ME, Space(ids(), "MySQL", "interview"), NOW)
    content.spaces.add((ME.user_id, space.id))
    book = await content.save_book(ME, Book(ids(), space.id, "MySQL 八股"), NOW)
    exams.store.books.add((ME.user_id, book.id))  # type: ignore[attr-defined]
    node = await web.save_node(ME, Node(ids(), "B+ 树"), NOW)
    practice_store.nodes.add((ME.user_id, node.id))
    return exams, book, node


async def test_limit_is_opt_in_for_comprehensive_only_and_freezes_on_submission() -> None:
    clock = FakeClock(NOW)
    exams, book, _ = await world(clock)
    q = await exams.add_question(
        ME, book.id, 0, "tf", {"q": "?", "statement": "s"}, {"value": True}, hints=("h",)
    )
    await exams.set_status(ME, q.id, True, 1)
    for kind in ("chapter", "retry", "periodic"):
        with pytest.raises(InvalidLearning, match="timed"):
            await exams.start(ME, kind, book_id=book.id, chapter_idx=0, timed=True)
    untimed = await exams.start(ME, "comprehensive", book_id=book.id)
    assert "time_limit_seconds" not in untimed.config
    timed = await exams.start(ME, "comprehensive", book_id=book.id, timed=True)
    assert timed.config["time_limit_seconds"] == 1200
    assert timed.remaining_seconds(clock.now()) == 1200
    clock.advance(timedelta(seconds=120, microseconds=1))
    await exams.answer(ME, timed.id, q.id, {"value": True})
    completed = await exams.finish(ME, timed.id, timed.version)
    assert completed.report and completed.report["timed_out"] is False
    assert completed.report["minutes"] == 2 and completed.score == 1
    clock.advance(timedelta(days=1))
    assert completed.remaining_seconds(clock.now()) == 1080
    assert untimed.remaining_seconds(clock.now()) is None
    with pytest.raises(LearningConflict):
        await exams.finish(ME, untimed.id, 1)
    assert await exams.hint(ME, untimed.id, q.id) == ("h", 1)
    await exams.answer(ME, untimed.id, q.id, {"value": True})
    normal = await exams.finish(ME, untimed.id, 1)
    assert normal.report and normal.report["timed_out"] is False


async def test_deadline_requires_explicit_finish_and_retries_incomplete_questions() -> None:
    clock = FakeClock(NOW)
    exams, book, node = await world(clock)
    missed = await exams.add_question(
        ME,
        book.id,
        0,
        "tf",
        {"q": "?", "statement": "s"},
        {"value": True},
        node_id=node.id,
        hints=("h",),
    )
    hinted = await exams.add_question(
        ME, book.id, 1, "tf", {"q": "?", "statement": "s"}, {"value": True}, hints=("h", "h2")
    )
    partial = await exams.add_question(
        ME, book.id, 2, "multi", {"q": "?", "options": ["a", "b", "c"]}, {"indices": [0, 1]}
    )
    solved = await exams.add_question(
        ME, book.id, 3, "tf", {"q": "?", "statement": "s"}, {"value": True}
    )
    case = await exams.add_question(
        ME,
        book.id,
        4,
        "case",
        {
            "q": "?",
            "scenario": "s",
            "subs": [
                {"type": "tf", "q": "1", "statement": "a"},
                {"type": "tf", "q": "2", "statement": "b"},
            ],
        },
        [{"value": True}, {"value": False}],
    )
    for q in (missed, hinted, partial, solved, case):
        await exams.set_status(ME, q.id, True, q.version)
    run = await exams.start(ME, "comprehensive", book_id=book.id, timed=True)
    assert await exams.hint(ME, run.id, hinted.id) == ("h", 1)
    result = await exams.answer(ME, run.id, partial.id, {"indices": [0]})
    assert result.score == 0.5 and not result.final
    await exams.answer(ME, run.id, case.id, {"value": True}, sub_idx=0)
    clock.advance(timedelta(minutes=20) - timedelta(microseconds=1))
    assert run.remaining_seconds(clock.now()) == 1
    assert (await exams.answer(ME, run.id, solved.id, {"value": True})).score == 1
    with pytest.raises(LearningConflict):
        await exams.finish(ME, run.id, run.version)
    snapshot = await exams.store.attempts(ME, run.id)
    clock.advance(timedelta(microseconds=1))
    assert run.remaining_seconds(clock.now()) == 0
    for write in (
        exams.answer(ME, run.id, missed.id, {"value": True}),
        exams.answer(ME, run.id, case.id, None, sub_idx=1, give_up=True),
        exams.answer(ME, run.id, partial.id, {"indices": [0, 1]}),
        exams.hint(ME, run.id, hinted.id),
        exams.hint(ME, run.id, missed.id),
    ):
        with pytest.raises(LearningConflict):
            await write
    with pytest.raises(LearningNotFound):
        await exams.finish(THEM, run.id, run.version)
    assert await exams.store.get_session(ME, run.id) == run
    assert await exams.practice.store.evidence(ME) == []
    clock.advance(timedelta(hours=1))
    done = await exams.finish(ME, run.id, run.version)
    assert done.finished_at == clock.now() and done.score == 0.3
    assert done.report and done.report["timed_out"] is True
    assert done.report["hints"] == 1 and done.report["minutes"] == 20
    assert done.report["by_node"] == {str(node.id): [0.0, 1]}
    assert done.report["by_type"] == {"tf": [1.0, 3], "multi": [0.0, 1], "case": [0.5, 1]}
    assert done.report["weak"] == [str(node.id)]
    assert await exams.store.attempts(ME, run.id) == snapshot
    assert sorted(e.kind for e in await exams.practice.store.evidence(ME)) == [
        "exam_fail",
        "review",
    ]
    assert (await exams.practice.store.reviews(ME))[0].due_at == clock.now() + timedelta(days=1)
    with pytest.raises(LearningConflict):
        await exams.finish(ME, run.id, run.version)
    retry = await exams.start(ME, "retry", retry_of=run.id)
    assert retry.remaining_seconds(clock.now()) is None
    assert set(retry.question_ids) == {missed.id, hinted.id, partial.id, case.id}


async def test_session_flow() -> None:
    exams, book, node = await world()
    single = await exams.add_question(
        ME,
        book.id,
        0,
        "single",
        {"q": "InnoDB 索引用什么？", "options": ["哈希", "B+ 树"]},
        {"index": 1},
        node_id=node.id,
        hints=("想想范围查询",),
        explain="B+ 树叶子有序",
    )
    order = await exams.add_question(
        ME,
        book.id,
        0,
        "order",
        {"q": "排序", "items": ["根", "叶子", "链表"]},
        {"order": [0, 1, 2]},
        node_id=node.id,
    )
    with pytest.raises(InvalidLearning):
        await exams.start(ME, "chapter", book_id=book.id, chapter_idx=0)  # drafts are not used yet
    await exams.set_status(ME, single.id, True, single.version)
    await exams.set_status(ME, order.id, True, order.version)
    session = await exams.start(ME, "chapter", book_id=book.id, chapter_idx=0)
    assert set(session.question_ids) == {single.id, order.id}
    hint, used = await exams.hint(ME, session.id, single.id)
    assert hint == "想想范围查询" and used == 1
    with pytest.raises(InvalidLearning):
        await exams.hint(ME, session.id, single.id)  # only one hint written
    wrong = await exams.answer(ME, session.id, single.id, {"index": 0})
    assert not wrong.final and wrong.reveal is None
    right = await exams.answer(ME, session.id, single.id, {"index": 1})
    assert (
        right.final
        and right.score == pytest.approx(0.85)
        and right.reveal
        and right.reveal["explain"] == "B+ 树叶子有序"
    )
    with pytest.raises(LearningConflict):
        await exams.answer(ME, session.id, single.id, {"index": 1})
    gave = await exams.answer(ME, session.id, order.id, None, give_up=True)
    assert gave.final and gave.score == 0
    done = await exams.finish(ME, session.id, session.version)
    assert done.state == "finished" and done.report and done.report["weak"] == [str(node.id)]
    kinds = [e.kind for e in await exams.practice.store.evidence(ME)]
    assert "exam_fail" in kinds and "review" in kinds
    retry = await exams.start(ME, "retry", retry_of=session.id)
    assert set(retry.question_ids) == {single.id, order.id}  # both were below full marks
    with pytest.raises(LearningConflict):
        await exams.answer(ME, session.id, order.id, {"order": [0, 1, 2]})  # finished


async def test_chapter_and_comprehensive_passes_replace_different_checks() -> None:
    exams, book, node = await world()
    q = await exams.add_question(
        ME, book.id, 0, "tf", {"q": "?", "statement": "s"}, {"value": True}, node_id=node.id
    )
    await exams.set_status(ME, q.id, True, q.version)
    for kind in ("chapter", "comprehensive"):
        exam = await exams.start(ME, kind, book_id=book.id, chapter_idx=0)
        await exams.answer(ME, exam.id, q.id, {"value": True})
        await exams.finish(ME, exam.id, exam.version)
    results = [e for e in await exams.practice.store.evidence(ME) if e.kind == "exam_pass"]
    assert len(results) == 2
    chapter = next(e for e in results if e.ref.get("exam_kind") == "chapter")
    comp = next(e for e in results if e.ref.get("exam_kind") == "comprehensive")
    link_types: tuple[LinkType, ...] = ("pre", "cause", "part", "ana", "con", "ex")
    links = [
        Link(UUID(int=10 + i), node.id, UUID(int=50 + i), kind) for i, kind in enumerate(link_types)
    ]
    review = ReviewState(node.id, stability=5, last_review_at=NOW, reps=2)
    talk = Evidence(UUID(int=800), node.id, "interview_pass")
    old = Evidence(UUID(int=801), node.id, "exam_pass", {"session_id": str(exam.id)})
    assert level_of(node.id, links, [old], review, NOW).level == 1
    assert level_of(node.id, links, [comp], review, NOW).level == 1
    assert level_of(node.id, links, [chapter], review, NOW).level == 2
    assert level_of(node.id, links, [chapter, talk], review, NOW).level == 3
    assert level_of(node.id, links, [chapter, comp, comp], review, NOW).level == 3
    assert level_of(node.id, links, [chapter, comp, talk], review, NOW).level == 4


def test_interview_recap_is_withheld_until_finished_and_omits_answer_text() -> None:
    from dataclasses import replace

    a, b = UUID(int=1), UUID(int=2)
    interview = Interview(
        UUID(int=3),
        a,
        "问题",
        ({"node_id": str(a), "text": "先看" + "原因" * 100}, {"node_id": str(b), "text": "结论"}),
        turns=({"a": "不要包含我的回答"},),
        covered=(0,),
    )
    assert interview_recap(interview) == ("", [])
    summary, gaps = interview_recap(replace(interview, finished_at=NOW))
    assert summary.startswith("先看") and summary.endswith("结论")
    assert "回答" not in summary and len(summary) <= 120
    assert gaps == [b]


async def test_no_hints_and_other_accounts() -> None:
    exams, book, node = await world()
    q = await exams.add_question(
        ME, book.id, 0, "tf", {"q": "?", "statement": "s"}, {"value": True}, hints=("h",)
    )
    await exams.set_status(ME, q.id, True, q.version)
    strict = await exams.start(ME, "comprehensive", book_id=book.id, allow_hints=False)
    with pytest.raises(LearningConflict):
        await exams.hint(ME, strict.id, q.id)
    for attempt in (
        exams.start(THEM, "comprehensive", book_id=book.id),
        exams.answer(THEM, strict.id, q.id, {"value": True}),
        exams.add_question(THEM, book.id, 0, "tf", {"q": "?", "statement": "s"}, {"value": True}),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
    with pytest.raises(InvalidLearning):
        await exams.add_question(
            ME, book.id, 0, "single", {"q": "?", "options": ["a"]}, {"index": 0}
        )


async def test_hint_only_slots_wrong_attempt_and_early_or_repeated_submission() -> None:
    exams, book, node = await world()
    q = await exams.add_question(
        ME,
        book.id,
        0,
        "tf",
        {"q": "?", "statement": "s"},
        {"value": True},
        hints=("h1", "h2"),
        node_id=node.id,
    )
    await exams.set_status(ME, q.id, True, 1)
    run = await exams.start(ME, "chapter", book_id=book.id, chapter_idx=0)
    for action in (
        exams.hint(ME, run.id, q.id, 1),
        exams.answer(ME, run.id, q.id, None, sub_idx=1, give_up=True),
        exams.answer(ME, run.id, q.id, None),
        exams.answer(ME, run.id, q.id, {"value": 1}),
    ):
        with pytest.raises(InvalidLearning):
            await action
    assert await exams.store.attempts(ME, run.id) == []
    hint = await exams.hint(ME, run.id, q.id, expected_tries=0, expected_hints_used=0)
    assert hint == ("h1", 1)
    with pytest.raises(LearningConflict):
        await exams.hint(ME, run.id, q.id, expected_hints_used=0)
    (slot,) = await exams.store.attempts(ME, run.id)
    assert slot.submitted == 0 and not slot.final
    with pytest.raises(LearningConflict):
        await exams.finish(ME, run.id, 1)
    with pytest.raises(LearningConflict):
        await exams.start(ME, "retry", retry_of=run.id)
    results = await asyncio.gather(
        *[
            exams.answer(
                ME, run.id, q.id, {"value": False}, expected_tries=0, expected_hints_used=1
            )
            for _ in range(2)
        ],
        return_exceptions=True,
    )
    assert sum(isinstance(r, LearningConflict) for r in results) == 1
    with pytest.raises(LearningConflict):
        await exams.finish(ME, run.id, 1)
    assert await exams.practice.store.evidence(ME) == []
    graded = await exams.answer(
        ME, run.id, q.id, {"value": True}, expected_tries=1, expected_hints_used=1
    )
    assert graded.score == 0.85 and graded.final
    with pytest.raises(LearningConflict):
        await exams.finish(ME, run.id, 2)
    assert await exams.practice.store.reviews(ME) == []
    completed = await asyncio.gather(
        *[exams.finish(ME, run.id, 1) for _ in range(2)], return_exceptions=True
    )
    assert sum(isinstance(r, LearningConflict) for r in completed) == 1
    session = await exams.store.get_session(ME, run.id)
    assert session.report and session.report["hints"] == 1 and session.score == 0.85
    assert sorted(e.kind for e in await exams.practice.store.evidence(ME)) == [
        "exam_pass",
        "review",
    ]
    assert (await exams.practice.store.reviews(ME))[0].reps == 1


async def test_case_hints_and_reveals_are_isolated_and_every_subquestion_counts() -> None:
    exams, book, node = await world()
    outcomes = ["private-1", "private-2", "private-3"]
    case = await exams.add_question(
        ME,
        book.id,
        0,
        "case",
        {
            "q": "?",
            "scenario": "s",
            "subs": [
                {
                    "q": "?",
                    "type": "crash",
                    "steps": ["A", "B"],
                    "outcomes": [*outcomes],
                    "explain": "private-crash",
                    "hints": ["private-hint"],
                },
                {
                    "q": "?",
                    "type": "short",
                    "points": [{"label": "private-label", "rubric": ["private-key"]}],
                },
            ],
        },
        [{"gap": 1}, None],
        node_id=node.id,
        hints=("private-general",),
        explain="private-full",
    )
    assert "private-" not in str(public_body(case))
    await exams.set_status(ME, case.id, True, 1)
    run = await exams.start(ME, "chapter", book_id=book.id, chapter_idx=0)
    with pytest.raises(InvalidLearning):
        await exams.answer(ME, run.id, case.id, None, sub_idx=2, give_up=True)
    assert await exams.hint(ME, run.id, case.id) == ("private-hint", 1)
    result = await exams.answer(ME, run.id, case.id, {"gap": 1})
    assert result.final and result.score == 0.85
    assert result.reveal == {"answer": {"gap": 1}, "explain": "private-crash", "outcomes": outcomes}
    for action in (
        exams.finish(ME, run.id, 1),
        exams.hint(ME, run.id, case.id),
        exams.answer(ME, run.id, case.id, {"gap": 1}),
    ):
        with pytest.raises(LearningConflict):
            await action
    assert await exams.hint(ME, run.id, case.id, 1) == ("private-general", 1)
    give = await exams.answer(ME, run.id, case.id, None, sub_idx=1, give_up=True)
    assert give.final and give.score == 0
    with pytest.raises(LearningConflict):
        await exams.answer(ME, run.id, case.id, {"text": "private-key"}, sub_idx=1)
    done = await exams.finish(ME, run.id, 1)
    assert done.score == 0.425 and done.report and done.report["hints"] == 2
    assert done.report["by_type"] == {"case": [0.425, 1]}


async def test_periodic_requires_due_cards_and_comprehensive_preferences_are_soft() -> None:
    exams, book, node = await world()
    for _ in range(7):
        q = await exams.add_question(
            ME, book.id, 0, "tf", {"q": "?", "statement": "x"}, {"value": True}, node_id=node.id
        )
        await exams.set_status(ME, q.id, True, 1)
    single = await exams.add_question(
        ME, book.id, 1, "single", {"q": "?", "options": ["x", "y"]}, {"index": 0}
    )
    await exams.set_status(ME, single.id, True, 1)
    with pytest.raises(LearningNotFound):
        await exams.start(THEM, "periodic", book_id=book.id)
    with pytest.raises(InvalidLearning, match="due_questions"):
        await exams.start(ME, "periodic", book_id=book.id)
    await exams.practice.enqueue(ME, node.id)
    weekly = await exams.start(ME, "periodic", book_id=book.id)
    assert len(weekly.question_ids) == 6 and single.id not in weekly.question_ids
    comp = await exams.start(
        ME, "comprehensive", book_id=book.id, count=4, preferred_types=("single",)
    )
    assert len(comp.question_ids) == 4 and comp.question_ids[0] == single.id
    assert comp.config["preferred_types"] == ["single"]
    with pytest.raises(InvalidLearning, match="preferred_types"):
        await exams.start(ME, "comprehensive", book_id=book.id, preferred_types=("unknown",))


async def test_public_hot_figure_filters_embedded_answers() -> None:
    exams, book, _ = await world()
    q = await exams.add_question(
        ME,
        book.id,
        0,
        "hot",
        {
            "q": "?",
            "figure": {"nodes": [{"id": "x", "answer": "secret"}]},
            "selectable": ["x", "y"],
            "points_answer": "secret",
            "explain": "secret",
            "hints": ["secret"],
        },
        {"ids": ["x"]},
    )
    assert public_body(q) == {
        "q": "?",
        "type": "hot",
        "figure": {"nodes": [{"id": "x"}]},
        "selectable": ["x", "y"],
    }
