"""Which queued experiment starts where, why one waits, and what happens to a vanished process."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from mantle.research.queue import LOST, choose, outcome, waiting
from mantle.substrate.research_protocol import SIDE_TAG
from mantle.substrate.research_queue_protocol import GpuStatus, Queue, QueueItem
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import DEVICE, ME, OTHER, RUN, SCOPE, Lab

AWAY = UUID(int=9001)


def card(index: int = 0, *, idle: int = 9, device: UUID = DEVICE, total: int = 24_576) -> GpuStatus:
    return GpuStatus(device, index, "RTX", str(index), 0, 10, total, idle_samples=idle)


def item(rank: int, **resources: object) -> QueueItem:
    return QueueItem(
        UUID(int=500 + rank), SCOPE, RUN, "train", "/lab", rank, resources={"gpus": 1, **resources}
    )


def test_an_item_for_another_device_does_not_hold_this_one_up():
    pinned, here = item(0, device_id=str(AWAY)), item(1)
    assert choose([pinned, here], DEVICE, [card()], False) == (here, (0,))
    too_big = item(0, min_mem_gb=80)
    assert choose([too_big, here], DEVICE, [card()], False) == (here, (0,))
    two = item(0, gpus=2)
    assert choose([two, here], DEVICE, [card()], False, None, [card()]) == (here, (0,))


def test_an_item_that_could_run_here_keeps_its_turn_unless_backfill_is_on():
    two, one = item(0, gpus=2), item(1)
    cards = [card(0), card(1, idle=0)]
    assert choose([two, one], DEVICE, cards[:1], False, None, cards) is None
    assert choose([two, one], DEVICE, cards[:1], True, None, cards) == (one, (0,))
    # The turn holds for every place in the queue, not only the first.
    away = item(0, device_id=str(AWAY))
    two, one = replace(two, rank=1), replace(one, rank=2)
    assert choose([away, two, one], DEVICE, cards[:1], False, None, cards) is None


def test_why_an_item_waits():
    queue, first, second = Queue(SCOPE), item(0), item(1)
    here = {DEVICE: [card()]}

    def why(which: QueueItem, q: Queue = queue, cards=here, free=here) -> str:
        return waiting(which, [first, second], q, cards, free)

    assert why(first) == "soon"
    assert why(first, free={DEVICE: []}) == "no_card"
    assert why(second) == "behind"
    assert why(second, replace(queue, backfill=True)) == "soon"
    assert why(first, replace(queue, held=True)) == "held"
    assert why(first, cards={}, free={}) == "offline"
    assert waiting(item(0, device_id=str(AWAY)), [], queue, here, here) == "offline"
    assert waiting(item(0, gpus=4), [], queue, here, here) == "unplaceable"


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ("退出码 0", ("ok", 0)),
        ("退出码 1", ("failed", 1)),
        ("退出码 143", ("stopped", 143)),
        ("退出码 -15", ("stopped", -15)),
        (LOST, ("lost", None)),
        ("", None),
    ],
)
def test_outcome(note, expected):
    assert outcome(replace(item(0), state="done", note=note)) == expected
    assert outcome(replace(item(0), note=note)) is None


async def running(lab: Lab) -> QueueItem:
    v = await lab.variant()
    row, _ = await lab.queue.submit(ME, SCOPE, v.id, "train", "/lab")
    await lab.idle()
    assert await lab.queue.claim(ME, SCOPE, DEVICE)
    return await lab.queue.started(ME, row.id)


async def test_a_vanished_process_frees_its_card_and_a_living_one_is_left_alone():
    lab = Lab()
    row = await running(lab)
    assert await lab.queue.lost(ME, SCOPE, DEVICE, set()) == []  # Two idle samples prove nothing.
    for _ in range(3):
        await lab.idle()
    assert await lab.queue.lost(ME, SCOPE, DEVICE, {row.id}) == []
    assert (
        await lab.queue.lost(
            OTHER, SCOPE.replace(str(ME.user_id), str(OTHER.user_id)), DEVICE, set()
        )
        == []
    )
    (gone,) = await lab.queue.lost(ME, SCOPE, DEVICE, set())
    assert (gone.id, gone.state, gone.note) == (row.id, "done", LOST)
    assert await lab.queue.lost(ME, SCOPE, DEVICE, set()) == []

    again = await lab.queue.requeue(ME, row.id)
    await lab.queue.claim(ME, SCOPE, DEVICE)
    await lab.queue.started(ME, again.id)
    for _ in range(5):
        await lab.queue.report(ME, DEVICE, [replace(card(), mem_used_mb=6000)])
    assert await lab.queue.lost(ME, SCOPE, DEVICE, set()) == []


async def test_overview_tells_silent_workers_from_present_ones():
    lab = Lab()
    v = await lab.variant()
    row, _ = await lab.queue.submit(ME, SCOPE, v.id, "train", "/lab")
    places, why = await lab.queue.overview(ME, Queue(SCOPE), [row])
    assert (places, why) == ([], {row.id: "offline"})
    await lab.idle()
    (place,), why = await lab.queue.overview(ME, Queue(SCOPE), [row])
    assert (place.online, place.gpus, place.free, why[row.id]) == (True, 1, 1, "soon")
    lab.clock.advance(timedelta(minutes=4))
    (place,), why = await lab.queue.overview(ME, Queue(SCOPE), [row])
    assert (place.online, place.free, why[row.id]) == (False, 0, "offline")
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None


@pytest.mark.parametrize("offset", [-241, 1])
async def test_one_bad_timestamp_invalidates_the_device_snapshot_for_all_planners(offset):
    lab = Lab()
    row, _ = await lab.queue.submit(ME, SCOPE, (await lab.variant()).id, "train", "/lab")
    await lab.idle()
    lab.queue_store._gpus[ME.user_id, DEVICE].append(
        replace(card(), sampled_at=lab.clock.now() + timedelta(seconds=offset))
    )
    (place,), why = await lab.queue.overview(ME, Queue(SCOPE), [row])
    assert not place.online and not place.free and why[row.id] == "offline"
    assert not await lab.queue.left(ME, SCOPE)
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None
    await lab.idle()
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is not None


async def test_only_fresh_samples_after_start_can_close_a_missing_process():
    lab = Lab()
    for _ in range(3):
        await lab.idle()
    row = await running(lab)
    lab.clock.advance(timedelta(seconds=1))
    assert await lab.queue.lost(ME, SCOPE, DEVICE, set()) == []
    for _ in range(2):
        await lab.idle()
    assert await lab.queue.lost(ME, SCOPE, DEVICE, set()) == []
    await lab.idle()
    lab.clock.advance(timedelta(minutes=4))
    assert await lab.queue.lost(ME, SCOPE, DEVICE, set()) == []
    await lab.idle()
    assert await lab.queue.lost(ME, SCOPE, DEVICE, set()) == []
    for _ in range(2):
        await lab.idle()
    assert [item.id for item in await lab.queue.lost(ME, SCOPE, DEVICE, set())] == [row.id]


async def test_settings_keep_omitted_fields_and_reject_stale_edits(api):
    api.browser()
    patch = api.client.patch
    bound = {"scope": SCOPE, "allowed_devices": [str(DEVICE)]}
    first = (await patch("queue", json=bound)).json()
    toggle = {"scope": SCOPE, "backfill": True, "revision": first["revision"]}
    second = (await patch("queue", json=toggle)).json()
    assert second["backfill"] and second["allowed_devices"] == [str(DEVICE)]
    conflict = await patch("queue", json={**toggle, "backfill": False})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["details"] == {
        "reason": "queue_changed",
        "revision": second["revision"],
    }
    empty = (await patch("queue", json={"scope": SCOPE, "allowed_devices": []})).json()
    assert empty["allowed_devices"] == [] and empty["backfill"]
    for field in ("backfill", "allowed_devices", "revision"):
        assert (await patch("queue", json={"scope": SCOPE, field: None})).status_code == 422
    api.browser(OTHER)
    assert (await patch("queue", json=bound)).status_code == 404
    api.token("experiments.read")
    assert (await patch("queue", json=bound)).status_code == 403


@pytest.mark.parametrize("change", ["hold", "devices", "revision"])
async def test_claim_rechecks_the_queue_after_choosing_a_card(monkeypatch, change):
    lab = Lab()
    row, _ = await lab.queue.submit(ME, SCOPE, (await lab.variant()).id, "train", "/lab")
    await lab.idle()
    store = lab.queue_store
    transition = store.transition

    async def change_before_dispatch(*args, **kwargs):
        if change == "hold":
            await store.hold(ME, SCOPE, True)
        else:
            bound = (AWAY,) if change == "devices" else ()
            await store.set_queue(ME, Queue(SCOPE, backfill=True, allowed_devices=bound))
        return await transition(*args, **kwargs)

    monkeypatch.setattr(store, "transition", change_before_dispatch)
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None
    assert (await store.get_item(ME, row.id)).state == "queued"


async def test_one_card_is_not_given_to_two_projects_at_once(monkeypatch):
    lab, other = Lab(), SCOPE + "-other"
    first = await lab.variant()
    idea = await lab.archive.create_idea(ME, other, "other", "Other")
    second = await lab.archive.derive(ME, idea.id, "v1", "Other", config={})
    lab.queue_store.variants.add((ME.user_id, second.id))
    await lab.idle()
    for scope, variant in ((SCOPE, first), (other, second)):
        await lab.queue.submit(
            ME, scope, variant.id, "train", "/lab", resources={"mode": "exclusive"}
        )
    transition, chosen, both = lab.queue_store.transition, [], asyncio.Event()

    async def after_both_have_chosen(*args, **kwargs):
        chosen.append(args)
        if len(chosen) == 2:
            both.set()
        await both.wait()
        return await transition(*args, **kwargs)

    monkeypatch.setattr(lab.queue_store, "transition", after_both_have_chosen)
    async with asyncio.timeout(5):
        got = await asyncio.gather(
            *(lab.queue.claim(ME, scope, DEVICE) for scope in (SCOPE, other))
        )
    assert len(chosen) == 2 and [c.gpus for c in got if c] == [(2,)]


async def test_named_foreign_gpu_process_keeps_the_same_headroom_as_anonymous(api):
    api.browser()
    lab = api.lab
    lab.queue_store.devices.add((ME.user_id, DEVICE))
    await lab.queue.submit(
        ME, SCOPE, (await lab.variant()).id, "train", "/lab", resources={"gpu_mem_gb": 8}
    )
    for who in ({"os_user": "other"}, {"os_user": "another", "other": True}):
        sample = {
            "index": 0,
            "util_pct": 50,
            "mem_used_mb": 12288,
            "mem_total_mb": 24576,
            "processes": [{**who, "mem_mb": 12288, "ignored": "unused"}],
        }
        report = await api.client.post(f"queue/devices/{DEVICE}/gpus", json={"gpus": [sample]})
        assert report.json()[0]["processes"] == [{**who, "mem_mb": 12288}]
        (device,) = (await api.client.get("queue/room", params={"scope": SCOPE})).json()
        assert device["cards"][0]["free_gb"] == 5
        assert device["cards"][0]["others"] == 1
        assert await lab.queue.claim(ME, SCOPE, DEVICE) is None


async def test_requeue_and_claim_over_http(api):
    lab, client = api.lab, api.client
    row = await running(lab)
    api.browser()
    path = f"queue/items/{row.id}/requeue"
    assert (await client.post(path)).status_code == 409  # Still running.
    for _ in range(3):
        await lab.idle()
    old = {"scope": SCOPE, "device_id": str(DEVICE)}
    assert (await client.post("queue/claim", json=old)).json()["item"] is None
    view = (await client.get("queue", params={"scope": SCOPE})).json()
    assert [r["id"] for r in view["running"]] == [str(row.id)]  # An older worker proves nothing.
    assert (await client.post("queue/claim", json={**old, "running": []})).status_code == 200
    view = (await client.get("queue", params={"scope": SCOPE})).json()
    assert view["running"] == [] and view["recent"][0]["outcome"] == "lost"
    assert view["devices"][0]["name"] == "GPU box"
    assert view["devices"][0]["free"] == 1 and view["held"] is False

    api.browser(OTHER)
    assert (await client.post(path)).status_code == 404
    api.token("experiments.read")
    assert (await client.post(path)).status_code == 403
    api.browser()
    assert (await client.post(path)).json()["state"] == "queued"
    view = (await client.get("queue", params={"scope": SCOPE})).json()
    assert [r["waiting"] for r in view["queued"]] == ["soon"]


async def test_side_jobs_do_not_push_experiments_out_of_what_ended(api):
    lab, client = api.lab, api.client
    trained, _ = await lab.queue.submit(ME, SCOPE, (await lab.variant()).id, "train", "/lab")
    await lab.queue.cancel(ME, trained.id)
    idea = await lab.archive.create_idea(ME, SCOPE, "ops", "Side jobs", tags=(SIDE_TAG,))
    job = await lab.archive.derive(ME, idea.id, "logs", "Read logs")
    lab.queue_store.variants.add((ME.user_id, job.id))
    for _ in range(25):
        lab.clock.advance(timedelta(seconds=1))
        row, _ = await lab.queue.submit(ME, SCOPE, job.id, "tail a.log", "/lab")
        await lab.queue.cancel(ME, row.id)
    api.browser()
    recent = (await client.get("queue", params={"scope": SCOPE})).json()["recent"]
    assert len(recent) == 21 and recent[-1]["id"] == str(trained.id)
