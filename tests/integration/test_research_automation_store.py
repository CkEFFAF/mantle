"""Both stores keep the level, and hand each run and each night on once (0125)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import DEVICE, LATER, ME, NOW, RUN, SCOPE, SECOND, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.core.fakes import FakeClock
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentChanges
from mantle.substrate.research_automation import PostgresAutomationStore
from mantle.substrate.research_automation_fakes import InMemoryAutomationStore
from mantle.substrate.research_automation_protocol import (
    Automation,
    AutomationConflict,
    AutomationStore,
    EndedRun,
    InvalidAutomation,
)
from mantle.substrate.research_protocol import SIDE_TAG
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_protocol import QueueItem, Training
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo

BOT, TASK, ITEM = uid(1501), uid(1502), uid(1503)
DAY = timedelta(days=1)


@pytest.fixture
async def auto_db(
    research_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    log = PostgresEventLog(research_db, FakeClock(NOW))
    draft = BotDraft(BOT, "auto-lab", "Lab", "#4f46e5", sample_template())
    await PostgresBotStore(research_db, log).create(ME, draft, NOW)
    async with research_db.tenant_transaction(ME) as conn:
        await conn.execute(
            "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) "
            "VALUES($1,'user',$2,'project') ON CONFLICT DO NOTHING",
            SCOPE,
            ME.user_id,
        )
    try:
        yield research_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for table in ("research_automation_work", "research_automation", "bots"):
                conn.execute(f"DELETE FROM public.{table} WHERE owner_id=%s", (ME.user_id,))  # noqa: S608
            conn.execute("DELETE FROM public.scopes WHERE id=%s", (SCOPE,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> AutomationStore:
    if request.param == "postgres":
        return PostgresAutomationStore(request.getfixturevalue("auto_db"))
    return InMemoryAutomationStore({(ME.user_id, BOT)})


async def test_the_level_is_the_owners_own(store: AutomationStore) -> None:
    assert await store.get(ME) == Automation()
    said = Automation("high", BOT, None, 30, "Asia/Shanghai", (40, 55))
    first = await store.save(ME, said, NOW)
    assert first == replace(said, since=NOW, version=1) == await store.get(ME)
    assert await store.get(THEM) == Automation()
    for stale in (0, 2):
        with pytest.raises(AutomationConflict):
            await store.save(ME, replace(said, version=stale), LATER)
    with pytest.raises(AutomationConflict):
        await store.save(THEM, Automation("high", version=1), LATER)
    with pytest.raises(InvalidAutomation):  # Somebody else's bot.
        await store.save(THEM, Automation("high", BOT), LATER)
    with pytest.raises(InvalidAutomation):
        await store.save(ME, replace(first, look_at=(3, 3)), LATER)
    assert (first.weekly_day, first.weekly_at) == (1, 1020)  # Tuesday 17:00.
    for wrong in ({"weekly_day": 7}, {"weekly_at": 1440}):
        with pytest.raises(InvalidAutomation):
            await store.save(ME, replace(first, **wrong), LATER)  # type: ignore[arg-type]
    second = await store.save(ME, replace(first, look_at=(), weekly_day=None, weekly_at=30), LATER)
    assert await store.get(ME) == second and (second.weekly_day, second.weekly_at) == (None, 30)
    assert second.since == NOW and second.version == 2 and second.look_at == ()
    assert (await store.save(ME, replace(second, level="standard"), LATER)).since == LATER


async def test_work_is_claimed_once(store: AutomationStore) -> None:
    claims = [store.claim(ME, SCOPE, "analysis", ["a", "b"], "sent", TASK, NOW) for _ in range(4)]
    assert sorted(map(len, await asyncio.gather(*claims))) == [0, 0, 0, 2]
    assert await store.claim(ME, SCOPE, "analysis", ["b", "c"], "sent", TASK, NOW) == ["c"]
    assert await store.claim(ME, SCOPE, "review", ["a"], "empty", None, LATER) == ["a"]
    assert await store.claim(THEM, SCOPE, "weekly", [], "empty", None, NOW) == []
    rows = await store.recent(ME, since=NOW)
    assert [(r.kind, r.key) for r in rows] == [
        ("review", "a"), ("analysis", "a"), ("analysis", "b"), ("analysis", "c"),
    ]  # fmt: skip
    assert await store.recent(ME, kind="review", since=LATER + DAY) == []
    assert await store.recent(THEM, since=NOW) == []


@pytest.mark.integration
async def test_which_runs_nobody_waits_for(auto_db: Database) -> None:
    store, experiments = PostgresAutomationStore(auto_db), PostgresExperimentStore(auto_db)
    runs = PostgresRunInfoStore(auto_db)
    for run, reason in ((RUN, "finished"), (SECOND, "stopped_by_user")):
        await experiments.update(ME, run, ExperimentChanges(status="finished"), NOW)
        await runs.save(ME, RunInfo(run, VARIANT, end_reason=reason), NOW)  # type: ignore[arg-type]
    mine = EndedRun(RUN, VARIANT, "tail/v1", "finished", NOW)
    span = (NOW - DAY, NOW + DAY)
    assert await store.unattended(ME, SCOPE, *span) == [mine]
    assert {r.id for r in await store.ended(ME, SCOPE, *span)} == {RUN, SECOND}
    assert await store.unattended(ME, SCOPE, NOW - DAY, NOW) == []
    async with auto_db.tenant_transaction(ME) as conn:  # Side jobs are nothing to analyse.
        tag = "UPDATE public.research_ideas SET tags=$2::text[] WHERE owner_id=$1"
        await conn.execute(tag, ME.user_id, [SIDE_TAG])
    assert await store.unattended(ME, SCOPE, *span) == []
    async with auto_db.tenant_transaction(ME) as conn:
        await conn.execute(tag, ME.user_id, [])
    assert await store.unattended(ME, SCOPE + "-other", *span) == []
    for read in (store.unattended, store.ended):
        assert await read(THEM, SCOPE, *span) == []
    await store.claim(ME, SCOPE, "analysis", [str(RUN)], "sent", TASK, NOW)
    assert await store.unattended(ME, SCOPE, *span) == []
    assert await store.changes(ME, SCOPE, *span, BOT) == []
    assert await store.changes(THEM, SCOPE, *span, BOT) == []


@pytest.mark.integration
async def test_how_far_a_queued_training_is(auto_db: Database) -> None:
    store, experiments = PostgresQueueStore(auto_db), PostgresExperimentStore(auto_db)
    by = {"kind": "sdk", "conversation_id": str(uid(9)), "bot_id": str(BOT)}
    item = QueueItem(
        ITEM, SCOPE, VARIANT, "train", "/w", env={"MANTLE_LOOK_AT": "40,55"}, submitted_by=by
    )
    await store.submit(ME, item, NOW)
    await store.transition(
        ME, ITEM, ("queued",), "dispatching", NOW, device_id=DEVICE, lease_until=LATER
    )
    await store.transition(ME, ITEM, ("dispatching",), "running", NOW, run_id=RUN)
    await PostgresRunInfoStore(auto_db).save(ME, RunInfo(RUN, VARIANT, ITEM), NOW)
    plain = Training(ITEM, RUN, VARIANT, "tail/v1", "train", env="40,55", submitted_by=by)
    assert await store.trainings(ME, SCOPE) == [plain]
    assert await store.trainings(THEM, SCOPE) == [] == await store.trainings(ME, SCOPE + "-x")
    # Whatever says more counts: the script itself, or its log as the worker sees it.
    summary = {
        "_progress": {"done": 10, "total": None, "unit": "epoch"},
        "_log_progress": {"done": 12, "total": 90, "unit": "epoch"},
        "_look_at": [20],
    }
    await experiments.update(ME, RUN, ExperimentChanges(summary=summary), NOW)
    # Another run of the project says how many epochs are usual.
    await PostgresRunInfoStore(auto_db).save(ME, RunInfo(SECOND, VARIANT), NOW)
    await experiments.update(ME, SECOND, ExperimentChanges(config={"epochs": 100}), NOW)
    told = replace(plain, done=12, total=90, usual=100, said=(20,))
    assert await store.trainings(ME, SCOPE) == [told]
    broken = {"_progress": {"done": "x"}, "_log_progress": 3, "_look_at": "40"}
    await experiments.update(ME, RUN, ExperimentChanges(summary=broken), NOW)
    assert await store.trainings(ME, SCOPE) == [replace(plain, usual=100)]
    course = {"way": "flat", "metric": "m", "best_step": 5, "best_value": 0.5, "after_best": 6}
    await store.set_course(THEM, ITEM, RUN, course)
    await store.set_course(ME, ITEM, SECOND, course)
    assert (await store.get_item(ME, ITEM)).course is None
    before = await store.get_item(ME, ITEM)
    await store.set_course(ME, ITEM, RUN, course)
    after = await store.get_item(ME, ITEM)
    assert after == replace(before, course=course)  # The run is not taken for alive by this.
    assert (await experiments.get(ME, RUN)).last_seen_at == NOW  # type: ignore[union-attr]
