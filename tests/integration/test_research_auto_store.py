"""Auto rules, firing deduplication and approval isolation."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import group_db as group_db
from test_research_store import ME, NOW, SCOPE, THEM, uid

from mantle.substrate.database import Database
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.research_auto import PostgresAutoStore
from mantle.substrate.research_auto_fakes import InMemoryAutoStore
from mantle.substrate.research_auto_protocol import (
    AutoConflict,
    AutoNotFound,
    AutoRule,
    AutoStore,
    Firing,
    InvalidAuto,
    StopRequest,
)

RUN = uid(22)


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
    await auto.delete_rule(ME, rule.id)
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
