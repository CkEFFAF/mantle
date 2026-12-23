"""Exam store contract: fake and PostgreSQL (0061)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_content_protocol import Book
from mantle.substrate.learning_exam import PostgresExamStore
from mantle.substrate.learning_exam_fakes import InMemoryExamStore
from mantle.substrate.learning_exam_protocol import (
    Attempt,
    ExamReview,
    ExamSession,
    ExamStore,
    Question,
    Settlement,
)
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_practice import PostgresPracticeStore
from mantle.substrate.learning_practice_fakes import InMemoryPracticeStore
from mantle.substrate.learning_practice_protocol import Evidence, PracticeStore, ReviewState
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Node,
    Space,
)

ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 61_000 + n)


@pytest.fixture
async def exam_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.learn_spaces WHERE owner_id=ANY(%s::uuid[])",
                ([OWNER, STRANGER],),
            )
            conn.execute(
                "DELETE FROM public.learn_nodes WHERE owner_id=%s AND id=%s", (OWNER, uid(10))
            )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> tuple[object, object, ExamStore]:
    if request.param == "postgres":
        db = request.getfixturevalue("exam_db")
        return PostgresLearningStore(db), PostgresContentStore(db), PostgresExamStore(db)
    return InMemoryLearningStore(), InMemoryContentStore(), InMemoryExamStore()


async def _book(stores: tuple[object, object, ExamStore]) -> tuple[ExamStore, UUID]:
    web, content, store = stores
    space = await web.save_space(ME, Space(uid(1), "MySQL", "interview"), NOW)  # type: ignore[attr-defined]
    if isinstance(content, InMemoryContentStore):
        content.spaces.add((ME.user_id, space.id))
    book = await content.save_book(ME, Book(uid(2), space.id, "书"), NOW)  # type: ignore[attr-defined]
    if isinstance(store, InMemoryExamStore):
        store.books.add((ME.user_id, book.id))
    return store, book.id


async def test_questions_sessions_attempts_and_isolation(
    stores: tuple[object, object, ExamStore],
) -> None:
    store, book_id = await _book(stores)
    q = await store.save_question(
        ME,
        Question(
            uid(3),
            book_id,
            0,
            None,
            "single",
            {"q": "?", "options": ["a", "b"]},
            {"index": 1},
            ("h",),
        ),
        NOW,
    )
    assert await store.questions(ME, book_id) == []  # drafts are not approved
    approved = await store.save_question(ME, replace(q, status="approved"), NOW, expected=1)
    assert [x.id for x in await store.questions(ME, book_id)] == [q.id] and approved.answer == {
        "index": 1
    }
    with pytest.raises(LearningConflict):
        await store.save_question(ME, q, NOW, expected=1)
    session = await store.save_session(
        ME, ExamSession(uid(4), "chapter", (q.id,), book_id, {"allow_hints": True}), NOW
    )
    first = await store.save_attempt(
        ME, Attempt(uid(5), session.id, q.id, 0, {"index": 0}, 1, 0, False, 0, 0, NOW)
    )
    again = await store.save_attempt(
        ME, replace(first, id=uid(6), tries=2, response={"index": 1}, part=1, score=1)
    )
    assert [a.tries for a in await store.attempts(ME, session.id)] == [2] and again.score == 1
    done = await store.save_session(
        ME,
        replace(session, state="finished", score=1.0, report={"score": 1}, finished_at=NOW),
        NOW,
        expected=1,
    )
    assert done.state == "finished" and [s.id for s in await store.sessions(ME)] == [session.id]
    assert await store.sessions(THEM) == []
    for attempt in (
        store.questions(THEM, book_id),
        store.get_question(THEM, q.id),
        store.save_question(THEM, Question(uid(7), book_id, 0, None, "tf", {"q": "?"}, None), NOW),
        store.get_session(THEM, session.id),
        store.attempts(THEM, session.id),
        store.save_session(THEM, ExamSession(uid(8), "chapter", (q.id,)), NOW),
        store.save_attempt(THEM, Attempt(uid(9), session.id, q.id)),
    ):
        with pytest.raises(LearningNotFound):
            await attempt


async def test_slot_and_settlement_races_are_atomic(
    stores: tuple[object, object, ExamStore], request: pytest.FixtureRequest
) -> None:
    store, book_id = await _book(stores)
    node_id = uid(10)
    await stores[0].save_node(ME, Node(node_id, "索引"), NOW)  # type: ignore[attr-defined]
    practice: PracticeStore
    if isinstance(store, InMemoryExamStore):
        practice = InMemoryPracticeStore({(ME.user_id, node_id)})
    else:
        practice = PostgresPracticeStore(request.getfixturevalue("exam_db"))
    q = await store.save_question(
        ME,
        Question(
            uid(11),
            book_id,
            0,
            node_id,
            "tf",
            {"q": "?", "statement": "s"},
            {"value": True},
            status="approved",
        ),
        NOW,
    )
    session = await store.save_session(ME, ExamSession(uid(12), "chapter", (q.id,), book_id), NOW)
    attempt = Attempt(uid(13), session.id, q.id, 0, {"value": True}, 1, 0, False, 1, 1, NOW)
    with pytest.raises(InvalidLearning):
        await store.save_attempt(ME, replace(attempt, sub_idx=1))
    answers = await asyncio.gather(
        store.save_attempt(ME, attempt),
        store.save_attempt(ME, replace(attempt, id=uid(14))),
        return_exceptions=True,
    )
    assert sum(isinstance(a, LearningConflict) for a in answers) == 1
    assert sum(isinstance(a, Attempt) for a in answers) == 1
    assert len(await store.attempts(ME, session.id)) == 1
    snapshot = tuple(await store.attempts(ME, session.id))
    done = replace(session, state="finished", score=1.0, report={"score": 1}, finished_at=NOW)
    review = ReviewState(node_id, 2.5, 5.0, NOW, NOW, 1, 0, ({"rating": 3},))
    rating = Evidence(uid(15), node_id, "review", {"rating": 3}, NOW)
    outcome = Evidence(
        uid(16), node_id, "exam_pass", {"session_id": str(session.id), "exam_kind": "chapter"}, NOW
    )
    entry = ExamReview(None, review, rating, outcome)
    # A duplicate key on the last insert must roll the session and review back too.
    clash = replace(entry, outcome=replace(outcome, id=rating.id))
    with pytest.raises(LearningConflict):
        await store.save_session(
            ME,
            done,
            NOW,
            expected=session.version,
            settlement=Settlement(practice, (clash,), snapshot),
        )
    assert await store.get_session(ME, session.id) == session
    assert await practice.reviews(ME) == [] and await practice.evidence(ME) == []
    settlement = Settlement(practice, (entry,), snapshot)
    with pytest.raises(LearningNotFound):
        await store.save_session(THEM, done, NOW, expected=1, settlement=settlement)
    results = await asyncio.gather(
        *[store.save_session(ME, done, NOW, expected=1, settlement=settlement) for _ in range(2)],
        return_exceptions=True,
    )
    assert sum(isinstance(r, LearningConflict) for r in results) == 1
    assert sum(isinstance(r, ExamSession) for r in results) == 1
    assert await practice.reviews(ME) == [review]
    assert await practice.evidence(ME) == [rating, outcome]
    assert await practice.evidence(THEM) == [] and await practice.reviews(THEM) == []
    with pytest.raises(LearningConflict):
        await store.save_attempt(ME, replace(attempt, tries=2))
    with pytest.raises(LearningConflict):
        await store.save_session(ME, done, NOW, expected=2)


async def test_time_bound_writes_and_settlement_recheck_slots_under_session_lock(
    stores: tuple[object, object, ExamStore], request: pytest.FixtureRequest
) -> None:
    store, book_id = await _book(stores)
    practice: PracticeStore
    if isinstance(store, InMemoryExamStore):
        practice = InMemoryPracticeStore()
    else:
        practice = PostgresPracticeStore(request.getfixturevalue("exam_db"))
    q = await store.save_question(
        ME,
        Question(
            uid(20),
            book_id,
            0,
            None,
            "tf",
            {"q": "?", "statement": "s"},
            {"value": True},
            ("h",),
            status="approved",
        ),
        NOW,
    )
    clock = FakeClock(NOW)
    session = await store.save_session(
        ME,
        ExamSession(uid(21), "comprehensive", (q.id,), book_id, {"time_limit_seconds": 1200}),
        NOW,
    )
    # The same slot changed without changing the version or row count. A stale
    # report must not erase the final valid answer that just won the write lock.
    first = await store.save_attempt(
        ME,
        Attempt(uid(22), session.id, q.id, response={"value": False}, created_at=NOW),
        clock=clock.now,
    )
    clock.advance(timedelta(minutes=20) - timedelta(microseconds=1))
    final = await store.save_attempt(
        ME,
        replace(first, tries=2, response={"value": True}, part=1, score=1),
        clock=clock.now,
    )
    clock.advance(timedelta(microseconds=1))
    done = replace(session, state="finished", score=0, report={"score": 0}, finished_at=clock.now())
    for stale in ((), (first,)):
        with pytest.raises(LearningConflict):
            await store.save_session(
                ME, done, clock.now(), expected=1, settlement=Settlement(practice, (), stale)
            )
        assert await store.get_session(ME, session.id) == session
        assert await store.attempts(ME, session.id) == [final]
    saved = await store.save_session(
        ME,
        replace(done, score=1, report={"score": 1}),
        clock.now(),
        expected=1,
        settlement=Settlement(practice, (), (final,)),
    )
    assert saved.state == "finished" and saved.score == 1

    # Even a request carrying a pre-deadline creation time cannot write a new
    # slot once the injected clock reaches the deadline under the session lock.
    late = await store.save_session(ME, replace(session, id=uid(23)), NOW)
    for slot in (
        Attempt(uid(24), late.id, q.id, response={"value": True}, part=1, score=1, created_at=NOW),
        Attempt(uid(25), late.id, q.id, hints_used=1, created_at=NOW),
    ):
        with pytest.raises(LearningConflict):
            await store.save_attempt(ME, slot, clock=clock.now)
        with pytest.raises(LearningConflict):
            await store.save_attempt(ME, slot)
    assert await store.attempts(ME, late.id) == []


async def test_coach_review_rescores_only_the_same_open_answer(
    stores: tuple[object, object, ExamStore],
) -> None:
    store, book_id = await _book(stores)
    q = await store.save_question(
        ME,
        Question(
            uid(20),
            book_id,
            0,
            None,
            "short",
            {"q": "?", "points": [{"label": "IO", "rubric": ["IO"]}]},
            {},
            status="approved",
        ),
        NOW,
    )
    session = await store.save_session(
        ME, ExamSession(uid(21), "chapter", (q.id,), book_id, {"allow_hints": True}), NOW
    )
    answer = {"text": "读盘少"}
    first = await store.save_attempt(
        ME, Attempt(uid(22), session.id, q.id, 0, answer, 1, created_at=NOW)
    )
    assert await store.get_attempt(ME, first.id) == first
    with pytest.raises(LearningNotFound):
        await store.get_attempt(THEM, first.id)
    with pytest.raises(LearningConflict):
        await store.review_attempt(THEM, first.id, answer, 1.0, 1.0, {"by": "x"})
    with pytest.raises(LearningConflict):
        await store.review_attempt(ME, first.id, {"text": "别的"}, 1.0, 1.0, {"by": "x"})
    with pytest.raises(LearningConflict):
        await store.review_attempt(
            ME, first.id, answer, 1.0, 1.0, {"by": "x"}, expected_submission=(1, 1)
        )
    reviewed = await store.review_attempt(ME, first.id, answer, 0.5, 0.5, {"by": "教练"})
    assert (reviewed.part, reviewed.score, reviewed.review) == (0.5, 0.5, {"by": "教练"})
    again = await store.save_attempt(
        ME, replace(reviewed, tries=2, response={"text": "新"}, part=0, score=0, review=None)
    )
    assert again.review is None
    await store.save_session(
        ME,
        replace(session, state="finished", score=0.0, report={}, finished_at=NOW),
        NOW,
        expected=1,
    )
    with pytest.raises(LearningConflict):
        await store.review_attempt(ME, first.id, {"text": "新"}, 1.0, 1.0, {"by": "x"})
