"""Run the experiment contract against the fake and PostgreSQL stores."""

from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_fakes import InMemoryExperimentStore
from mantle.substrate.experiments_protocol import (
    MAX_KEYS,
    ExperimentChanges,
    ExperimentDraft,
    ExperimentNotFound,
    ExperimentStore,
    InvalidMetrics,
    MetricPoint,
)

ALICE = TenantContext(UUID(int=4701))
BOB = TenantContext(UUID(int=4702))
NOW = SystemClock().now()


@pytest.fixture
async def experiments_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    owners = [ALICE.user_id, BOB.user_id]
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for tenant, suffix in ((ALICE, "alice"), (BOB, "bob")):
            conn.execute(
                """
                INSERT INTO auth.users (id, username, email, password_hash, status, created_at)
                VALUES (%s, %s, %s, 'fixture-only', 'active', CURRENT_TIMESTAMP)
                """,
                (tenant.user_id, f"f03_{suffix}", f"f03-{suffix}@example.test"),
            )
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield db
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM public.experiments WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM auth.users WHERE id = ANY(%s::uuid[])",
            ):
                conn.execute(statement, (owners,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> ExperimentStore:
    if request.param == "postgres":
        return PostgresExperimentStore(request.getfixturevalue("experiments_db"))
    return InMemoryExperimentStore()


def _points(key: str, steps: range, scale: float = 1.0) -> list[MetricPoint]:
    return [MetricPoint(key, step, step * scale, NOW) for step in steps]


async def test_experiments_log_metrics_and_summarise_the_latest(store: ExperimentStore) -> None:
    draft = ExperimentDraft(UUID(int=1), "vision", "resnet-a", {"lr": 0.1}, ("baseline",))
    made = await store.create(ALICE, draft, NOW)
    assert (made.status, made.config, made.tags, made.finished_at) == (
        "running",
        {"lr": 0.1},
        ("baseline",),
        None,
    )
    assert await store.log(ALICE, made.id, _points("loss", range(0, 300), -0.01), NOW) == 300
    await store.log(ALICE, made.id, _points("acc", range(0, 10), 0.1), NOW)
    await store.log(ALICE, made.id, [MetricPoint("loss", 12, 100.0, NOW)], NOW)
    # Repeating a step overwrites it.
    await store.log(ALICE, made.id, [MetricPoint("acc", 9, 0.95, NOW)], NOW + timedelta(seconds=1))
    got = await store.get(ALICE, made.id)
    assert got is not None and got.summary == {"loss": pytest.approx(-2.99), "acc": 0.95}
    assert got.last_seen_at == NOW + timedelta(seconds=1)

    keys = {k.key: k for k in await store.keys(ALICE, made.id)}
    assert (keys["acc"].points, keys["acc"].last_step, keys["acc"].last_value) == (10, 9, 0.95)
    assert keys["loss"].points == 300
    # Exact extremes over every point, at the first step they were reached.
    assert (keys["loss"].min_value, keys["loss"].min_step) == (pytest.approx(-2.99), 299)
    assert (keys["loss"].max_value, keys["loss"].max_step) == (100.0, 12)
    assert (keys["acc"].min_value, keys["acc"].min_step) == (0.0, 0)
    assert (keys["acc"].max_value, keys["acc"].max_step) == (0.95, 9)
    tie = [MetricPoint("tie", step, value, NOW) for step, value in ((0, 1.0), (5, 2.0), (9, 2.0))]
    await store.log(ALICE, made.id, tie, NOW)
    tied = {k.key: k for k in await store.keys(ALICE, made.id)}["tie"]
    assert (tied.max_value, tied.max_step, tied.last_step) == (2.0, 5, 9)

    assert await store.metric_stats(ALICE, [made.id], "tie") == {made.id: tied}
    assert not await store.metric_stats(BOB, [made.id], "tie")
    assert not await store.metric_stats(ALICE, [made.id], "absent")
    series = await store.series(ALICE, made.id, ["loss", "acc", "missing"], 50)
    assert set(series) == {"loss", "acc"}
    loss = [p.step for p in series["loss"]]
    assert loss[0] == 0 and loss[-1] == 299 and len(loss) <= 51 and loss == sorted(loss)
    assert [p.step for p in series["acc"]] == list(range(10))

    # The same curves for several experiments at once; one without metrics is left out.
    empty = await store.create(ALICE, ExperimentDraft(UUID(int=77), "p", "empty"), NOW)
    many = await store.curves(ALICE, [made.id, empty.id, UUID(int=78)], 200, 50)
    assert many == {made.id: await store.series(ALICE, made.id, ["acc", "loss", "tie"], 50)}
    assert set((await store.curves(ALICE, [made.id], 2, 50))[made.id]) == {"acc", "loss"}

    with pytest.raises(InvalidMetrics):
        await store.log(ALICE, made.id, [MetricPoint("bad key", 0, 1.0, NOW)], NOW)
    with pytest.raises(InvalidMetrics):
        await store.log(ALICE, made.id, [MetricPoint("x", 0, float("nan"), NOW)], NOW)
    too_many = [MetricPoint(f"k{i}", 0, 1.0, NOW) for i in range(MAX_KEYS)]
    with pytest.raises(InvalidMetrics):
        await store.log(ALICE, made.id, too_many, NOW)


async def test_document_limit_is_on_merged_bytes_and_rolls_back_the_batch(
    store: ExperimentStore,
) -> None:
    uid = UUID(int=88)
    with pytest.raises(InvalidMetrics, match="65536"):
        await store.create(ALICE, ExperimentDraft(uid, "p", "big", {"a": "数" * 22000}), NOW)
    assert await store.get(ALICE, uid) is None
    await store.create(ALICE, ExperimentDraft(uid, "p", "run", {"a": "数" * 11000}), NOW)
    # {"a": ""} takes nine bytes, with UTF-8 contents bringing it exactly to 65536.
    boundary = "数" * 21842 + "x"
    before = await store.update(ALICE, uid, ExperimentChanges(summary={"a": boundary}), NOW)
    later = NOW + timedelta(seconds=1)
    for changes in (
        ExperimentChanges(config={"b": "数" * 11000}),
        ExperimentChanges(summary={"a": boundary + "x"}),
        ExperimentChanges(status="finished", summary={"b": 2}),
    ):
        with pytest.raises(InvalidMetrics, match="65536"):
            await store.update(ALICE, uid, changes, later)
    with pytest.raises(InvalidMetrics, match="65536"):
        await store.log(ALICE, uid, _points("loss", range(3)), later)
    assert await store.get(ALICE, uid) == before
    assert not await store.keys(ALICE, uid)
    done = await store.update(ALICE, uid, ExperimentChanges(status="finished"), later)
    assert done.finished_at == later and done.summary == before.summary


async def test_metric_keys_can_overflow_the_summary_before_the_key_limit(
    store: ExperimentStore,
) -> None:
    uid = UUID(int=89)
    await store.create(ALICE, ExperimentDraft(uid, "p", "run"), NOW)
    points = [MetricPoint(f"m{n:0127}", 0, 1.0, NOW) for n in range(MAX_KEYS)]
    assert await store.log(ALICE, uid, points[:250], NOW) == 250
    with pytest.raises(InvalidMetrics, match="65536"):
        await store.log(ALICE, uid, points[250:], NOW)
    assert len(await store.keys(ALICE, uid)) == 250
    saved = await store.get(ALICE, uid)
    assert saved is not None and len(saved.summary) == 250


async def test_status_changes_set_the_finish_time(store: ExperimentStore) -> None:
    made = await store.create(ALICE, ExperimentDraft(UUID(int=2), "nlp", "bert"), NOW)
    later = NOW + timedelta(minutes=5)
    done = await store.update(
        ALICE,
        made.id,
        ExperimentChanges(status="finished", summary={"best": 0.9}, notes="good", config={"b": 2}),
        later,
    )
    assert (done.status, done.finished_at, done.summary, done.notes, done.config) == (
        "finished",
        later,
        {"best": 0.9},
        "good",
        {"b": 2},
    )
    resumed = await store.update(ALICE, made.id, ExperimentChanges(status="running"), later)
    assert resumed.finished_at is None


async def test_pages_projects_and_stale_runs(store: ExperimentStore) -> None:
    for number in range(5):
        await store.create(
            ALICE,
            ExperimentDraft(UUID(int=10 + number), "vision" if number < 3 else "nlp", f"r{number}"),
            NOW + timedelta(seconds=number),
        )
    first = await store.page(ALICE, limit=2)
    assert [e.name for e in first.items] == ["r4", "r3"] and first.next_cursor is not None
    second = await store.page(ALICE, limit=10, cursor=first.next_cursor)
    assert [e.name for e in second.items] == ["r2", "r1", "r0"] and second.next_cursor is None
    assert [e.name for e in (await store.page(ALICE, project="nlp")).items] == ["r4", "r3"]
    projects = {p.project: p for p in await store.projects(ALICE)}
    assert (projects["vision"].experiments, projects["vision"].running) == (3, 3)

    marked = await store.mark_stale(ALICE, NOW + timedelta(seconds=2), NOW + timedelta(hours=1))
    assert marked == 2
    crashed = await store.page(ALICE, status="crashed")
    assert {e.name for e in crashed.items} == {"r0", "r1"}
    assert all(e.finished_at is not None for e in crashed.items)


async def test_other_tenants_see_nothing(store: ExperimentStore) -> None:
    made = await store.create(ALICE, ExperimentDraft(UUID(int=30), "p", "mine"), NOW)
    await store.log(ALICE, made.id, _points("loss", range(3)), NOW)
    assert await store.get(BOB, made.id) is None
    assert (await store.page(BOB)).items == []
    assert await store.projects(BOB) == []
    assert await store.mark_stale(BOB, NOW + timedelta(days=1), NOW) == 0
    assert await store.curves(BOB, [made.id], 200, 10) == {}
    for attempt in (
        store.update(BOB, made.id, ExperimentChanges(status="failed"), NOW),
        store.log(BOB, made.id, _points("loss", range(1)), NOW),
        store.keys(BOB, made.id),
        store.series(BOB, made.id, ["loss"], 10),
        store.delete(BOB, made.id),
    ):
        with pytest.raises(ExperimentNotFound):
            await attempt
    await store.delete(ALICE, made.id)
    assert await store.get(ALICE, made.id) is None
