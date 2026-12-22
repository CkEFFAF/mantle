"""Recurring exams: when they come round, what they ask, and what the queue may do (L-11)."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest
from test_learning_exams import ME, NOW, THEM, world

from mantle.core.fakes import FakeClock
from mantle.learning.exam_plans import ExamPlans, next_due, occurrence
from mantle.learning.exams import Exams
from mantle.substrate.learning_content_protocol import Book
from mantle.substrate.learning_exam_plans_fakes import InMemoryExamPlanStore
from mantle.substrate.learning_exam_plans_protocol import ExamPlan
from mantle.substrate.learning_practice_protocol import ReviewState
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Node,
)

SHANGHAI = "Asia/Shanghai"


def plan(kind: str = "quiz", **values: object) -> ExamPlan:
    base = ExamPlan(UUID(int=1), "quiz", True, "20:00", SHANGHAI)
    return replace(base, kind=kind, **values)  # type: ignore[arg-type]


def test_occurrences_follow_the_local_clock() -> None:
    # NOW is Sunday 2026-12-20 10:00 in Shanghai.
    assert next_due(plan(weekday=6), NOW) == datetime(2026, 12, 20, 12, tzinfo=UTC)
    after = datetime(2026, 12, 20, 12, tzinfo=UTC)
    assert next_due(plan(weekday=6), after) == after + timedelta(days=7)
    assert next_due(plan(), after) == after + timedelta(days=1)
    assert next_due(plan("monthly"), after) == datetime(2027, 1, 1, 12, tzinfo=UTC)
    assert next_due(plan(enabled=False), NOW) is None
    # 08:00 in New York moves by an hour in UTC when daylight saving starts.
    spring = plan(time_zone="America/New_York", at_time="08:00")
    assert next_due(spring, datetime(2026, 3, 7, 14, tzinfo=UTC)) == datetime(
        2026, 3, 8, 12, tzinfo=UTC
    )


def test_a_sprint_ends_before_its_date_with_one_exam_two_days_ahead() -> None:
    sprint = plan("sprint", book_id=UUID(int=2), target_date=date(2026, 12, 24))
    asked, at = [], NOW
    while (found := next_due(sprint, at)) is not None:
        asked.append((found.astimezone().day, occurrence(sprint, found)[0]))
        at = found
    assert asked == [
        (20, "periodic"),
        (21, "periodic"),
        (22, "comprehensive"),
        (23, "periodic"),
    ]


async def plans(clock: FakeClock) -> tuple[ExamPlans, InMemoryExamPlanStore, Exams, Book, Node]:
    exams, book, node = await world(clock)
    numbers = iter(range(1, 1000))
    store = InMemoryExamPlanStore(exams.store.books)  # type: ignore[attr-defined]
    service = ExamPlans(store, exams, lambda: UUID(int=0x6400_0000 + next(numbers)), clock.now)
    return service, store, exams, book, node


async def question(exams: Exams, book: Book, node: Node | None, chapter: int = 0) -> UUID:
    made = await exams.add_question(
        ME,
        book.id,
        chapter,
        "tf",
        {"q": "?", "statement": "s"},
        {"value": True},
        node_id=node.id if node else None,
    )
    await exams.set_status(ME, made.id, True, 1)
    return made.id


async def make_due(exams: Exams, node: Node) -> None:
    state = ReviewState(node.id, reps=1, due_at=NOW - timedelta(days=1), last_review_at=NOW)
    await exams.practice.store.save_review(ME, state)


async def test_validation_and_versions() -> None:
    service, store, _, book, _ = await plans(FakeClock(NOW))
    ok = {"enabled": True, "at_time": "20:00", "time_zone": SHANGHAI}
    for kind, values, field in (
        ("quiz", {"weekday": 7}, "weekday"),
        ("quiz", {"book_id": book.id}, "book_id"),
        ("monthly", {"weekday": 1}, "weekday"),
        ("monthly", {"minutes": 7}, "minutes"),
        ("sprint", {}, "book_id"),
        ("sprint", {"book_id": book.id}, "target_date"),
        ("sprint", {"book_id": book.id, "target_date": date(2026, 12, 20)}, "target_date"),
        ("sprint", {"book_id": book.id, "target_date": date(2028, 1, 1)}, "target_date"),
        ("quiz", {"time_zone": "Mars/Base"}, "time_zone"),
    ):
        with pytest.raises(InvalidLearning, match=field):
            await service.save(ME, kind, **{**ok, **values})  # type: ignore[arg-type]
    with pytest.raises(LearningNotFound):
        await service.save(
            ME,
            "sprint",
            book_id=UUID(int=9),
            target_date=date(2026, 12, 30),
            **ok,  # type: ignore[arg-type]
        )
    made = await service.save(ME, "quiz", **ok)  # type: ignore[arg-type]
    with pytest.raises(LearningConflict):
        await service.save(ME, "quiz", **ok)  # type: ignore[arg-type]
    off = await service.save(ME, "quiz", expected=1, **{**ok, "enabled": False})  # type: ignore[arg-type]
    assert off.id == made.id and off.version == 2 and off.next_due_at is None
    assert len(store.jobs) == 1 and await store.list_plans(THEM) == []


async def test_a_due_quiz_spans_books_waits_for_the_user_and_fires_once() -> None:
    clock = FakeClock(NOW)
    service, store, exams, book, node = await plans(clock)
    other = await exams.content.save_book(ME, Book(UUID(int=0x66), book.space_id, "另一本"), NOW)
    exams.store.books.add((ME.user_id, other.id))  # type: ignore[attr-defined]
    first, second = await question(exams, book, node), await question(exams, other, node)
    await question(exams, book, None)  # Not tied to a due point, so a quiz leaves it out.
    made = await service.save(ME, "quiz", enabled=True, at_time="20:00", time_zone=SHANGHAI)
    (job,) = store.jobs
    fired = (made.id, int(job.payload["version"]), int(job.payload["at"]))
    clock.advance(job.run_after - NOW)

    # Nothing is due yet: the plan moves on without bothering the user.
    assert await service.fire(ME, *fired)
    quiet = await store.get_plan(ME, made.id)
    assert quiet.due_at is None and quiet.next_due_at == job.run_after + timedelta(days=1)
    assert not await service.fire(ME, *fired)

    await make_due(exams, node)
    job = store.jobs[-1]
    clock.advance(timedelta(days=3))  # The worker was down for three days.
    again = (made.id, int(job.payload["version"]), int(job.payload["at"]))
    assert await service.fire(ME, *again)
    waiting = await store.get_plan(ME, made.id)
    assert waiting.due_count == 2 and waiting.due_at == job.run_after
    assert waiting.next_due_at is not None and waiting.next_due_at > clock.now()
    with pytest.raises(LearningNotFound):
        await service.start(THEM, made.id)

    session = await service.start(ME, made.id)
    assert session.book_id is None and set(session.question_ids) == {first, second}
    assert (await store.get_plan(ME, made.id)).due_at is None
    for key in session.question_ids:
        await exams.answer(ME, session.id, key, {"value": True})
    report = (await exams.finish(ME, session.id, session.version)).report
    # Both are chapter 0, of different books.
    assert report and set(report["by_chapter"]) == {f"{book.id}:0", f"{other.id}:0"}  # type: ignore[arg-type]


async def test_an_edit_or_archived_book_changes_what_a_queued_occurrence_does() -> None:
    clock = FakeClock(NOW)
    service, store, exams, book, _ = await plans(clock)
    asked = await question(exams, book, None)
    values = {"at_time": "20:00", "time_zone": SHANGHAI}
    old = await service.save(ME, "monthly", enabled=True, **values)  # type: ignore[arg-type]
    await service.save(ME, "monthly", enabled=True, expected=1, **values)  # type: ignore[arg-type]
    stale, current = store.jobs
    assert not await service.fire(ME, old.id, 1, int(stale.payload["at"]))
    # A sprint has something to ask even when nothing is due.
    sprint = await service.save(
        ME,
        "sprint",
        enabled=True,
        book_id=book.id,
        target_date=date(2026, 12, 30),
        **values,  # type: ignore[arg-type]
    )
    assert (await service.start(ME, sprint.id)).question_ids == (asked,)
    exams.store.archived.add((ME.user_id, book.id))  # type: ignore[attr-defined]
    with pytest.raises(InvalidLearning, match="due_questions"):
        await service.start(ME, old.id)
    clock.advance(current.run_after - NOW)
    assert await service.fire(ME, old.id, 2, int(current.payload["at"]))
    assert (await store.get_plan(ME, old.id)).due_count == 0
