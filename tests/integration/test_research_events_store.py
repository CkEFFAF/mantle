"""Experiment events, de-duplication and class rule contracts (0067)."""

import asyncio
from dataclasses import replace

import pytest
from research_fixtures import LATER, ME, NOW, RUN, SCOPE, SECOND, THEM, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_events_fakes import InMemoryEventStore
from mantle.substrate.research_events_protocol import (
    ClassRule,
    Event,
    EventNotFound,
    EventStore,
    InvalidEvent,
)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> EventStore:
    if request.param == "postgres":
        return PostgresEventStore(request.getfixturevalue("research_db"))
    fake = InMemoryEventStore()
    fake.experiments.update((ME.user_id, run) for run in (RUN, SECOND))
    return fake


async def test_error_merge_retry_order_and_retention(store: EventStore) -> None:
    fp = "01234567abcd"
    event = Event(
        uid(20), SCOPE, "exp.run.error", "sdk", RUN, seq=4, fingerprint=fp, payload={"batch": 5}
    )
    first, created = await store.add(ME, event, NOW)
    assert created and first.sources == ("sdk",)
    assert await store.add(ME, replace(event, payload={}), LATER) == (first, False)
    other = replace(
        event, id=uid(21), source="supervisor", stderr_ref=uid(99), payload={"batch": 9, "code": 1}
    )
    merged, created = await store.add(ME, other, LATER)
    assert not created
    assert merged == replace(
        first, sources=("sdk", "supervisor"), stderr_ref=uid(99), payload={"batch": 5, "code": 1}
    )
    stage, _ = await store.add(ME, Event(uid(22), SCOPE, "exp.run.stage", "sdk", RUN, seq=2), LATER)
    latest, _ = await store.add(ME, replace(event, id=uid(23), run_id=SECOND), LATER)
    assert await store.events(ME, scope_id=SCOPE) == [stage, latest, merged]
    assert await store.events(ME, run_id=RUN) == [stage, merged]
    assert await store.events(ME, scope_id=SCOPE, kind=event.kind, limit=1) == [latest]
    assert await store.by_fingerprint(ME, SCOPE, fp) == [latest, merged]
    assert await store.events(THEM, run_id=RUN) == []
    assert await store.by_fingerprint(THEM, SCOPE, fp) == []
    assert await store.purge(THEM, LATER) == 0
    assert await store.purge(ME, LATER) == 1
    assert await store.events(ME, run_id=RUN) == [stage]
    with pytest.raises(EventNotFound):
        await store.add(THEM, event, LATER)


async def test_concurrent_exit_reports_create_one_logical_event(store: EventStore) -> None:
    for n, kind in enumerate(("exp.run.stalled", "exp.run.error", "exp.run.finished")):
        pairs = await asyncio.gather(
            *(
                store.add(ME, Event(uid(30 + n * 3 + i), SCOPE, kind, source, RUN), NOW)
                for i, source in enumerate(("sdk", "supervisor", "server"))
            )
        )
        assert sum(created for _, created in pairs) == 1
        [merged] = await store.events(ME, run_id=RUN, kind=kind)
        assert set(merged.sources) == {"sdk", "supervisor", "server"}


async def test_rule_validation_scope_and_isolation(store: EventStore) -> None:
    rule = ClassRule(uid(10), SCOPE, "oom", "GPU", "stderr")
    assert await store.save_rule(ME, rule, NOW) == rule
    updated = await store.save_rule(ME, replace(rule, pattern="CUDA", scope_id="different"), LATER)
    assert updated == replace(rule, pattern="CUDA", version=2)
    assert await store.rules(ME, SCOPE) == [updated]
    assert await store.rules(THEM, SCOPE) == []
    with pytest.raises(InvalidEvent, match="pattern"):
        await store.save_rule(ME, replace(rule, pattern="("), LATER)
    with pytest.raises(EventNotFound):
        await store.delete_rule(THEM, rule.id)
    await store.delete_rule(ME, rule.id)
    assert await store.rules(ME, SCOPE) == []
