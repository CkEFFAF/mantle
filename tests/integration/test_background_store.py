"""Both stores remember commands left running, and give each end to one wake-up (0116)."""

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import JsonValue
from test_device_store import OTHER, OWNER
from test_device_store import registry_db as registry_db

from mantle.core.clock import SystemClock
from mantle.substrate.background import PostgresBackgroundStore, PostgresBackgroundWork
from mantle.substrate.background_fakes import InMemoryBackgroundStore
from mantle.substrate.background_protocol import (
    MAX_TAIL,
    RECENT,
    BackgroundCommand,
    BackgroundMissing,
    BackgroundStore,
    Course,
    Ending,
    Read,
    Tracking,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo
from mantle.substrate.tasks import PostgresTaskStore

LAB, THEIRS = UUID(int=1391), UUID(int=1392)
TASK, THEIR_TASK = UUID(int=1393), UUID(int=1394)
BOT, CHAT, WAKE = UUID(int=1395), UUID(int=1396), UUID(int=1397)
RUN, THEIR_BOT = UUID(int=1398), UUID(int=1399)
OWNS = {LAB: OWNER, TASK: OWNER, THEIRS: OTHER, THEIR_TASK: OTHER}
HUB = f"user:{OWNER.user_id}/domain:research/project:hub"
NOW = SystemClock().now().replace(microsecond=0)


@dataclass
class Case:
    store: BackgroundStore
    database: Database | None = None


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def case(request: pytest.FixtureRequest) -> Iterator[Case]:
    if request.param == "fake":
        yield Case(InMemoryBackgroundStore(lambda ctx, key: OWNS.get(key) == ctx))
        return
    urls: DatabaseUrls = request.getfixturevalue("migrated_database")
    database: Database = request.getfixturevalue("registry_db")
    # Keep foreign keys valid even when a later test dumps the entire database.
    roots = []
    with psycopg.connect(psycopg_url(urls.admin)) as conn:
        for number, (device, task, owner, bot) in enumerate(
            ((LAB, TASK, OWNER, BOT), (THEIRS, THEIR_TASK, OTHER, THEIR_BOT))
        ):
            root = f"user:{owner.user_id}"
            inserted = conn.execute(
                "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) "
                "VALUES (%s,'user',%s,'user') ON CONFLICT (id) DO NOTHING RETURNING id",
                (root, owner.user_id),
            ).fetchone()
            if inserted:
                roots.append(root)
            conn.execute(
                """
                INSERT INTO public.bots(
                    id,owner_kind,owner_id,slug,name,avatar_color,role,scope_id,
                    permission_mode,created_at,updated_at
                ) VALUES (%s,'user',%s,'background-test','Test','#123456','assistant@1',%s,'{}',%s,%s)
                """,
                (bot, owner.user_id, root, NOW, NOW),
            )
            conn.execute(
                """
                INSERT INTO public.devices
                    (id, owner_kind, owner_id, name, labels, projects, excluded, public_key, cert_serial,
                     cert_expires_at, enrolled_at, last_inventory_at, inventory, inventory_hash,
                     client_version, protocol_version)
                VALUES (%s, 'user', %s, 'Lab', '{}', '{}', '{}', %s, %s, %s, %s, %s, '{}', %s, '0.4.0', 4)
                """,
                (device, owner.user_id, bytes([number + 91] * 32), f"b91{number}",
                 NOW + timedelta(days=9), NOW, NOW, bytes(32)),
            )  # fmt: skip
            conn.execute(
                """
                INSERT INTO public.tasks
                    (id,owner_kind,owner_id,bot_id,title,status,created_by,created_at,updated_at)
                VALUES (%s,'user',%s,%s,'推理','done','{}',%s,%s)
                """,
                (task, owner.user_id, bot, NOW, NOW),
            )
    try:
        yield Case(PostgresBackgroundStore(database), database)
    finally:
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            # Tasks cascade to their background commands. registry_db owns devices and users.
            conn.execute("DELETE FROM public.tasks WHERE id = ANY(%s)", ([TASK, THEIR_TASK],))
            conn.execute("DELETE FROM public.bots WHERE id = ANY(%s)", ([BOT, THEIR_BOT],))
            conn.execute("DELETE FROM public.research_runs WHERE experiment_id = %s", (RUN,))
            conn.execute("DELETE FROM public.experiments WHERE id = %s", (RUN,))
            conn.execute("DELETE FROM public.scopes WHERE id = ANY(%s::text[])", (roots,))


def command(number: int, **more: object) -> BackgroundCommand:
    made = BackgroundCommand(
        UUID(int=139_000 + number), LAB, BOT, TASK, CHAT, HUB, f"推理 {number}", "python infer.py",
        "/work", NOW + timedelta(minutes=number), expected_s=600,
    )  # fmt: skip
    return replace(made, **more)  # type: ignore[arg-type]


async def test_an_end_is_kept_once_and_told_once(case: Case) -> None:
    store, first, second = case.store, command(1), command(2)
    for row in (first, second):
        await store.start(OWNER, row)
    assert await store.get(OWNER, first.id) == first
    assert await store.tell(OWNER, [first.id], NOW) == []  # It still runs.
    over = await store.finish(OWNER, first.id, Ending("failed", 1, "x" * 5000), NOW)
    assert over and (over.status, over.exit_code, over.ended_at) == ("failed", 1, NOW)
    assert over.log_tail == "x" * MAX_TAIL
    assert await store.finish(OWNER, first.id, Ending("done", 0), NOW) is None
    assert await store.of_chat(OWNER, CHAT) == await store.open(OWNER) == [over, second]
    both = [first.id, second.id]
    claims = await asyncio.gather(*(store.tell(OWNER, both, NOW, wake=WAKE) for _ in range(3)))
    assert sorted(claims) == [[], [], [first.id]]
    assert await store.open(OWNER) == [second]
    assert await store.wakes(OWNER, BOT, NOW - timedelta(hours=1)) == 1
    assert await store.wakes(OWNER, BOT, NOW) == 0


async def test_only_the_first_to_stop_it_is_named_and_a_reminder_goes_out_once(case: Case) -> None:
    store, row = case.store, command(1)
    await store.start(OWNER, row)
    assert await store.checked(OWNER, row.id, NOW)
    assert not await store.checked(OWNER, row.id, NOW)
    await store.stopping(OWNER, row.id, "user")
    await store.stopping(OWNER, row.id, "bot")
    over = await store.finish(OWNER, row.id, Ending("stopped"), NOW)
    assert over and over.stopped_by == "user" and over.checked_at == NOW
    assert not await store.checked(OWNER, row.id, NOW)
    await store.abandon(OWNER, row.id)  # Only what never ran is removed.
    assert await store.get(OWNER, row.id) == over
    await store.start(OWNER, command(2))
    await store.abandon(OWNER, command(2).id)
    assert await store.get(OWNER, command(2).id) is None


async def test_a_stop_can_be_for_analysis_and_names_its_rule(case: Case) -> None:
    store, row = case.store, command(1)
    await store.start(OWNER, row)
    await store.stopping(OTHER, row.id, "user", analyse=True)
    assert await store.get(OWNER, row.id) == row
    await store.stopping(OWNER, row.id, "rule", rule_id=WAKE)
    await store.stopping(OWNER, row.id, "user", analyse=True, rule_id=BOT)
    await store.stopping(OWNER, row.id, "user")
    seen = await store.get(OWNER, row.id)
    assert seen and (seen.stopped_by, seen.analysing, seen.stop_rule_id) == ("rule", True, WAKE)


async def test_a_turn_for_the_worse_asks_once(case: Case) -> None:
    store, row = case.store, command(1, auto_stop=False)
    await store.start(OWNER, row)
    first = Course("up", "val/mR", 4, 0.25, 0)
    assert not await store.course(OTHER, row.id, first, NOW, ask=True)
    assert await store.course(OWNER, row.id, first, NOW, ask=True)
    assert not await store.course(OWNER, row.id, first, NOW, ask=True)
    seen = await store.get(OWNER, row.id)
    assert seen and not seen.asking and seen.auto_stop is False
    assert (seen.trend, seen.trend_metric, seen.best_step) == ("up", "val/mR", 4)
    assert await store.course(
        OWNER, row.id, replace(first, way="flat", after_best=9), NOW, ask=True
    )
    seen = await store.get(OWNER, row.id)
    assert seen and seen.ask_at == NOW and seen.after_best == 9 and seen.asking
    later = NOW + timedelta(minutes=5)
    more = replace(first, way="flat", after_best=10)
    assert await store.course(OWNER, row.id, more, later, ask=True)
    assert await store.course(OWNER, row.id, replace(more, way="down"), later, ask=False)
    seen = await store.get(OWNER, row.id)
    assert seen and seen.trend == "down" and seen.ask_at == NOW
    await store.finish(OWNER, row.id, Ending("done", 0), later)
    assert not await store.course(OWNER, row.id, first, later, ask=True)


async def test_epochs_only_go_forward_and_the_first_one_stays(case: Case) -> None:
    store, row = case.store, command(3, log_path="/work/a.log", epochs=100)
    await store.start(OWNER, row)
    assert await store.get(OWNER, row.id) == row
    later = NOW + timedelta(minutes=10)
    assert await store.reached(OWNER, row.id, 66, None, NOW)
    assert await store.reached(OWNER, row.id, 68, 100, later)
    for epoch in (68, 5):
        assert not await store.reached(OWNER, row.id, epoch, 100, later)
    assert not await store.reached(OTHER, row.id, 90, 100, later)
    seen = await store.get(OWNER, row.id)
    assert seen and (seen.epoch, seen.epochs, seen.first_epoch) == (68, 100, 66)
    assert seen.due_at == later + timedelta(minutes=5) * 33
    # What it belongs to can be said later; the rest stays.
    changed = await store.track(OWNER, row.id, Tracking(epochs=120))
    assert changed and (changed.epochs, changed.log_path, changed.epoch) == (120, "/work/a.log", 68)
    assert await store.track(OTHER, row.id, Tracking(epochs=1)) is None
    await store.finish(OWNER, row.id, Ending("done", 0), later)
    assert not await store.reached(OWNER, row.id, 99, 100, later)


async def test_the_gpus_follow_what_the_device_sees(case: Case) -> None:
    store, row = case.store, command(4, gpus=(0,))
    if case.database is not None:
        experiments = PostgresExperimentStore(case.database)
        await experiments.create(OWNER, ExperimentDraft(RUN, "hub", "推理", {}, ()), NOW)
        runs = PostgresRunInfoStore(case.database)
        await runs.save(OWNER, RunInfo(RUN, snapshot={"host": "Lab"}), NOW)
        row = replace(row, run_id=RUN)
    await store.start(OWNER, row)
    assert await store.get(OWNER, row.id) == row
    assert not await store.uses(OTHER, row.id, (1,), "RTX 3090")
    assert await store.uses(OWNER, row.id, (1, 2), "RTX 3090")
    assert not await store.uses(OWNER, row.id, (1, 2), "RTX 3090")
    seen = await store.get(OWNER, row.id)
    assert seen and (seen.gpus, seen.gpu_name) == ((1, 2), "RTX 3090")
    if case.database is not None:
        assert (await runs.get(OWNER, RUN)).snapshot == {
            "host": "Lab", "gpus": [1, 2], "gpu_name": "RTX 3090",
        }  # fmt: skip
    await store.finish(OWNER, row.id, Ending("done", 0), NOW)
    assert not await store.uses(OWNER, row.id, (3,), None)


async def test_records_are_read_once_and_to_the_end(case: Case) -> None:
    store, row = case.store, command(1, records_open=True)
    await store.start(OWNER, row)
    await store.start(OWNER, command(2))
    assert await store.recording(OWNER) == [row]
    goal: dict[str, JsonValue] = {"metric": "val/mR_50"}
    part = Read(0, 100, points=5, goal=goal, alerts=1, asks=("要不要停",))
    both = await asyncio.gather(*(store.record(OWNER, row.id, part, NOW) for _ in range(3)))
    [saved] = [found for found in both if found]
    assert (saved.records_at, saved.points, saved.goal, saved.alerts) == (100, 5, goal, 1)
    assert saved.asking and saved.ask_at == NOW
    asks = tuple(str(n) for n in range(5))
    saved = await store.record(OWNER, row.id, Read(100, 200, points=1, asks=asks), NOW)
    assert saved and saved.asks == asks and saved.goal == goal and saved.points == 6
    later = NOW + timedelta(minutes=1)
    claims = await asyncio.gather(*(store.asked(OWNER, row.id, later) for _ in range(3)))
    assert sorted(claims) == [False, False, True]
    # Also after it is over and told, until the last line was read.
    await store.finish(OWNER, row.id, Ending("done", 0), NOW)
    await store.tell(OWNER, [row.id], NOW)
    assert [found.id for found in await store.recording(OWNER)] == [row.id]
    for stranger in (
        store.record(OTHER, row.id, Read(200, 300), NOW),
        store.asked(OTHER, row.id, later),
        store.recorded(OTHER, row.id),
    ):
        assert not await stranger
    assert await store.recording(OTHER) == []
    assert await store.recorded(OWNER, row.id) and not await store.recorded(OWNER, row.id)
    assert await store.recording(OWNER) == []
    assert await store.record(OWNER, row.id, Read(200, 300), NOW) is None


async def test_what_runs_comes_first_and_old_ends_drop_out(case: Case) -> None:
    store = case.store
    for number in range(RECENT + 3):
        await store.start(OWNER, command(number))
        if number:
            ended = NOW + timedelta(hours=number)
            await store.finish(OWNER, command(number).id, Ending("done", 0), ended)
    for rows in (await store.of_bot(OWNER, BOT), await store.of_project(OWNER, HUB)):
        assert [row.label for row in rows[:3]] == [
            "推理 0",
            f"推理 {RECENT + 2}",
            f"推理 {RECENT + 1}",
        ]
        assert len(rows) == RECENT + 1
    assert await store.of_project(OWNER, HUB + "2") == []


async def test_nobody_else_sees_or_changes_them(case: Case) -> None:
    store, row = case.store, command(1)
    await store.start(OWNER, row)
    for bad in (replace(row, device_id=THEIRS), replace(row, task_id=THEIR_TASK)):
        with pytest.raises(BackgroundMissing):
            await store.start(OWNER, replace(bad, id=UUID(int=9)))
    assert await store.get(OTHER, row.id) is None
    assert await store.open(OTHER) == await store.of_chat(OTHER, CHAT) == []
    assert await store.of_bot(OTHER, BOT) == await store.of_project(OTHER, HUB) == []
    await store.stopping(OTHER, row.id, "user")
    await store.abandon(OTHER, row.id)
    assert await store.finish(OTHER, row.id, Ending("done", 0), NOW) is None
    assert not await store.checked(OTHER, row.id, NOW)
    assert await store.get(OWNER, row.id) == row
    await store.finish(OWNER, row.id, Ending("done", 0), NOW)
    assert await store.tell(OTHER, [row.id], NOW, wake=WAKE) == []
    assert await store.wakes(OTHER, BOT, NOW - timedelta(days=1)) == 0


@pytest.mark.integration
async def test_a_task_knows_that_something_will_wake_its_bot(
    case: Case, request: pytest.FixtureRequest
) -> None:
    if case.database is None:
        pytest.skip("The fake task store does not look at commands")
    tasks = PostgresTaskStore(case.database, PostgresEventLog(case.database, SystemClock()))
    work, row = PostgresBackgroundWork(case.database), command(1)

    async def state() -> tuple[bool, list[UUID]]:
        task = await tasks.get(OWNER, TASK)
        assert task is not None
        return task.background, await work.owners()

    assert await state() == (False, [])
    await case.store.start(OWNER, row)
    assert await state() == (True, [OWNER.user_id])
    await case.store.finish(OWNER, row.id, Ending("done", 0), NOW)
    assert (await state())[0]
    await case.store.tell(OWNER, [row.id], NOW)
    assert await state() == (False, [])


def test_a_long_wait_is_noticed_late_enough() -> None:
    short, long = command(0, expected_s=60), command(0, expected_s=36_000)
    assert not short.overdue(NOW + timedelta(minutes=15))
    assert short.overdue(NOW + timedelta(minutes=17))
    assert not long.overdue(NOW + timedelta(hours=19)) and long.overdue(NOW + timedelta(hours=21))
    assert not command(0, expected_s=None).overdue(NOW + timedelta(days=9))
    assert not replace(short, checked_at=NOW).overdue(NOW + timedelta(days=9))
    with pytest.raises(ValueError):
        Ending("running")


async def test_the_server_may_ask_for_a_look(case: Case) -> None:
    store = case.store
    row = BackgroundCommand(uid_of(1), LAB, BOT, TASK, CHAT, HUB, "train", "x", "/w", NOW)
    await store.start(OWNER, row)
    assert not await store.ask(OTHER, row.id, "第 40 轮", NOW)
    for n in range(7):
        assert await store.ask(OWNER, row.id, f"第 {n} 轮", NOW)
    found = await store.get(OWNER, row.id)
    assert found and found.asking and found.asks == tuple(f"第 {n} 轮" for n in range(2, 7))
    await store.finish(OWNER, row.id, Ending("done", 0), NOW)
    assert not await store.ask(OWNER, row.id, "第 40 轮", NOW)


def uid_of(n: int) -> UUID:
    return UUID(int=0x1600 + n)
