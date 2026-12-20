"""Exams: drafts need approval, two tries, hints cost, answers only with grades, evidence (L-11)."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.learning.exams import Exams
from mantle.learning.practice import Practice
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_content_protocol import Book
from mantle.substrate.learning_exam_fakes import InMemoryExamStore
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_practice_fakes import InMemoryPracticeStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Node,
    Space,
)

ME, THEM = TenantContext(UUID(int=6201)), TenantContext(UUID(int=6202))
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


async def world() -> tuple[Exams, Book, Node]:
    counter = iter(range(1, 10_000))
    ids = lambda: UUID(int=0x6200_0000 + next(counter))  # noqa: E731
    web = InMemoryLearningStore()
    content = InMemoryContentStore()
    practice_store = InMemoryPracticeStore()
    exams = Exams(
        InMemoryExamStore(),
        content,
        Practice(practice_store, web, ids, lambda: NOW),
        ids,
        lambda: NOW,
    )
    space = await web.save_space(ME, Space(ids(), "MySQL", "interview"), NOW)
    content.spaces.add((ME.user_id, space.id))
    book = await content.save_book(ME, Book(ids(), space.id, "MySQL 八股"), NOW)
    exams.store.books.add((ME.user_id, book.id))  # type: ignore[attr-defined]
    node = await web.save_node(ME, Node(ids(), "B+ 树"), NOW)
    practice_store.nodes.add((ME.user_id, node.id))
    return exams, book, node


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
