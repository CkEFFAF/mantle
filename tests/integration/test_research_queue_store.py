"""Research queue ordering, leases and GPU contracts (0069, 0071)."""

import asyncio
from dataclasses import replace

import pytest
from research_fixtures import DEVICE, LATER, ME, NOW, RUN, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_fakes import InMemoryQueueStore
from mantle.substrate.research_queue_protocol import (
    GpuStatus,
    InvalidQueue,
    Queue,
    QueueChanged,
    QueueItem,
    QueueNotFound,
    QueueStore,
)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> QueueStore:
    if request.param == "postgres":
        return PostgresQueueStore(request.getfixturevalue("research_db"))
    fake = InMemoryQueueStore()
    fake.variants.add((ME.user_id, VARIANT))
    fake.devices.add((ME.user_id, DEVICE))
    fake.experiments.add((ME.user_id, RUN))
    return fake


def item(n: int) -> QueueItem:
    return QueueItem(uid(n), SCOPE, VARIANT, "train", "/work", resources={"gpus": 1})


async def test_queue_revision_permutation_and_single_dispatch(store: QueueStore) -> None:
    a, b = item(11), item(12)
    one, rev = await store.submit(ME, a, NOW)
    two, rev2 = await store.submit(ME, b, NOW)
    assert (one.rank, two.rank, rev, rev2) == (0, 1, 1, 2)
    for ids in ([a.id], [a.id, a.id], [b.id, uid(99)]):
        with pytest.raises(QueueChanged):
            await store.reorder(ME, SCOPE, 2, ids)
    changes = await asyncio.gather(
        *(store.reorder(ME, SCOPE, 2, [b.id, a.id]) for _ in range(2)), return_exceptions=True
    )
    assert changes.count(3) == 1
    assert [c.revision for c in changes if isinstance(c, QueueChanged)] == [3]
    assert [i.id for i in await store.items(ME, SCOPE)] == [b.id, a.id]
    results = await asyncio.gather(
        *(
            store.transition(
                ME, b.id, ("queued",), "dispatching", NOW, device_id=DEVICE, lease_until=LATER
            )
            for _ in range(2)
        ),
        return_exceptions=True,
    )
    [leased] = [r for r in results if isinstance(r, QueueItem)]
    assert [r.revision for r in results if isinstance(r, QueueChanged)] == [4]
    assert leased.lease_until == LATER and leased.device_id == DEVICE
    assert (await store.get_item(ME, a.id)).rank == 0
    running = await store.transition(ME, b.id, ("dispatching",), "running", NOW, run_id=RUN)
    assert running.run_id == RUN and running.started_at == NOW and running.lease_until is None
    done = await store.transition(ME, b.id, ("running",), "done", LATER, note="finished")
    assert done.ended_at == LATER and done.note == "finished"
    assert await store.items(ME, None, states=("done",)) == [done]
    assert (await store.queue(ME, SCOPE)).revision == 4


async def test_hold_updates_and_tenant_isolation(store: QueueStore) -> None:
    assert await store.queue(ME, SCOPE) == Queue(SCOPE)
    held = await store.hold(ME, SCOPE, True, "busy")
    updated = await store.set_queue(ME, Queue(SCOPE, backfill=True, allowed_devices=(DEVICE,)))
    assert updated == replace(held, revision=2, backfill=True, allowed_devices=(DEVICE,))
    draft = item(20)
    with pytest.raises(InvalidQueue, match="env"):
        await store.submit(ME, replace(draft, env={"PATH": "x"}), NOW)
    saved, rev = await store.submit(ME, draft, NOW)
    assert rev == 3
    edited = await store.transition(
        ME, saved.id, ("queued",), "queued", NOW, env={"HP_LR": "1"}, resources={"gpus": 2}
    )
    assert edited == replace(saved, version=2, env={"HP_LR": "1"}, resources={"gpus": 2})
    assert await store.items(THEM, SCOPE) == []
    assert await store.queue(THEM, SCOPE) == Queue(SCOPE)
    with pytest.raises(QueueNotFound):
        await store.get_item(THEM, saved.id)
    with pytest.raises(QueueNotFound):
        await store.submit(THEM, draft, NOW)
    with pytest.raises(QueueNotFound):
        await store.transition(THEM, saved.id, ("queued",), "cancelled", NOW)
    with pytest.raises(QueueChanged):
        await store.reorder(THEM, SCOPE, rev, [saved.id])
    await store.hold(THEM, SCOPE, False)
    await store.set_queue(THEM, Queue(SCOPE))
    assert await store.queue(ME, SCOPE) == replace(updated, revision=3)
    with pytest.raises(QueueNotFound):
        await store.transition(ME, saved.id, ("queued",), "dispatching", NOW, device_id=uid(99))
    assert await store.get_item(ME, saved.id) == edited


async def test_gpu_reports_replace_snapshot_and_count_consecutive_idle_samples(
    store: QueueStore,
) -> None:
    first = GpuStatus(DEVICE, 0, "GPU", "card0", 3, 100, 8192)
    second = replace(first, gpu_index=1, uuid="card1", processes=({"mem_mb": 1200},))
    rows = await store.report_gpus(ME, DEVICE, [first, second], NOW)
    assert [g.idle_samples for g in rows] == [1, 0]
    assert await store.gpus(ME, (DEVICE,)) == rows
    assert await store.gpus(ME, (uid(99),)) == []
    assert await store.gpus(THEM) == []
    with pytest.raises(QueueNotFound):
        await store.report_gpus(THEM, DEVICE, [first], LATER)
    with pytest.raises(QueueNotFound):
        await store.report_gpus(THEM, DEVICE, [], LATER)
    await store.report_gpus(ME, DEVICE, [first], LATER)
    assert await store.gpus(ME) == [replace(first, sampled_at=LATER, idle_samples=2)]
    [busy] = await store.report_gpus(ME, DEVICE, [replace(first, util_pct=5)], LATER)
    assert busy.idle_samples == 0


async def test_requeue_drops_the_previous_process_identity(store: QueueStore) -> None:
    row, _ = await store.submit(ME, item(90), NOW)
    await store.transition(ME, row.id, ("queued",), "dispatching", NOW, device_id=DEVICE)
    await store.transition(ME, row.id, ("dispatching",), "running", NOW, run_id=RUN)
    await store.transition(ME, row.id, ("running",), "done", LATER)
    retry = await store.transition(ME, row.id, ("done",), "queued", LATER)
    assert retry.started_at is None and retry.run_id is None and retry.device_id is None
    await store.transition(ME, row.id, ("queued",), "dispatching", LATER, device_id=DEVICE)
    current = await store.transition(ME, row.id, ("dispatching",), "running", LATER)
    assert current.started_at == LATER and current.run_id is None


async def test_a_waiting_item_changes_its_needs_and_keeps_its_place(store: QueueStore) -> None:
    first, _ = await store.submit(ME, item(41), NOW)
    second, revision = await store.submit(ME, item(42), NOW)
    needs = {"gpus": 1, "mode": "auto", "gpu_mem_gb": 6.5, "max_per_card": 3, "ram_gb": 14}
    changed = await store.transition(
        ME, first.id, ("queued",), "queued", NOW, expected_version=first.version, resources=needs
    )
    assert (changed.rank, changed.version, changed.resources) == (0, first.version + 1, needs)
    assert (await store.queue(ME, SCOPE)).revision == revision
    assert [i.id for i in await store.items(ME, SCOPE)] == [first.id, second.id]
    # A claim that still has the old needs in hand does not go through.
    with pytest.raises(QueueChanged):
        await store.transition(
            ME, first.id, ("queued",), "dispatching", NOW, expected_version=first.version
        )
    with pytest.raises(QueueNotFound):
        await store.transition(THEM, first.id, ("queued",), "queued", NOW, resources=needs)
    with pytest.raises(InvalidQueue, match="mode"):
        await store.submit(
            ME, replace(item(43), resources={"gpus": 1, "mode": "cpu", "gpu_mem_gb": 6}), NOW
        )


async def test_spare_cards_belong_to_the_device_and_its_owner(store: QueueStore) -> None:
    assert await store.spare_gpus(ME) == {}
    await store.set_spare_gpus(ME, DEVICE, 1)
    assert await store.spare_gpus(ME) == {DEVICE: 1}
    assert await store.spare_gpus(THEM) == {}
    for ctx, device in ((THEM, DEVICE), (ME, uid(99))):
        with pytest.raises(QueueNotFound):
            await store.set_spare_gpus(ctx, device, 2)
    for count in (-1, 17):
        with pytest.raises(InvalidQueue):
            await store.set_spare_gpus(ME, DEVICE, count)
    await store.set_spare_gpus(ME, DEVICE, 0)
    assert await store.spare_gpus(ME) == {}
