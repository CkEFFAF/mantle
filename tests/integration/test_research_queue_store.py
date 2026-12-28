"""Research queue ordering, leases and GPU contracts (0069, 0071)."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest
from research_fixtures import DEVICE, LATER, ME, NOW, RUN, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.substrate.database import Database
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_protocol import SIDE_TAG, Idea, Variant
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
    assert await store.recent(ME, SCOPE) == [done]
    assert await store.recent(THEM, SCOPE) == []
    assert (await store.queue(ME, SCOPE)).revision == 4


@pytest.mark.integration
async def test_recent_ranks_each_kind_before_limiting_the_history(research_db: Database) -> None:
    store = PostgresQueueStore(research_db)
    archive = PostgresResearchStore(research_db)
    idea, side = uid(801), uid(802)
    await archive.save_idea(ME, Idea(idea, SCOPE, "ops", "Side jobs", tags=(SIDE_TAG,)), NOW)
    await archive.save_variant(ME, Variant(side, idea, "logs", "Logs"), NOW)
    # Late completion beats rank and submission time. Ties break by descending ID.
    async with research_db.tenant_transaction(ME) as conn:
        await conn.executemany(
            """
            INSERT INTO public.research_queue_items
                (owner_kind,owner_id,id,scope_id,variant_id,command,workdir,rank,state,submitted_at,ended_at)
            VALUES ('user',$1,$2,$3,$4,'run','/work',$5,$6,$7,$8)
            """,
            [
                (
                    ME.user_id,
                    uid(2000 + n),
                    SCOPE,
                    side if n % 2 else VARIANT,
                    n,
                    "queued" if n >= 1100 else ("done", "cancelled", "failed_to_start")[n % 3],
                    LATER if n < 2 else NOW,
                    None if n < 2 else LATER + timedelta(seconds=1) if n >= 1062 else NOW,
                )
                for n in range(1102)
            ],
        )
    recent = await store.recent(ME, SCOPE)
    assert [row.id for row in recent] == [uid(2000 + n) for n in [*range(1099, 1061, -1), 1, 0]]
    assert await store.recent(THEM, SCOPE) == []
    assert await store.recent(ME, SCOPE + "-other") == []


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


async def test_dispatch_checks_locked_queue_and_settings_use_optimistic_writes(store: QueueStore):
    row, rev = await store.submit(ME, item(201), NOW)
    changes = await asyncio.gather(
        *(
            store.set_queue(ME, Queue(SCOPE, backfill=True), expected_revision=rev)
            for _ in range(2)
        ),
        return_exceptions=True,
    )
    assert [r.revision for r in changes if isinstance(r, Queue)] == [rev + 1]
    assert [r.revision for r in changes if isinstance(r, QueueChanged)] == [rev + 1]

    async def dispatch(expected_revision: int) -> QueueItem:
        return await store.transition(
            ME,
            row.id,
            ("queued",),
            "dispatching",
            NOW,
            device_id=DEVICE,
            expected_revision=expected_revision,
            expected_version=row.version,
        )

    with pytest.raises(QueueChanged):
        await dispatch(rev)
    held = await store.hold(ME, SCOPE, True)
    with pytest.raises(QueueChanged):
        await dispatch(held.revision)
    await store.hold(ME, SCOPE, False)
    restricted = await store.set_queue(ME, Queue(SCOPE, allowed_devices=(uid(202),)))
    with pytest.raises(QueueChanged):
        await dispatch(restricted.revision)
    restored = await store.set_queue(ME, Queue(SCOPE, allowed_devices=(DEVICE,)))
    assert (await dispatch(restored.revision)).state == "dispatching"


async def test_queues_of_two_projects_cannot_place_items_on_one_device_unseen(store: QueueStore):
    rows = [item(211), replace(item(212), scope_id=SCOPE + "-other")]
    for row in rows:
        await store.submit(ME, row, NOW)

    async def dispatch(row: QueueItem, seen: list[UUID]) -> QueueItem:
        return await store.transition(
            ME, row.id, ("queued",), "dispatching", NOW, device_id=DEVICE, seen=seen
        )

    # Both counted the cards while the device was empty.
    results = await asyncio.gather(*(dispatch(row, []) for row in rows), return_exceptions=True)
    (first,) = [r for r in results if isinstance(r, QueueItem)]
    assert len([r for r in results if isinstance(r, QueueChanged)]) == 1
    (late,) = [row for row in rows if row.id != first.id]
    assert (await store.get_item(ME, late.id)).state == "queued"
    # Having seen the other one, it may share the device. One that is gone holds nothing up.
    await store.transition(ME, first.id, ("dispatching",), "running", NOW)
    with pytest.raises(QueueChanged):
        await dispatch(late, [])
    assert (await dispatch(late, [first.id, uid(213)])).state == "dispatching"


async def test_idle_counts_require_recent_samples_on_same_card_after_start(store: QueueStore):
    first = GpuStatus(DEVICE, 0, "GPU", "card0", 0, 0, 8192)
    second = replace(first, gpu_index=1, uuid="card1")
    for _ in range(6):
        await store.report_gpus(ME, DEVICE, [first, second], NOW)
    row, _ = await store.submit(ME, item(202), NOW)
    await store.transition(
        ME,
        row.id,
        ("queued",),
        "dispatching",
        NOW,
        device_id=DEVICE,
        resources={"gpus": 1, "assigned": [0]},
    )
    await store.transition(ME, row.id, ("dispatching",), "running", NOW)
    assert [g.idle_samples for g in await store.gpus(ME)] == [0, 6]
    cards = [first, replace(second, uuid="replacement")]
    assert [g.idle_samples for g in await store.report_gpus(ME, DEVICE, cards, LATER)] == [1, 1]
    later = LATER + timedelta(minutes=4)
    assert [g.idle_samples for g in await store.report_gpus(ME, DEVICE, cards, later)] == [1, 1]


async def test_requeue_drops_the_previous_process_identity(store: QueueStore) -> None:
    row, _ = await store.submit(ME, item(90), NOW)
    await store.transition(ME, row.id, ("queued",), "dispatching", NOW, device_id=DEVICE)
    await store.transition(ME, row.id, ("dispatching",), "running", NOW, run_id=RUN)
    course = {"way": "down", "metric": "loss", "best_step": 80, "best_value": 0.1, "after_best": 15}
    await store.set_course(ME, row.id, RUN, course)
    assert (await store.get_item(ME, row.id)).course == course
    await store.transition(ME, row.id, ("running",), "done", LATER)
    retry = await store.transition(ME, row.id, ("done",), "queued", LATER)
    assert retry.course is None
    assert retry.started_at is None and retry.run_id is None and retry.device_id is None
    await store.transition(ME, row.id, ("queued",), "dispatching", LATER, device_id=DEVICE)
    current = await store.transition(ME, row.id, ("dispatching",), "running", LATER)
    assert current.started_at == LATER and current.run_id is None
    await store.set_course(ME, row.id, RUN, course)
    assert (await store.get_item(ME, row.id)).course is None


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
