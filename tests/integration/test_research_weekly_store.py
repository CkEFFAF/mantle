"""The weekly report store: one issue a week, parts kept, runs read at their best step (0127)."""

from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import LATER, ME, NOW, RUN, SCOPE, SECOND, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db
from test_research_reports_store import DOC, FIND
from test_research_reports_store import report_db as report_db

from mantle.core.fakes import FakeClock
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentChanges, MetricPoint
from mantle.substrate.research_protocol import SIDE_TAG
from mantle.substrate.research_reports_protocol import ReportNotFound
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo
from mantle.substrate.research_weekly import PostgresWeeklyStore
from mantle.substrate.research_weekly_fakes import InMemoryWeeklyStore
from mantle.substrate.research_weekly_protocol import (
    InvalidWeekly,
    Issue,
    Value,
    WeeklyNotFound,
    WeeklyStore,
    WeekMaterial,
)

WEEK = timedelta(days=7)
ISSUE = Issue(uid(901), SCOPE, NOW - WEEK, NOW, {"picks": []})


def _store(db: Database) -> PostgresWeeklyStore:
    return PostgresWeeklyStore(db, PostgresEventLog(db, FakeClock(NOW)))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> WeeklyStore:
    if request.param == "postgres":
        return _store(request.getfixturevalue("report_db"))
    fake = InMemoryWeeklyStore()
    fake.zones[ME.user_id] = "Asia/Shanghai"
    return fake


async def test_one_issue_a_week_keeps_what_was_written(store: WeeklyStore) -> None:
    assert await store.timezone(ME) == "Asia/Shanghai"
    first = await store.save(ME, ISSUE, NOW)
    assert first.parts == {} and first.created_at == NOW and first.task_id is None
    done = await store.write(ME, first.id, "paper", {"say": "改了方法"}, LATER)
    assert done.parts == {"paper": {"say": "改了方法"}} and done.done_at is None
    done = await store.write(ME, first.id, "summary", {"headline": "好"}, LATER)
    assert done.done_at == LATER
    # New numbers for the same week: the texts and the end stay. New work opens it again.
    fresh = await store.save(ME, replace(ISSUE, id=uid(902), data={"picks": [1]}), LATER)
    assert fresh.id == first.id and fresh.parts == done.parts and fresh.done_at == LATER
    begun = replace(fresh, task_id=uid(903), started_at=LATER)
    assert (await store.save(ME, begun, LATER)).done_at is None
    kept = await store.save(ME, ISSUE, LATER)
    assert kept.task_id == uid(903) and kept.started_at == LATER
    old = replace(ISSUE, id=uid(904), period_start=NOW - 2 * WEEK, period_end=NOW - WEEK)
    await store.save(ME, old, LATER)
    assert [i.id for i in await store.issues(ME, SCOPE)] == [first.id, uid(904)]
    with pytest.raises(InvalidWeekly):
        await store.write(ME, first.id, "other", {}, LATER)


async def test_an_issue_is_the_owners_own(store: WeeklyStore) -> None:
    saved = await store.save(ME, ISSUE, NOW)
    assert await store.issues(THEM, SCOPE) == [] == await store.issues(ME, SCOPE + "-other")
    for call in (store.get(THEM, saved.id), store.write(THEM, saved.id, "paper", {}, NOW)):
        with pytest.raises(WeeklyNotFound):
            await call
    with pytest.raises(ReportNotFound):
        await store.save(THEM, ISSUE, NOW)
    assert await store.material(THEM, SCOPE, NOW - WEEK, LATER) == WeekMaterial()
    assert await store.values(THEM, [RUN], "val/a", ["val/a"]) == {}


@pytest.mark.integration
async def test_what_a_week_brought(report_db: Database, migrated_database: DatabaseUrls) -> None:
    store, experiments = _store(report_db), PostgresExperimentStore(report_db)
    runs = PostgresRunInfoStore(report_db)
    for run in (RUN, SECOND):
        await experiments.update(ME, run, ExperimentChanges(status="finished"), NOW)
        await runs.save(ME, RunInfo(run, VARIANT, end_reason="finished"), NOW)
    points = [
        MetricPoint(key, step, value, NOW)
        for key, line in {"val/a": (1.0, 3.0, 2.0), "val/b": (9.0, 5.0, 7.0)}.items()
        for step, value in enumerate(line)
    ]
    await experiments.log(ME, RUN, points, NOW)
    keys = ["val/a", "val/b"]
    assert await store.values(ME, [RUN, SECOND], "val/a", keys) == {
        RUN: [Value("val/a", 1, 3.0, 2.5), Value("val/b", 1, 5.0, 6.0)]
    }
    low = await store.values(ME, [RUN], "val/a", keys, lower=True)
    assert low[RUN] == [Value("val/a", 2, 2.0, 2.5), Value("val/b", 2, 7.0, 6.0)]
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(
            "INSERT INTO public.research_links(owner_kind,owner_id,id,src_kind,src_id,dst_kind,"
            "dst_id,rel,origin,created_at) VALUES ('user',%s,%s,'finding',%s,'run',%s,'evidence',"
            "'field',%s)",
            (ME.user_id, uid(905), FIND.id, RUN, NOW),
        )
    span = (NOW - WEEK, LATER)
    found = await store.material(ME, SCOPE, *span)
    assert {r.run_id for r in found.runs} == {RUN, SECOND}
    assert found.runs[0].ref == "tail/v1" and found.runs[0].ended_at == NOW
    # A finding that rests on a run rests on its variant.
    assert [(f.code, f.new, f.variants) for f in found.findings] == [("F-03", True, (VARIANT,))]
    assert [d.id for d in found.documents] == [DOC]
    async with report_db.tenant_transaction(ME) as conn:  # Side jobs are no experiments.
        await conn.execute(
            "UPDATE public.research_ideas SET tags=$2::text[] WHERE owner_id=$1",
            ME.user_id,
            [SIDE_TAG],
        )
    assert (await store.material(ME, SCOPE, *span)).runs == ()
