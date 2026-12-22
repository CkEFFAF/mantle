"""Auto rules, firing deduplication and approval isolation."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import group_db as group_db
from test_research_store import ME, NOW, SCOPE, THEM, uid

from mantle.substrate.database import Database
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_auto import PostgresAutoStore
from mantle.substrate.research_auto_fakes import InMemoryAutoStore
from mantle.substrate.research_auto_protocol import (
    AutoConflict,
    AutoNotFound,
    AutoNotice,
    AutoRule,
    AutoStore,
    Firing,
    InvalidAuto,
    StopRequest,
)
from mantle.substrate.research_protocol import Idea, Variant
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo

RUN = uid(22)
SECOND = SCOPE + "2"
ARCHIVED = SCOPE + "3"


@pytest.fixture
async def auto_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    try:
        await PostgresExperimentStore(group_db).create(
            ME, ExperimentDraft(RUN, "vision", "train", {}, ()), NOW
        )
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.research_auto_rules WHERE owner_id=%s", (ME.user_id,))
            conn.execute("DELETE FROM public.experiments WHERE owner_id=%s", (ME.user_id,))
            conn.execute("DELETE FROM public.research_ideas WHERE owner_id=%s", (ME.user_id,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def auto(request: pytest.FixtureRequest) -> AutoStore:
    if request.param == "postgres":
        return PostgresAutoStore(request.getfixturevalue("auto_db"))
    store = InMemoryAutoStore()
    store.experiments.add((ME.user_id, RUN))
    return store


async def test_auto_firing_is_unique_and_private(auto: AutoStore) -> None:
    template = AutoRule(uid(21), SCOPE, "Alert", {"kind": "exp.run.error"}, ({"do": "notify"},))
    with pytest.raises(InvalidAuto):
        await auto.save_rule(ME, replace(template, trigger={"kind": "unknown"}), NOW)
    rule = await auto.save_rule(ME, template, NOW)
    assert await auto.rules(ME, SCOPE) == [rule] and await auto.rules(THEM, SCOPE) == []
    change = await auto.save_rule(ME, replace(rule, enabled=False), NOW, expected=1)
    assert change.version == 2 and not change.enabled
    with pytest.raises(AutoConflict):
        await auto.save_rule(ME, rule, NOW, expected=1)
    f = Firing(uid(23), rule.id, uid(24), "run:error", "done", run_id=RUN)
    result = await asyncio.gather(
        auto.record(ME, f, NOW), auto.record(ME, replace(f, id=uid(25)), NOW)
    )
    saved = [row for row in result if row]
    assert len(saved) == 1 and await auto.firings(ME, rule_id=rule.id, run_id=RUN) == saved
    assert await auto.firings(THEM) == []
    with pytest.raises(AutoNotFound):
        await auto.record(THEM, f, NOW)
    with pytest.raises(AutoNotFound):
        await auto.delete_rule(THEM, rule.id)
    with pytest.raises(AutoConflict):
        await auto.delete_rule(ME, rule.id, expected=99)
    await auto.delete_rule(ME, rule.id, expected=2)
    assert await auto.firings(ME) == []


async def test_stop_is_tenant_scoped_and_versioned(auto: AutoStore) -> None:
    stop = StopRequest(uid(30), SCOPE, RUN, None, "budget")
    with pytest.raises(AutoNotFound):
        await auto.request_stop(THEM, stop, NOW)
    requested = await auto.request_stop(ME, stop, NOW)
    assert await auto.stops(ME, scope_id=SCOPE) == [requested]
    assert await auto.stops(THEM) == []
    with pytest.raises(AutoNotFound):
        await auto.set_stop(THEM, stop.id, "approved", 1)
    with pytest.raises(AutoConflict):
        await auto.set_stop(ME, stop.id, "delivered", 1)
    await auto.set_stop(ME, stop.id, "approved", 1)
    with pytest.raises(AutoConflict):
        await auto.set_stop(ME, stop.id, "rejected", 1)
    sent = await auto.set_stop(ME, stop.id, "delivered", 2)
    assert await auto.stops(ME) == [] and await auto.stops(ME, states=("delivered",)) == [sent]
    with pytest.raises(AutoConflict):
        await auto.set_stop(ME, stop.id, "approved", sent.version)


async def test_firing_reservation_can_only_be_completed_once_by_its_owner(auto: AutoStore) -> None:
    rule = AutoRule(uid(31), SCOPE, "Alert", {"kind": "exp.run.error"}, ({"do": "notify"},))
    await auto.save_rule(ME, rule, NOW)
    pending = Firing(uid(32), rule.id, uid(33), "error", "failed", ({"interrupted": True},))
    assert await auto.record(ME, pending, NOW)
    done = replace(pending, outcome="done", actions=({"do": "notify", "ok": True},))
    with pytest.raises(AutoNotFound):
        await auto.finish_firing(THEM, done)
    assert await auto.finish_firing(ME, done) == replace(done, created_at=NOW)
    with pytest.raises(AutoNotFound):
        await auto.finish_firing(ME, done)
    assert await auto.record(ME, replace(pending, id=uid(34)), NOW) is None


@pytest.fixture
async def notices(auto: AutoStore, request: pytest.FixtureRequest) -> AutoStore:
    if isinstance(auto, InMemoryAutoStore):
        auto.active_projects.update((ME.user_id, scope) for scope in (SCOPE, SECOND))
        auto.run_projects[ME.user_id, RUN] = SCOPE
    else:
        db: Database = request.getfixturevalue("auto_db")
        async with db.tenant_transaction(ME) as conn:
            for scope in (SCOPE, SECOND, ARCHIVED):
                await conn.execute(
                    """INSERT INTO public.scopes(id,owner_kind,owner_id,kind,status)
                    VALUES ($1,'user',$2,'project',$3)""",
                    scope,
                    ME.user_id,
                    "archived" if scope == ARCHIVED else "active",
                )
        archive = PostgresResearchStore(db)
        await archive.save_idea(ME, Idea(uid(40), SCOPE, "cnn", "Network"), NOW)
        await archive.save_variant(ME, Variant(uid(41), uid(40), "v1", "Baseline"), NOW)
        await PostgresRunInfoStore(db).save(ME, RunInfo(RUN, uid(41)), NOW)
    return auto


async def test_notices_filter_project_and_verified_actions_before_limit(notices: AutoStore) -> None:
    rule = AutoRule(uid(50), SCOPE, "Alert", {"kind": "exp.run.error"}, ({"do": "notify"},))
    for idx, scope in enumerate((SCOPE, SECOND, ARCHIVED, SCOPE + "4")):
        await notices.save_rule(ME, replace(rule, id=uid(50 + idx), scope_id=scope), NOW)
    first = Firing(uid(60), rule.id, uid(59), "first", "done", ({"do": "notify", "ok": True},), RUN)
    second = replace(
        first,
        id=uid(61),
        rule_id=uid(51),
        dedupe_key="second",
        outcome="needs_approval",
        actions=(*first.actions, {"do": "propose_baseline", "ok": True}),
    )
    later = NOW + timedelta(seconds=1)
    assert await notices.record(ME, first, NOW)
    assert await notices.record(ME, second, later)
    for idx, hidden in enumerate(
        (
            replace(first, rule_id=uid(52)),
            replace(first, rule_id=uid(53)),
            replace(first, outcome="dry_run"),
            replace(first, outcome="failed"),
            replace(first, actions=({"do": "notify", "ok": 1},)),
            replace(first, actions=({"do": "notify", "ok": False}, {"do": "requeue", "ok": True})),
            replace(
                first, actions=({"do": "propose_baseline", "ok": True, "skipped": "not notable"},)
            ),
        )
    ):
        assert await notices.record(
            ME, replace(hidden, id=uid(62 + idx), dedupe_key=str(idx)), later
        )
    a = AutoNotice(SCOPE, first.id, first.rule_id, NOW, RUN, False)
    b = AutoNotice(SECOND, second.id, second.rule_id, later, None, True)
    assert await notices.notices(ME, scope_id=SCOPE, since=NOW, limit=1) == [a]
    assert await notices.notices(ME, scope_id=None, since=NOW) == [b, a]
    assert await notices.notices(ME, scope_id=None, since=later) == [b]
    assert await notices.notices(THEM, scope_id=None, since=NOW) == []
    assert await notices.notices(THEM, scope_id=SCOPE, since=NOW) == []
    await notices.delete_rule(ME, first.rule_id)
    assert await notices.notices(ME, scope_id=SCOPE, since=NOW) == []
