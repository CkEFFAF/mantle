"""Only complete run, variant, item and owner links can contribute epoch timings."""

import pytest
from research_fixtures import DEVICE, LATER, ME, NOW, RUN, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.substrate.database import Database
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_fakes import InMemoryQueueStore
from mantle.substrate.research_queue_protocol import EpochSamples, QueueItem, QueueStore
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo

ITEM = uid(151)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def eta_store(request: pytest.FixtureRequest) -> tuple[QueueStore, Database | None]:
    if request.param == "postgres":
        db = request.getfixturevalue("research_db")
        return PostgresQueueStore(db), db
    fake = InMemoryQueueStore()
    fake.variants.add((ME.user_id, VARIANT))
    fake.experiments.add((ME.user_id, RUN))
    fake.devices.add((ME.user_id, DEVICE))
    return fake, None


async def test_only_current_project_run_gets_latest_five_epoch_times(
    eta_store: tuple[QueueStore, Database | None],
) -> None:
    store, db = eta_store
    item = QueueItem(ITEM, SCOPE, VARIANT, "train", "/work")
    await store.submit(ME, item, NOW)
    await store.transition(
        ME, ITEM, ("queued",), "dispatching", NOW, device_id=DEVICE, lease_until=LATER
    )
    await store.transition(ME, ITEM, ("dispatching",), "running", NOW, run_id=RUN)
    points = tuple((i, float(i + 1)) for i in range(7))
    if db is not None:
        async with db.tenant_transaction(ME) as conn:
            await conn.execute(
                """UPDATE public.experiments SET config='{"epochs":12}' WHERE id=$1""", RUN
            )
            await conn.executemany(
                """INSERT INTO public.experiment_metrics(owner_kind,owner_id,experiment_id,key,step,value,at)
            VALUES('user',$1,$2,'epoch_seconds',$3,$4,$5)""",
                [(ME.user_id, RUN, i, v, NOW) for i, v in points],
            )
        runs = PostgresRunInfoStore(db)
        await runs.save(ME, RunInfo(RUN, VARIANT), NOW)
        assert await store.epoch_samples(ME, SCOPE) == {}
        await runs.save(ME, RunInfo(RUN, VARIANT, ITEM), NOW)
    else:
        assert isinstance(store, InMemoryQueueStore)
        store.samples[(ME.user_id, SCOPE, ITEM, uid(152))] = EpochSamples(RUN, 12, points)
        assert await store.epoch_samples(ME, SCOPE) == {}
        store.samples[(ME.user_id, SCOPE, ITEM, VARIANT)] = EpochSamples(RUN, 12, points)
    assert await store.epoch_samples(THEM, SCOPE) == {}
    assert await store.epoch_samples(ME, SCOPE + "-other") == {}
    assert await store.epoch_samples(ME, SCOPE) == {ITEM: EpochSamples(RUN, 12, points[::-1][:5])}
    await store.transition(ME, ITEM, ("running",), "done", LATER)
    assert await store.epoch_samples(ME, SCOPE) == {}
