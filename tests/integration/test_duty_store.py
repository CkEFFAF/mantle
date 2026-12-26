"""Single-assignee and lease fencing contract for duties (0072)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound, DutyStore, DutyTask
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.tasks import PostgresSupervisionWork, PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskChanges, TaskNotFound, Transition

ALICE = TenantContext(UUID(int=71098))
BOB = TenantContext(UUID(int=71099))
NOW = FakeClock(SystemClock().now()).now()
BOT, OTHER, FOREIGN, TASK, LEASE, LEASE_2 = (UUID(int=i) for i in range(71100, 71106))
DUTY = "learning.write"
DRAFT = DutyTask(
    TASK,
    BOT,
    DUTY,
    {"part": 1},
    {"source": "private material"},
    NOW,
    description="learning.section.write",
)


@pytest.fixture
async def task_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    task_db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield task_db
    finally:
        await task_db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as db:
            for query in (
                "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[]) AND kind='duty.run'",
                "DELETE FROM public.tasks WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id=ANY(%s::uuid[])",
            ):
                db.execute(query, ([ALICE.user_id, BOB.user_id],))


@pytest.fixture
async def pg_duties(task_db: Database) -> PostgresDutyStore:
    bots = PostgresBotStore(task_db, PostgresEventLog(task_db, FakeClock(NOW)))
    for ctx, bot, slug in [
        (ALICE, BOT, "writer"),
        (ALICE, OTHER, "editor"),
        (BOB, FOREIGN, "peer"),
    ]:
        await bots.create(ctx, BotDraft(bot, slug, slug, "#4f46e5", sample_template()), NOW)
    return PostgresDutyStore(task_db)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> DutyStore:
    if request.param == "postgres":
        pg: PostgresDutyStore = request.getfixturevalue("pg_duties")
        return pg
    return InMemoryDutyStore({ALICE.user_id: {BOT, OTHER}, BOB.user_id: {FOREIGN}})


async def test_all_duty_methods_isolate_owner_and_hide_unassigned_bot(store: DutyStore) -> None:
    with pytest.raises(DutyNotFound):
        await store.assign(BOB, DUTY, BOT, NOW)
    await store.assign(ALICE, DUTY, BOT, NOW)
    assert await store.assignments(BOB) == {}
    await store.assign(BOB, DUTY, FOREIGN, NOW)
    assert await store.assignments(ALICE) == {DUTY: BOT}
    with pytest.raises(DutyNotFound):
        await store.create(BOB, DRAFT)
    assert await store.create(ALICE, DRAFT) == DRAFT
    with pytest.raises(DutyNotFound):
        await store.get(BOB, TASK)
    with pytest.raises(DutyNotFound):
        await store.claim(BOB, TASK, LEASE, NOW)
    assert await store.latest(BOB, DUTY, DRAFT.subject) is None
    assert await store.latest(ALICE, DUTY, {"source_id": "other"}) is None
    assert await store.latest(ALICE, "learning.check", DRAFT.subject) is None
    newer = replace(DRAFT, id=UUID(int=0x5E77), created_at=NOW + timedelta(seconds=1))
    assert await store.latest(ALICE, DUTY, DRAFT.subject) == DRAFT
    await store.create(ALICE, newer)
    assert await store.latest(ALICE, DUTY, DRAFT.subject) == newer
    await store.claim(ALICE, TASK, LEASE, NOW)
    with pytest.raises(DutyNotFound):
        await store.check_lease(BOB, TASK, LEASE, NOW)
    with pytest.raises(DutyNotFound):
        await store.finish(BOB, TASK, LEASE, "done", {}, NOW)
    await store.finish(ALICE, TASK, LEASE, "done", {}, NOW)
    with pytest.raises(DutyNotFound):
        await store.feedback(BOB, TASK, {}, NOW)


async def test_the_newest_task_that_handed_in_a_draft_is_found(store: DutyStore) -> None:
    draft = UUID(int=0xD4AF7)
    await store.assign(ALICE, DUTY, BOT, NOW)
    for n, output in enumerate(
        ({"draft_id": str(draft)}, {"draft_id": str(draft)}, {"draft_id": None})
    ):
        key, lease = UUID(int=0x5E80 + n), UUID(int=0x5E90 + n)
        at = NOW + timedelta(seconds=n)
        await store.create(ALICE, replace(DRAFT, id=key, created_at=at))
        assert await store.made(ALICE, DUTY, draft) is None or n
        await store.claim(ALICE, key, lease, at)
        await store.finish(ALICE, key, lease, "done", output, at)
    found = await store.made(ALICE, DUTY, draft)
    assert found is not None and found.id == UUID(int=0x5E81)
    assert await store.made(BOB, DUTY, draft) is None
    assert await store.made(ALICE, "learning.check", draft) is None
    assert await store.made(ALICE, DUTY, TASK) is None


async def test_tasks_about_a_chapter_are_listed_and_stopped(store: DutyStore) -> None:
    chapter, section, space = (UUID(int=0xCAFE + n) for n in range(3))
    kinds = (
        ({"chapter_id": str(chapter)}, {}),
        ({"section_id": str(section)}, {}),
        ({"space_id": str(space)}, {"request": {"chapter_id": str(chapter)}}),
        ({"space_id": str(space)}, {"request": {}}),
    )
    keys = [UUID(int=0x5EA0 + n) for n in range(len(kinds))]
    await store.assign(ALICE, DUTY, BOT, NOW)
    for n, (subject, given) in enumerate(kinds):
        task = replace(DRAFT, id=keys[n], created_at=NOW + timedelta(seconds=n))
        await store.create(ALICE, replace(task, subject=dict(subject), input=dict(given)))
    assert [t.id for t in await store.about(ALICE, [chapter])] == [keys[2], keys[0]]
    assert [t.id for t in await store.about(ALICE, [section, space])] == [keys[3], keys[2], keys[1]]
    assert [t.id for t in await store.about(ALICE, [chapter], limit=1)] == [keys[2]]
    assert await store.about(ALICE, []) == [] == await store.about(BOB, [chapter, section, space])

    await store.claim(ALICE, keys[0], LEASE, NOW)
    await store.claim(ALICE, keys[1], LEASE_2, NOW)
    await store.finish(ALICE, keys[1], LEASE_2, "done", {}, NOW)
    assert await store.cancel(BOB, keys, NOW) == 0
    assert await store.cancel(ALICE, keys[:3], NOW) == 2
    assert [(await store.get(ALICE, k)).status for k in keys] == [
        "cancelled",
        "done",
        "cancelled",
        "queued",
    ]
    with pytest.raises(DutyConflict):
        await store.finish(ALICE, keys[0], LEASE, "done", {}, NOW)
    assert await store.cancel(ALICE, keys[:3], NOW) == 0


async def test_unwanted_work_stops_and_an_undecided_result_counts_as_refused(
    store: DutyStore,
) -> None:
    keys = [UUID(int=0x5EB0 + n) for n in range(5)]
    queued, running, failed, done, adopted = keys
    await store.assign(ALICE, DUTY, BOT, NOW)
    for n, key in enumerate(keys):
        await store.create(ALICE, replace(DRAFT, id=key, created_at=NOW + timedelta(seconds=n)))
    for key, end in ((running, None), (failed, "failed"), (done, "done"), (adopted, "done")):
        await store.claim(ALICE, key, LEASE, NOW)
        if end == "done":
            await store.finish(ALICE, key, LEASE, "done", {"n": 1}, NOW)
        elif end:
            await store.finish(ALICE, key, LEASE, "failed", None, NOW)
    await store.feedback(ALICE, adopted, {"decision": "adopt"}, NOW)
    assert [t.id for t in await store.recent(ALICE, DUTY)] == keys[::-1]
    assert [t.id for t in await store.recent(ALICE, DUTY, limit=2)] == [adopted, done]
    assert await store.recent(BOB, DUTY) == [] == await store.recent(ALICE, "learning.check")
    for key in keys:
        with pytest.raises(DutyNotFound):
            await store.dismiss(BOB, key, NOW)
        first = await store.dismiss(ALICE, key, NOW)
        assert await store.dismiss(ALICE, key, NOW) == first
    assert [(t.status, t.feedback) for t in (await store.recent(ALICE, DUTY))[::-1]] == [
        ("cancelled", None),
        ("cancelled", None),
        ("cancelled", None),
        ("done", {"decision": "reject"}),
        ("done", {"decision": "adopt"}),
    ]
    with pytest.raises(DutyConflict):
        await store.finish(ALICE, running, LEASE, "done", {}, NOW)


async def test_first_assignment_and_claim_have_single_winners(store: DutyStore) -> None:
    results = await asyncio.gather(
        *(store.assign(ALICE, DUTY, bot, NOW, only_if_empty=True) for bot in (BOT, OTHER)),
        return_exceptions=True,
    )
    assert results.count(None) == 1
    assert sum(isinstance(r, DutyConflict) for r in results) == 1
    bot = (await store.assignments(ALICE))[DUTY]
    await store.create(ALICE, replace(DRAFT, bot_id=bot))
    claims = await asyncio.gather(
        *(store.claim(ALICE, TASK, key, NOW) for key in (LEASE, LEASE_2)), return_exceptions=True
    )
    assert sum(isinstance(c, DutyTask) for c in claims) == 1
    assert sum(isinstance(c, DutyConflict) for c in claims) == 1


async def test_waiting_expiry_and_stale_writes(store: DutyStore) -> None:
    await store.assign(ALICE, DUTY, BOT, NOW)
    await store.create(ALICE, DRAFT)
    await store.claim(ALICE, TASK, LEASE, NOW)
    with pytest.raises(DutyConflict):
        await store.finish(ALICE, TASK, LEASE, "waiting", {}, NOW)
    waiting = await store.finish(ALICE, TASK, LEASE, "waiting", None, NOW)
    assert waiting.attempt == 0 and waiting.lease_id is None
    with pytest.raises(DutyConflict):
        await store.check_lease(ALICE, TASK, LEASE, NOW)
    active = await store.claim(ALICE, TASK, LEASE_2, NOW)
    expiry = NOW + timedelta(hours=24)
    assert active.lease_until == expiry and active.attempt == 1
    assert await store.check_lease(ALICE, TASK, LEASE_2, NOW) == active
    with pytest.raises(DutyConflict):
        await store.check_lease(ALICE, TASK, LEASE_2, expiry)
    with pytest.raises(DutyConflict):
        await store.claim(ALICE, TASK, LEASE_2, expiry)
    new = UUID(int=71107)
    assert (await store.claim(ALICE, TASK, new, expiry)).attempt == 2
    with pytest.raises(DutyConflict):
        await store.finish(ALICE, TASK, LEASE_2, "done", {}, expiry)
    with pytest.raises(DutyConflict):
        await store.finish(ALICE, TASK, new, "done", None, expiry)
    await store.finish(ALICE, TASK, new, "failed", None, expiry)
    with pytest.raises(DutyConflict):
        await store.feedback(ALICE, TASK, {}, expiry)
    with pytest.raises(DutyConflict):
        await store.claim(ALICE, TASK, LEASE, expiry)


async def test_assignment_revokes_old_work_without_redirecting_it(store: DutyStore) -> None:
    await store.assign(ALICE, DUTY, BOT, NOW)
    await store.create(ALICE, DRAFT)
    await store.claim(ALICE, TASK, LEASE, NOW)
    await store.assign(ALICE, DUTY, BOT, NOW, only_if_empty=True)
    assert (await store.get(ALICE, TASK)).status == "running"
    with pytest.raises(DutyConflict):
        await store.assign(ALICE, DUTY, OTHER, NOW, only_if_idle=True)
    assert (await store.assignments(ALICE))[DUTY] == BOT
    assert (await store.get(ALICE, TASK)).lease_id == LEASE
    await store.assign(ALICE, DUTY, OTHER, NOW)
    revoked = await store.get(ALICE, TASK)
    assert revoked.status == "cancelled" and revoked.lease_id is None and revoked.bot_id == BOT
    with pytest.raises(DutyConflict):
        await store.finish(ALICE, TASK, LEASE, "done", {}, NOW)
    with pytest.raises(DutyNotFound):
        await store.create(ALICE, replace(DRAFT, id=LEASE_2))
    await store.create(ALICE, replace(DRAFT, id=LEASE_2, bot_id=OTHER))
    await store.assign(ALICE, DUTY, None, NOW)
    assert (await store.get(ALICE, LEASE_2)).status == "cancelled"
    assert await store.assignments(ALICE) == {}


async def test_result_and_feedback_are_single_write_and_private(store: DutyStore) -> None:
    await store.assign(ALICE, DUTY, BOT, NOW)
    with pytest.raises(DutyConflict):
        await store.create(ALICE, replace(DRAFT, output={"forged": True}))
    await store.create(ALICE, DRAFT)
    with pytest.raises(DutyConflict):
        await store.create(ALICE, DRAFT)
    await store.claim(ALICE, TASK, LEASE, NOW)
    done = await store.finish(ALICE, TASK, LEASE, "done", {"value": "private draft"}, NOW)
    assert "private" not in repr(done)
    assert await store.get(ALICE, TASK) == done
    with pytest.raises(DutyConflict):
        await store.finish(ALICE, TASK, LEASE, "done", {}, NOW)
    results = await asyncio.gather(
        *(store.feedback(ALICE, TASK, {"vote": v}, NOW) for v in ("accepted", "rejected")),
        return_exceptions=True,
    )
    assert sum(isinstance(r, DutyConflict) for r in results) == 1
    saved = await store.get(ALICE, TASK)
    assert saved in results and saved.feedback is not None
    assert saved.output is not None
    saved.output.clear()
    assert (await store.get(ALICE, TASK)).output == done.output


@pytest.mark.integration
async def test_duties_are_visible_but_never_run_as_chat(
    pg_duties: PostgresDutyStore, task_db: Database, migrated_database: DatabaseUrls
) -> None:
    tasks = PostgresTaskStore(task_db, PostgresEventLog(task_db, FakeClock(NOW)))
    await pg_duties.assign(ALICE, DUTY, BOT, NOW)
    await pg_duties.create(ALICE, DRAFT)
    record = await tasks.get(ALICE, TASK)
    assert record is not None and record.conversation_id is None
    assert record.description == DRAFT.description and "private" not in repr(record)
    with pytest.raises(TaskNotFound):
        await tasks.update(ALICE, TASK, TaskChanges(title="overwritten"), 1, NOW)
    with pytest.raises(TaskNotFound):
        await tasks.transition(ALICE, TASK, Transition("cancelled"), 1, NOW)
    assert (ALICE.user_id, BOT) not in await PostgresSupervisionWork(task_db).queued_bots(10)
    assert await tasks.start_next(ALICE, BOT, LEASE, NOW, user_limit=10) is None
    with psycopg.connect(psycopg_url(migrated_database.admin)) as db:
        assert db.execute(
            "SELECT payload,idempotency_key FROM admin.jobs WHERE owner_id=%s AND kind='duty.run'",
            (ALICE.user_id,),
        ).fetchall() == [({"task_id": str(TASK)}, f"duty.run:{TASK}")]

    await pg_duties.claim(ALICE, TASK, LEASE, NOW)
    await pg_duties.finish(ALICE, TASK, LEASE, "done", {}, NOW)
    with pytest.raises(RuntimeError, match="abort"):
        async with task_db.unit_of_work(ALICE) as unit:
            await pg_duties.feedback(ALICE, TASK, {}, NOW, work=unit)
            raise RuntimeError("abort")
    assert (await pg_duties.get(ALICE, TASK)).feedback is None
