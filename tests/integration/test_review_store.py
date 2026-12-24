"""One open council per content, fenced by its version; every seat has its own task (0111)."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

import pytest
from test_duty_store import ALICE, BOB, BOT, FOREIGN, NOW, OTHER
from test_duty_store import pg_duties as pg_duties
from test_duty_store import task_db as task_db

from mantle.core.protocol import JsonObject
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import OPINION, DutyConflict, DutyResult, DutyTask
from mantle.substrate.reviews import PostgresReviewStore
from mantle.substrate.reviews_fakes import InMemoryReviewStore
from mantle.substrate.reviews_protocol import (
    MAX_LENSES,
    Council,
    InvalidReview,
    Lens,
    ReviewConflict,
    ReviewNotFound,
    ReviewStore,
    Seat,
)

SCOPE = f"user:{ALICE.user_id}/project:lab"
SUBJECT = UUID(int=73000)
OUTPUT: JsonObject = {"opinions": [{"quote": "先验", "start": 0, "end": 2}]}


def uid(n: int) -> UUID:
    return UUID(int=73000 + n)


def council(n: int = 1, at: datetime = NOW) -> Council:
    return Council(
        uid(n), SCOPE, "research_draft", SUBJECT, 1, "先验", "先验 <b>", "整理", BOT, at, at
    )


def seat(n: int, bot: UUID = BOT, task: UUID | None = None) -> Seat:
    return Seat(uid(n), f"视角{n}", "看什么", "为什么", bot, task)


def task(n: int, bot: UUID = BOT) -> DutyTask:
    return DutyTask(uid(n), bot, OPINION, {"project": SCOPE}, {"content": "先验"}, NOW)


@dataclass
class World:
    store: ReviewStore
    db: Database | None

    async def finish(
        self, n: int, status: DutyResult, output: JsonObject | None, now: datetime
    ) -> None:
        if self.db is None:
            assert isinstance(self.store, InMemoryReviewStore)
            return self.store.finish(uid(n), status, now, output)
        duties = PostgresDutyStore(self.db)
        await duties.claim(ALICE, uid(n), uid(900), now)
        await duties.finish(ALICE, uid(n), uid(900), status, output, now)

    async def redone(self, n: int, subject: UUID | None) -> None:
        """The duty that makes the change ends, with a new version or without one."""
        if self.db is None:
            assert isinstance(self.store, InMemoryReviewStore)
            return self.store.arrive(ALICE, uid(n), subject)
        await self.finish(
            n,
            "done" if subject else "failed",
            {"draft_id": str(subject)} if subject else None,
            NOW,
        )

    async def change(self, n: int) -> None:
        if self.db is not None:
            again = DutyTask(uid(n), BOT, "learning.visual", {"space_id": str(uid(80))}, {}, NOW)
            duties = PostgresDutyStore(self.db)
            await duties.assign(ALICE, "learning.visual", BOT, NOW)
            await duties.create(ALICE, again)

    async def claim(self, n: int) -> None:
        if self.db is None:
            assert isinstance(self.store, InMemoryReviewStore)
            return self.store.finish(uid(n), "running", NOW)
        await PostgresDutyStore(self.db).claim(ALICE, uid(n), uid(900), NOW)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def world(request: pytest.FixtureRequest) -> World:
    if request.param == "fake":
        store = InMemoryReviewStore({ALICE.user_id: {BOT, OTHER}, BOB.user_id: {FOREIGN}})
        return World(store, None)
    request.getfixturevalue("pg_duties")
    db: Database = request.getfixturevalue("task_db")
    clean: Callable[[], None] = request.getfixturevalue("clean_reviews")
    clean()
    return World(PostgresReviewStore(db), db)


@pytest.fixture
def clean_reviews(request: pytest.FixtureRequest) -> Callable[[], None]:
    import psycopg
    from conftest import psycopg_url

    admin = psycopg_url(request.getfixturevalue("migrated_database").admin)

    def clean() -> None:
        owners = [ALICE.user_id, BOB.user_id]
        with psycopg.connect(admin) as db:
            for statement in (
                "DELETE FROM public.review_councils WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.review_lenses WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[]) AND kind LIKE 'review.%%'",
            ):
                db.execute(statement, (owners,))

    request.addfinalizer(clean)
    return clean


async def reviewing(world: World) -> int:
    await world.store.open(ALICE, council())
    seats = [seat(11, BOT, uid(21)), seat(12, OTHER, uid(22))]
    begun = await world.store.start(
        ALICE, uid(1), 1, "看数字", seats, [task(21), task(22, OTHER)], NOW
    )
    assert (begun.council.status, begun.council.note) == ("reviewing", "看数字")
    assert [(s.lens, s.status, s.task_id) for s in begun.seats] == [
        ("视角11", "queued", uid(21)),
        ("视角12", "queued", uid(22)),
    ]
    return begun.council.version


async def test_proposals_are_replaced_and_only_one_council_is_open(world: World) -> None:
    store = world.store
    await store.open(ALICE, council())
    with pytest.raises(ReviewConflict):
        await store.open(ALICE, council(2))
    await store.open(BOB, council(3))  # Someone else's content with the same id is not theirs.
    await store.planned(ALICE, uid(1), 1, [seat(11), seat(12, OTHER)], NOW)
    ready = await store.get(ALICE, uid(1))
    assert ready.council == replace(council(), status="ready", version=2)
    assert ready.seats == (seat(11), seat(12, OTHER))
    with pytest.raises(ReviewConflict):
        await store.planned(ALICE, uid(1), 1, [], NOW)
    again = await store.replan(ALICE, uid(1), 2, "盯住划分", NOW)
    assert (again.council.status, again.council.note) == ("planning", "盯住划分")
    await store.planned(ALICE, uid(1), 3, [], NOW)
    nothing = await store.latest(ALICE, "research_draft", SUBJECT)
    assert nothing is not None and nothing.council.plan_failed and nothing.seats == ()
    with pytest.raises(ReviewNotFound):
        await store.planned(BOB, uid(3), 1, [seat(13)], NOW)  # ALICE's bot
    stopped = await store.stop(ALICE, uid(1), 4, NOW)
    assert stopped.council.status == "stopped"
    await store.open(ALICE, council(2, NOW + timedelta(seconds=1)))
    latest = await store.latest(ALICE, "research_draft", SUBJECT)
    assert latest is not None and latest.council.id == uid(2)


async def test_others_see_and_change_nothing(world: World) -> None:
    version = await reviewing(world)
    store = world.store
    assert await store.latest(BOB, "research_draft", SUBJECT) is None
    assert await store.history(BOB, "research_draft") == []
    assert not await store.settle(BOB, uid(21), NOW, give_up=True)
    for call in (
        store.get(BOB, uid(1)),
        store.planned(BOB, uid(1), version, [], NOW),
        store.replan(BOB, uid(1), version, "", NOW),
        store.start(
            BOB, uid(1), version, "", [seat(13, FOREIGN, uid(23))], [task(23, FOREIGN)], NOW
        ),
        store.retry(BOB, uid(1), uid(11), task(23), NOW),
        store.stop(BOB, uid(1), version, NOW),
        store.adopt(BOB, uid(1), version, {}, NOW),
    ):
        with pytest.raises(ReviewNotFound):
            await call
    lens = Lens(uid(50), "数字", "能否复算", NOW)
    await store.keep(ALICE, lens)
    assert await store.lenses(BOB) == []
    with pytest.raises(ReviewNotFound):
        await store.forget(BOB, lens.id)
    assert await store.lenses(ALICE) == [lens]
    assert [s.status for s in (await store.get(ALICE, uid(1))).seats] == ["queued", "queued"]


async def test_the_last_seat_ends_the_council_once(world: World) -> None:
    version, store = await reviewing(world), world.store
    later = NOW + timedelta(minutes=2)
    await world.finish(21, "done", OUTPUT, later)
    assert not await store.settle(ALICE, uid(21), later)
    half = await store.get(ALICE, uid(1))
    assert half.council.status == "reviewing"
    assert (half.seats[0].output, half.seats[0].ended_at) == (OUTPUT, later)
    await world.claim(22)
    assert not await store.settle(ALICE, uid(22), later)
    assert await store.settle(ALICE, uid(22), later, give_up=True)
    assert not await store.settle(ALICE, uid(22), later)
    done = await store.get(ALICE, uid(1))
    assert (done.council.status, done.council.version) == ("done", version + 1)
    assert [s.status for s in done.seats] == ["done", "failed"]
    # Only the seat that failed runs again.
    with pytest.raises(ReviewConflict):
        await store.retry(ALICE, uid(1), uid(11), task(23), NOW)
    again = await store.retry(ALICE, uid(1), uid(12), task(24, OTHER), NOW)
    assert again.council.status == "reviewing"
    assert [s.status for s in again.seats] == ["done", "queued"]
    await world.finish(24, "done", {"opinions": []}, later)
    assert await store.settle(ALICE, uid(24), later)
    record: JsonObject = {"picks": [{"seat": str(uid(11)), "index": 0}], "own": []}
    version = (await store.get(ALICE, uid(1))).council.version
    with pytest.raises(ReviewConflict):
        await store.adopt(ALICE, uid(1), version - 1, record, later)
    adopted = await store.adopt(ALICE, uid(1), version, record, later)
    assert (adopted.council.status, adopted.council.adopted) == ("adopted", record)
    with pytest.raises(ReviewConflict):
        await store.adopt(ALICE, uid(1), version + 1, record, later)
    assert await store.history(ALICE, "research_draft") == [record]


@pytest.mark.parametrize("adopt", [False, True])
async def test_stopping_or_adopting_early_cancels_who_still_reads(
    world: World, adopt: bool
) -> None:
    version, store = await reviewing(world), world.store
    await world.finish(21, "done", OUTPUT, NOW)
    await world.claim(22)
    if adopt:
        session = await store.adopt(ALICE, uid(1), version, {"picks": []}, NOW)
    else:
        session = await store.stop(ALICE, uid(1), version, NOW)
    assert [s.status for s in session.seats] == ["done", "cancelled"]
    if world.db is not None:
        with pytest.raises(DutyConflict):  # The late answer is not taken.
            await PostgresDutyStore(world.db).finish(ALICE, uid(22), uid(900), "done", OUTPUT, NOW)
    if not adopt:
        # What was said before stays usable.
        taken = await store.adopt(ALICE, uid(1), session.council.version, {"picks": []}, NOW)
        assert taken.council.status == "adopted"


async def test_seats_and_tasks_belong_together(world: World) -> None:
    store = world.store
    await store.open(ALICE, council())
    for seats, tasks in (
        ([], []),
        ([seat(11, BOT, uid(21))], []),
        ([seat(11, BOT, uid(21))], [task(21, OTHER)]),
        ([seat(11, BOT, uid(21))], [replace(task(21), duty="learning.write")]),
        ([seat(n, BOT, uid(20 + n)) for n in range(9)], [task(20 + n) for n in range(9)]),
    ):
        with pytest.raises(InvalidReview):
            await store.start(ALICE, uid(1), 1, "", seats, tasks, NOW)
    with pytest.raises(ReviewNotFound):
        await store.start(
            ALICE, uid(1), 1, "", [seat(11, FOREIGN, uid(21))], [task(21, FOREIGN)], NOW
        )
    assert (await store.get(ALICE, uid(1))).council.status == "planning"


async def test_kept_viewpoints(world: World) -> None:
    store = world.store
    for n in range(MAX_LENSES):
        await store.keep(ALICE, Lens(uid(100 + n), f"视角{n}", "看", NOW + timedelta(seconds=n)))
    with pytest.raises(ReviewConflict):
        await store.keep(ALICE, Lens(uid(200), "再一个", "看", NOW))
    await store.keep(ALICE, Lens(uid(201), "视角0", "改过的", NOW))
    kept = await store.lenses(ALICE)
    assert len(kept) == MAX_LENSES and kept[-1] == Lens(uid(100), "视角0", "改过的", NOW)
    await store.forget(ALICE, uid(100))
    with pytest.raises(ReviewNotFound):
        await store.forget(ALICE, uid(100))


async def test_the_new_version_finds_the_opinions_it_answers(world: World) -> None:
    version, store = await reviewing(world), world.store
    kind, new = "research_draft", uid(70)
    with pytest.raises(ReviewConflict):  # Nothing was adopted.
        await store.handed(ALICE, uid(1), uid(31))
    await store.adopt(ALICE, uid(1), version, {"picks": [], "own": ["改"]}, NOW)
    for n in (31, 32, 33):
        await world.change(n)
    await store.handed(ALICE, uid(1), uid(31))
    with pytest.raises(ReviewConflict):  # Being made already.
        await store.handed(ALICE, uid(1), uid(32))
    with pytest.raises((ReviewConflict, ReviewNotFound)):
        await store.handed(BOB, uid(1), uid(32), after=uid(31))
    await world.redone(31, None)
    failed = (await store.get(ALICE, uid(1))).council
    assert (failed.redo_failed, failed.redone_id) == (True, None)
    with pytest.raises(ReviewConflict):
        await store.handed(ALICE, uid(1), uid(32), after=uid(33))
    await store.handed(ALICE, uid(1), uid(32), after=uid(31))
    with pytest.raises(ReviewConflict):  # A second click.
        await store.handed(ALICE, uid(1), uid(33), after=uid(31))
    assert await store.answered(ALICE, kind, new) is None
    await world.redone(32, new)
    found = await store.answered(ALICE, kind, new)
    assert found is not None and found.council.id == uid(1) and not found.council.redo_failed
    assert await store.answered(BOB, kind, new) is None
    assert await store.answered(ALICE, "learning_visual", new) is None
    # The next council brings its viewpoints along, so none are proposed.
    after = replace(council(5), subject_id=new, status="ready", previous_id=uid(1))
    await store.open(ALICE, after, [seat(41), seat(42, OTHER)])
    opened = await store.latest(ALICE, kind, new)
    assert opened is not None and opened.council == after
    assert [(s.id, s.task_id) for s in opened.seats] == [(uid(41), None), (uid(42), None)]
    with pytest.raises(ReviewNotFound):
        await store.open(ALICE, replace(after, id=uid(6), subject_id=uid(71)), [seat(43, FOREIGN)])
