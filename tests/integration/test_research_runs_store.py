"""Research run side-table contract (0066)."""

from dataclasses import replace

import pytest
from research_fixtures import LATER, ME, NOW, RUN, SECOND, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_fakes import InMemoryRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo, RunInfoStore, RunNotFound


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> RunInfoStore:
    if request.param == "postgres":
        return PostgresRunInfoStore(request.getfixturevalue("research_db"))
    fake = InMemoryRunInfoStore()
    fake.experiments.update((ME.user_id, run) for run in (RUN, SECOND))
    fake.variants.add((ME.user_id, VARIANT))
    return fake


async def test_replace_run_info_and_filter_by_variant(store: RunInfoStore) -> None:
    draft = RunInfo(
        RUN, VARIANT, snapshot={"config": {"layers": [1, 2]}}, launched_by={"kind": "sdk"}
    )
    first = await store.save(ME, draft, NOW)
    assert first == replace(draft, updated_at=NOW)
    second = await store.save(ME, RunInfo(SECOND, VARIANT), NOW)
    finished = replace(
        first, end_reason="stopped_by_rule", end_note="plateau", outcome="poor", stop_rule_id=uid(8)
    )
    updated = await store.save(ME, finished, LATER)
    assert updated == replace(finished, updated_at=LATER)
    assert await store.get(ME, RUN) == updated
    assert await store.for_variant(ME, VARIANT) == [updated, second]
    assert await store.for_variant(THEM, VARIANT) == []
    # Several at once: the newest of each, in the order asked for; unknown ones add nothing.
    assert await store.for_variants(ME, [uid(98), VARIANT], 50) == [updated, second]
    assert await store.for_variants(ME, [VARIANT], 1) == [updated]
    assert await store.for_variants(THEM, [VARIANT], 50) == []
    with pytest.raises(RunNotFound):
        await store.get(THEM, RUN)
    with pytest.raises(RunNotFound):
        await store.save(THEM, draft, LATER)
    with pytest.raises(RunNotFound):
        await store.save(ME, replace(draft, variant_id=uid(99)), LATER)
    assert await store.get(ME, RUN) == updated
