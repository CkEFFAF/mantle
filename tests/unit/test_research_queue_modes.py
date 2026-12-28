"""Items that need different things from a machine: whole cards, part of a card, or only CPU."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from mantle_sdk import _cli
from mantle_sdk._client import Client

from mantle.research import placement
from mantle.research.placement import Host, choose, fits, room, waiting, waiting_all, whole
from mantle.research.planning import describe
from mantle.research.queue import Queues, Spare
from mantle.substrate.research_queue_protocol import (
    GpuStatus,
    InvalidQueue,
    Queue,
    QueueChanged,
    QueueItem,
    QueueNotFound,
    check_item,
)
from tests.unit.test_research_queue_dispatch import AWAY, card, item
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import DEVICE, ME, OTHER, SCOPE, Lab

NOW = datetime(2026, 12, 27, tzinfo=UTC)


def shared(rank: int, gb: float = 6, **more: object) -> QueueItem:
    return item(rank, mode="auto", gpu_mem_gb=gb, **more)


def on(which: QueueItem, *cards: int, age: float = 60) -> QueueItem:
    return replace(
        which,
        state="running",
        device_id=DEVICE,
        started_at=NOW - timedelta(minutes=age),
        resources={**which.resources, "assigned": list(cards)},
    )


def used(index: int, gb: float, *processes: float) -> GpuStatus:
    return replace(
        card(index, idle=0),
        mem_used_mb=int(gb * 1024),
        processes=tuple({"mem_mb": int(p * 1024)} for p in processes),
    )


def place(which: QueueItem, cards: list[GpuStatus], *active: QueueItem, host: Host | None = None):
    return fits(which, DEVICE, [], None, room(cards, active, host, NOW))


@pytest.mark.parametrize(
    "resources",
    [
        {"gpus": 1},
        {"gpus": 0, "cpus": 8, "ram_gb": 20.5},
        {"gpus": 1, "mode": "exclusive", "min_mem_gb": 20},
        {"gpus": 2, "mode": "auto", "gpu_mem_gb": 6, "max_per_card": 3},
        {"gpus": 0, "mode": "cpu", "cpus": 4},
    ],
)
def test_needs_that_make_sense(resources):
    check_item(replace(item(0), resources=resources))


@pytest.mark.parametrize(
    ("resources", "field"),
    [
        ({"gpus": True}, "resources"),
        ({"gpus": 1, "mode": "half"}, "mode"),
        ({"gpus": 0, "mode": "auto", "gpu_mem_gb": 6}, "mode"),
        ({"gpus": 0, "mode": "exclusive"}, "mode"),
        ({"gpus": 1, "mode": "cpu"}, "mode"),
        ({"gpus": 1, "gpu_mem_gb": 0}, "gpu_mem_gb"),
        ({"gpus": 1, "mode": "exclusive", "gpu_mem_gb": 6}, "gpu_mem_gb"),
        ({"gpus": 0, "gpu_mem_gb": 6}, "gpu_mem_gb"),
        ({"gpus": 1, "reason": 3}, "reason"),
        ({"gpus": 1, "mode": "auto", "gpu_mem_gb": float("nan")}, "gpu_mem_gb"),
        ({"gpus": 1, "mode": "auto", "gpu_mem_gb": 6, "max_per_card": 0}, "max_per_card"),
        ({"gpus": 1, "mode": "exclusive", "max_per_card": 2}, "max_per_card"),
        ({"gpus": 1, "cpus": -1}, "cpus"),
        ({"gpus": 1, "ram_gb": "8"}, "ram_gb"),
        ({"gpus": 1, "disk_gb": 8}, "resources"),
    ],
)
def test_needs_that_do_not(resources, field):
    with pytest.raises(InvalidQueue, match=field):
        check_item(replace(item(0), resources=resources))


def test_an_empty_card_comes_first_and_sharing_second():
    cards = [used(0, 6, 6), card(1)]
    left = room(cards, [on(shared(0), 0)], None, NOW)
    for which in (shared(1), item(1), item(1, min_mem_gb=12)):
        assert fits(which, DEVICE, [cards[1]], None, left) == (1,)
    # No empty card: it shares when it fits. The card size it asked for stands in for its need.
    assert fits(shared(1), DEVICE, [], None, room(cards[:1], [], None, NOW)) == (0,)
    assert place(item(1, min_mem_gb=12), cards[:1]) == (0,)
    assert place(item(1, min_mem_gb=18), cards[:1]) is None
    assert place(item(1), cards[:1]) is None  # Nobody knows what it needs.
    assert place(item(1, mode="exclusive", min_mem_gb=1), cards[:1]) is None
    # A whole card is enough for an item that needs all of it.
    assert fits(shared(1, 24), DEVICE, [card()]) == (0,)


def test_a_sharing_item_joins_the_card_with_most_left():
    busy = [used(0, 12, 6, 6), used(1, 6, 6)]
    assert place(shared(0), busy) == (1,)  # Processes Mantle did not start take places as well.
    assert place(shared(0, max_per_card=3), [busy[0]]) == (0,)
    assert place(shared(0), [busy[0]]) is None
    assert place(shared(0, 18), [busy[1]]) is None  # 24 - 6 - 1 = 17 GB are left.
    assert place(shared(0, 17), [busy[1]]) == (1,)
    assert place(shared(0, gpus=2), [used(0, 0), used(1, 6, 6)]) == (0, 1)
    assert place(shared(0, min_mem_gb=40), [used(0, 0)]) is None


def test_the_tightest_limit_on_a_card_counts():
    cards = [used(0, 6, 6)]
    assert place(shared(1, max_per_card=4), cards, on(shared(0, max_per_card=1), 0)) is None
    assert place(shared(1, max_per_card=1), cards, on(shared(0, max_per_card=4), 0)) is None
    assert place(shared(1), cards, on(shared(0), 0)) == (0,)


def test_nobody_joins_an_item_that_has_the_card_to_itself():
    cards = [used(0, 2, 2)]
    assert place(shared(1), cards, on(item(0), 0)) is None
    # And an item that wants a card to itself does not join sharers, however little they use.
    free = [card()]
    assert fits(item(1), DEVICE, [], None, room(free, [on(shared(0), 0)], None, NOW)) is None


def test_memory_promised_to_items_that_just_started_is_not_given_away_twice():
    fresh = on(shared(0, 10, max_per_card=3), 0, age=1)
    assert place(shared(1, 12, max_per_card=3), [used(0, 1)], fresh) == (0,)
    assert place(shared(1, 13, max_per_card=3), [used(0, 1)], fresh) is None
    # Later the larger of what it stated and what the card shows counts.
    settled = on(shared(0, 10, max_per_card=3), 0)
    assert place(shared(1, 13, max_per_card=3), [used(0, 4, 4)], settled) == (0,)
    assert place(shared(1, 14, max_per_card=3), [used(0, 4, 4)], settled) is None
    assert place(shared(1, 13, max_per_card=3), [used(0, 14, 14)], settled) is None


def test_cpu_and_memory_are_shared_out():
    host = Host(28, 62, 35)
    cpu = item(1, mode="cpu", gpus=0, cpus=8, ram_gb=20)
    assert place(cpu, []) == ()  # Unknown sizes refuse nothing.
    assert place(cpu, [], host=host) == ()
    assert place(cpu, [], on(item(0, cpus=21)), host=host) is None
    assert place(cpu, [], host=replace(host, free_gb=21)) is None
    assert place(cpu, [], on(item(0, ram_gb=14), age=1), host=host) is None  # Not used yet.
    assert place(cpu, [], on(item(0, ram_gb=14)), host=host) == ()
    assert place(cpu, [], on(item(0, ram_gb=45)), host=replace(host, free_gb=None)) is None
    # The same holds for items with a card.
    assert place(shared(1, ram_gb=34), [used(0, 0)], host=host) is None


def test_backfill_keeps_a_card_for_an_item_that_wants_it_alone():
    cards = [used(0, 6, 6), used(1, 12, 6, 6)]
    left = room(cards, [], None, NOW)
    alone, small = item(0), shared(1, max_per_card=5)
    assert choose([alone, small], DEVICE, [], False, None, cards, left) is None
    # Card 0 empties first, so the smaller item goes to the other one.
    assert choose([alone, small], DEVICE, [], True, None, cards, left) == (small, (1,))
    both = item(0, gpus=2)
    assert choose([both, small], DEVICE, [], True, None, cards, left) is None
    never = item(0, gpus=3)
    assert choose([never, small], DEVICE, [], False, None, cards, left) == (small, (0,))


def test_why_an_item_that_shares_waits():
    def why(which: QueueItem, cards: list[GpuStatus], *before: QueueItem, backfill=False, **kw):
        left = {DEVICE: room(cards, kw.get("active", ()), kw.get("host"), NOW)}
        queue = Queue(SCOPE, backfill=backfill)
        return waiting(which, [*before, which], queue, {DEVICE: cards}, {DEVICE: []}, None, left)

    assert why(shared(0), [used(0, 6, 6)]) == "soon"
    assert why(shared(0), [used(0, 12, 6, 6)]) == "no_card"
    assert why(shared(0), [used(0, 20, 20)]) == "no_memory"
    assert why(shared(0, 25), [used(0, 0)]) == "unplaceable"
    small = Host(28, 62, 5)
    assert why(shared(0, ram_gb=14), [used(0, 0)], host=small) == "no_host"
    assert why(shared(0, ram_gb=61), [used(0, 0)], host=small) == "unplaceable"
    assert why(item(0, mode="cpu", gpus=0, cpus=40), [used(0, 0)], host=small) == "unplaceable"
    assert why(shared(1), [used(0, 6, 6)], item(0)) == "behind"
    assert why(shared(1), [used(0, 6, 6)], item(0), backfill=True) == "no_card"
    assert whole([card()]).seats[0].free_gb == 23


def test_batch_reasons_match_the_rank_by_rank_overview_across_devices():
    cards = {DEVICE: [used(0, 6, 6), card(1)], AWAY: [replace(used(0, 20, 20), device_id=AWAY)]}
    free = {DEVICE: cards[DEVICE][1:], AWAY: []}
    rooms = {
        DEVICE: room(cards[DEVICE], [on(shared(22), 0, age=1)], Host(8, 32, 5), NOW, spare=1),
        AWAY: room(cards[AWAY], [], Host(8, 32, 5), NOW),
    }
    rows = [
        item(0, gpus=4),
        shared(1, device_id=str(OTHER.user_id)),
        shared(2, ram_gb=10),
        shared(3, device_id=str(AWAY)),
        item(4, mode="exclusive", device_id=str(DEVICE)),
        shared(5),
        item(6, gpus=0, mode="cpu"),
        item(7, gpus=0, mode="cpu", cpus=90),
        item(8, code={"repo": "here"}),
    ]
    # The original per-item calculation on this queue, including mixed reasons on two devices.
    expected = {
        False: [
            "unplaceable",
            "offline",
            "no_host",
            "behind",
            "behind",
            "behind",
            "behind",
            "unplaceable",
            "behind",
        ],
        True: [
            "unplaceable",
            "offline",
            "no_host",
            "no_memory",
            "spare",
            "spare",
            "soon",
            "unplaceable",
            "no_card",
        ],
    }
    for backfill, reasons in expected.items():
        q = Queue(SCOPE, backfill=backfill)
        actual = waiting_all(rows[::-1], q, cards, free, {"here": {AWAY}}, rooms)
        assert [actual[i.id] for i in rows] == reasons
    assert set(waiting_all(rows, Queue(SCOPE, held=True), cards, free).values()) == {"held"}


def test_backfill_checks_each_device_a_bounded_number_of_times_per_item(monkeypatch):
    calls = Mock(wraps=placement.fits)
    monkeypatch.setattr(placement, "fits", calls)
    cards = {DEVICE: [card()]}
    rows = [shared(n) for n in range(200)]
    reasons = waiting_all(rows, Queue(SCOPE, backfill=True), cards, cards)
    assert set(reasons.values()) == {"soon"}
    assert calls.call_count <= 3 * len(rows)


def spared(which: QueueItem, cards: list[GpuStatus], *active: QueueItem, spare: int = 1):
    free = [c for c in cards if c.idle_samples]
    return fits(which, DEVICE, free, None, room(cards, active, None, NOW, spare))


def test_one_card_stays_free_for_other_people():
    first, small = on(shared(0, max_per_card=3), 0), shared(1, max_per_card=3)
    # Nothing of ours yet: one card, whichever is empty.
    assert spared(small, [card(0), card(1)]) == (0,)
    assert spared(small, [used(0, 20, 20), card(1)]) == (1,)
    # On one card already: the next one shares it, though the other is empty.
    cards = [used(0, 6, 6), card(1)]
    assert spared(small, cards, first) == (0,)
    assert spared(small, cards, first, spare=0) == (1,)
    # An item that never shares waits, and so does one that needs both cards.
    assert spared(item(1, mode="exclusive"), cards, first) is None
    assert spared(item(1, gpus=2), [card(0), card(1)]) is None
    assert spared(item(1, mode="cpu", gpus=0), cards, first) == ()
    assert spared(small, [card(0), card(1)], spare=2) is None
    assert spared(small, [card(0), card(1)], spare=16) is None


def busy(index: int, *theirs: float, ours: tuple[float, ...] = ()) -> GpuStatus:
    """A card other people work on."""
    status = used(index, sum(theirs) + sum(ours), *ours)
    names = ({"mem_mb": int(gb * 1024), "os_user": "other"} for gb in theirs)
    return replace(status, processes=(*status.processes, *names))


@pytest.mark.parametrize("spare", [0, 1])
def test_a_card_of_other_people_comes_last_and_keeps_room_for_them(spare):
    small = shared(1, 7.5, max_per_card=3)
    # The card without them, though more is left on theirs.
    assert spared(small, [busy(0, 2), used(1, 6, 6)], spare=spare) == (1,)
    # Both have somebody: the one it fits on, with 4 GB or half of theirs left over.
    assert spared(small, [busy(0, 16), busy(1, 8)], spare=spare) == (1,)
    assert spared(small, [busy(0, 16), busy(1, 11)], spare=spare) is None
    assert spared(small, [busy(0, 11.4), busy(1, 16)], spare=spare) is None
    # Hardly started still means somebody is there, also for an item that never shares.
    started = replace(busy(0, 0.5), idle_samples=9)
    assert spared(small, [started, card(1)], spare=spare) == (1,)
    assert spared(item(1), [started, busy(1, 8)], spare=spare) is None
    assert spared(small, [started, busy(1, 16)], spare=spare) == (0,)


def test_other_people_on_our_card_do_not_open_the_spare_one():
    first, small = on(shared(0, max_per_card=4), 0), shared(1, max_per_card=4)
    assert spared(small, [busy(0, 2, ours=(6,)), card(1)], first) == (0,)
    assert spared(small, [busy(0, 10, ours=(6,)), card(1)], first) is None
    assert spared(small, [busy(0, 10, ours=(6,)), card(1)], first, spare=0) == (1,)
    # On both, the one without them is kept.
    second = on(shared(2, max_per_card=4), 1)
    cards = [busy(0, 2, ours=(6,)), used(1, 6, 6)]
    assert spared(small, cards, first, second) == (1,)
    # A run that has not taken its memory yet, beside theirs.
    young = on(shared(0, 14, max_per_card=4), 0, age=1)
    assert spared(small, [busy(0, 2)], young, spare=0) is None


def test_a_card_too_many_is_left_to_empty():
    a, b, c = (on(shared(n, max_per_card=3), g) for n, g in ((0, 1), (1, 1), (2, 0)))
    cards = [used(0, 6, 6), used(1, 12, 6, 6)]
    assert spared(shared(3, max_per_card=3), cards, a, b, c) == (1,)
    assert spared(shared(3, max_per_card=3), cards, a, b, c, spare=0) == (0,)


def test_why_an_item_waits_beside_a_spare_card():
    running, cards = on(shared(0), 0), [used(0, 6, 6), card(1)]

    def why(which: QueueItem, *before: QueueItem, spare: int = 1):
        left = {DEVICE: room(cards, [running], None, NOW, spare)}
        queue, free = Queue(SCOPE, backfill=True), {DEVICE: [cards[1]]}
        return waiting(which, [*before, which], queue, {DEVICE: cards}, free, None, left)

    alone = item(1, mode="exclusive")
    assert (why(shared(1)), why(alone), why(alone, spare=0)) == ("soon", "spare", "soon")
    assert why(shared(1, 20)) == "spare"
    assert why(item(1, gpus=2)) == "unplaceable"
    # The one that wants a card to itself gets ours once it is empty; nobody joins it before.
    assert why(shared(2), alone) == "spare"
    left = room(cards, [running], None, NOW, 1)
    assert choose([alone, shared(2)], DEVICE, [cards[1]], True, None, cards, left) is None


async def test_a_claim_leaves_the_spare_card_alone():
    lab = Lab()
    rows = [await submit(lab, gpus=1, mode="auto", gpu_mem_gb=6) for _ in range(3)]
    lab.queue_store.devices.add((ME.user_id, DEVICE))
    for _ in range(2):
        await lab.queue_store.report_gpus(ME, DEVICE, [card(0), card(1)], lab.clock.now())
    await lab.queue_store.set_spare_gpus(ME, DEVICE, 1)
    for row in rows[:2]:
        claim = await lab.queue.claim(ME, SCOPE, DEVICE)
        assert claim is not None and (claim.item.id, claim.gpus) == (row.id, (0,))
        await lab.queue.started(ME, row.id)
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None
    places, why = await lab.queue.overview(
        ME, Queue(SCOPE), [await lab.queue_store.get_item(ME, rows[2].id)]
    )
    assert places[0].spare == 1 and why == {rows[2].id: "spare"}
    await lab.queue_store.set_spare_gpus(ME, DEVICE, 0)
    claim = await lab.queue.claim(ME, SCOPE, DEVICE)
    assert claim is not None and claim.gpus == (1,)


def test_what_a_bot_reads_before_it_plans():
    cards = [used(0, 6, 5.2), used(1, 0.5)]
    running, new = on(shared(0, 6, ram_gb=14), 0), item(1, min_mem_gb=12)
    spare = Spare(DEVICE, cards, room(cards, [running], Host(28, 62, 30), NOW))
    refs, names = {running.variant_id: "edge/v1"}, {DEVICE: "SSG"}
    said = describe([spare], [running, new], {new.id: "no_card"}, refs, names)
    for part in (
        f"SSG ({DEVICE}): CPU threads not promised 28 of 28; memory left 28.0 GB of 62.0 GB",
        "GPU 0: 17.0 GB free of 24.0 GB, 0% busy, 1 on it; processes use 5.2 GB",
        "GPU 1: 22.5 GB free of 24.0 GB, 0% busy, 0 on it; processes use nothing",
        f"item_id {running.id}): mode=auto, gpus=1, gpu_mem_gb=6, ram_gb=14, on GPU [0]",
        "gpus=1, min_mem_gb=12 (not planned yet), waits: no_card",
        "实测峰值",
    ):
        assert part in said, part
    kept = Spare(DEVICE, cards, room(cards, [], None, NOW, 1))
    crowd = Spare(DEVICE, [busy(0, 2)], room([busy(0, 2)], [], None, NOW))
    assert "1 on it (1 of other people)" in describe([crowd], [], {}, {}, names)
    assert "1 GPU(s) stay free for other people" in describe([kept], [], {}, {}, names)
    assert "none is reporting" in describe([], [], {}, {}, {})


async def submit(lab: Lab, **resources: object) -> QueueItem:
    made = await lab.queue_store.items(ME, SCOPE)
    variant = made[0].variant_id if made else (await lab.variant()).id
    return (await lab.queue.submit(ME, SCOPE, variant, "train", "/lab", resources=resources))[0]


async def test_two_items_share_a_card_and_the_third_waits():
    lab = Lab()
    rows = [await submit(lab, gpus=1, mode="auto", gpu_mem_gb=6) for _ in range(3)]
    await lab.idle()
    for row in rows[:2]:
        claim = await lab.queue.claim(ME, SCOPE, DEVICE)
        assert claim is not None
        assert (claim.item.id, claim.gpus) == (row.id, (2,))
        assert claim.env["CUDA_VISIBLE_DEVICES"] == "2"
        await lab.queue.started(ME, row.id)
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None
    _, why = await lab.queue.overview(
        ME, Queue(SCOPE), [await lab.queue_store.get_item(ME, rows[2].id)]
    )
    assert why == {rows[2].id: "no_card"}
    await lab.queue.finished(ME, rows[0].id, 0)
    claim = await lab.queue.claim(ME, SCOPE, DEVICE)
    assert claim is not None and claim.item.id == rows[2].id


async def test_the_device_is_asked_only_when_an_item_states_a_need():
    lab = Lab()
    hosts = AsyncMock(return_value={DEVICE: Host(8, 32, 10)})
    lab.queue = Queues(lab.queue_store, lab.archive.store, lab.next_id, lab.clock.now, hosts=hosts)
    first = await submit(lab, gpus=0)
    await lab.idle()
    assert (await lab.queue.claim(ME, SCOPE, DEVICE)).item.id == first.id
    hosts.assert_not_awaited()
    await submit(lab, gpus=0, mode="cpu", ram_gb=9)
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None
    hosts.assert_awaited_with(ME, {DEVICE})
    hosts.return_value = {DEVICE: Host(8, 32, 12)}
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is not None


async def test_a_waiting_item_can_be_changed_and_keeps_its_place():
    lab = Lab()
    row = await submit(lab, gpus=1, min_mem_gb=12, estimated_seconds=60)
    await submit(lab, gpus=1)
    now = await lab.queue.edit(ME, row.id, {"mode": "auto", "gpu_mem_gb": 6, "min_mem_gb": None})
    assert now.resources == {"gpus": 1, "mode": "auto", "gpu_mem_gb": 6, "estimated_seconds": 60}
    assert (now.rank, now.state, now.version) == (0, "queued", row.version + 1)
    assert (await lab.queue.edit(ME, row.id, {"mode": "cpu", "cpus": 4})).resources == {
        "gpus": 0,
        "mode": "cpu",
        "cpus": 4,
        "estimated_seconds": 60,
    }
    back = await lab.queue.edit(ME, row.id, {"mode": "exclusive", "cpus": None})
    assert back.resources == {"gpus": 1, "mode": "exclusive", "estimated_seconds": 60}
    with pytest.raises(InvalidQueue, match="gpu_mem_gb"):
        await lab.queue.edit(ME, row.id, {"gpu_mem_gb": 6})
    with pytest.raises(QueueNotFound):
        await lab.queue.edit(OTHER, row.id, {"gpus": 2})
    await lab.idle()
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is not None
    with pytest.raises(QueueChanged):
        await lab.queue.edit(ME, row.id, {"gpus": 2})


async def test_needs_over_http(api):
    lab, client = api.lab, api.client
    v = await lab.variant()
    body = {"scope": SCOPE, "variant_id": str(v.id), "command": "train", "workdir": "/lab"}
    api.browser()
    made = await client.post("queue/items", json={**body, "mode": "cpu", "cpus": 4})
    assert made.status_code == 201
    assert made.json()["resources"] == {"gpus": 0, "min_mem_gb": 0, "mode": "cpu", "cpus": 4}
    assert (await client.post("queue/items", json=body)).json()["resources"]["gpus"] == 1
    assert (
        await client.post("queue/items", json={**body, "mode": "exclusive", "gpu_mem_gb": 6})
    ).status_code == 422
    assert (await client.post("queue/items", json={**body, "mode": "x"})).status_code == 422

    path = f"queue/items/{made.json()['id']}"
    change = {"mode": "auto", "gpu_mem_gb": 6, "cpus": None}
    api.browser(OTHER)
    assert (await client.patch(path, json=change)).status_code == 404
    api.token("experiments.read")
    assert (await client.patch(path, json=change)).status_code == 403
    api.browser()
    assert (await client.patch(path, json={"max_per_card": 2})).status_code == 422
    assert (await client.patch(path, json={"command": "other"})).status_code == 422
    done = await client.patch(path, json=change)
    assert done.json()["resources"] == {
        "gpus": 1,
        "min_mem_gb": 0,
        "mode": "auto",
        "gpu_mem_gb": 6,
    }
    await lab.idle()
    room_of = await client.get("queue/room", params={"scope": SCOPE})
    (device,) = room_of.json()
    assert device["device_id"] == str(DEVICE) and device["threads"] is None
    assert device["cards"] == [
        {
            "index": 2,
            "total_gb": 24.0,
            "free_gb": 22.9,
            "util_pct": 0,
            "sharers": 0,
            "taken_whole": False,
            "others": 0,
        }
    ]
    assert device["spare_gpus"] == 0
    spare = f"queue/devices/{DEVICE}"
    api.token("experiments.read")
    assert (await client.patch(spare, json={"spare_gpus": 1})).status_code == 403
    api.browser(OTHER)
    assert (await client.patch(spare, json={"spare_gpus": 1})).status_code == 404
    api.browser()
    assert (await client.patch(spare, json={"spare_gpus": 17})).status_code == 422
    assert (await client.patch(spare, json={"spare_gpus": 1})).status_code == 204
    (device,) = (await client.get("queue/room", params={"scope": SCOPE})).json()
    assert device["spare_gpus"] == 1
    (shown,) = (await client.get("queue", params={"scope": SCOPE})).json()["devices"]
    assert (shown["gpus"], shown["spare_gpus"]) == (1, 1)
    api.browser(OTHER)
    assert (await client.get("queue/room", params={"scope": SCOPE})).status_code in (403, 404)
    api.browser()
    assert (await client.delete(path)).status_code == 204
    assert (await client.patch(path, json=change)).status_code == 409


def test_needs_on_the_command_line(monkeypatch):
    send = Mock(return_value={"id": "item"})
    monkeypatch.setattr(Client, "resolve", lambda *_, **__: {"variant_id": "variant"})
    monkeypatch.setattr(Client, "call", send)
    monkeypatch.setenv("MANTLE_TOKEN", "t")
    monkeypatch.setenv("MANTLE_URL", "http://127.0.0.1:1")
    queue = ["--scope", "lab", "queue"]
    submit = [*queue, "submit", "idea/v2", "--cmd", "train", "--workdir", "."]
    assert _cli.main([*submit, "--mode", "auto", "--gpu-mem-gb", "6", "--per-card", "3"]) == 0
    sent = send.call_args.args[2]
    assert (sent["mode"], sent["gpu_mem_gb"], sent["max_per_card"]) == ("auto", 6.0, 3)
    assert "gpus" not in sent and "cpus" not in sent
    assert _cli.main([*queue, "spare", "1", "--device", "dev"]) == 0
    assert send.call_args.args == (
        "PATCH",
        "/v1/research/queue/devices/dev",
        {"spare_gpus": 1},
    )
    edit = [*queue, "edit", "item", "--mode", "cpu", "--cpus", "8", "--reason", "只读表"]
    assert _cli.main(edit) == 0
    assert send.call_args.args == (
        "PATCH",
        "/v1/research/queue/items/item",
        {"mode": "cpu", "cpus": 8.0, "reason": "只读表"},
    )
