"""Where a waiting run may go: a device is a setting, and cards nobody uses are noticed."""

from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID

import pytest
from mantle_sdk import _cli
from mantle_sdk._client import Client

from mantle.research.placement import choose, fits
from mantle.research.queue import Idle
from mantle.substrate.research_queue_protocol import (
    InvalidQueue,
    Queue,
    QueueItem,
    check_item,
    workdir_on,
)
from tests.unit.test_research_queue_dispatch import AWAY, card, item
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import DEVICE, ME, OTHER, SCOPE, Lab

HERE, THERE = str(DEVICE), str(AWAY)
BOTH = {HERE: "/lab", THERE: "/far"}


async def submit(lab: Lab, **resources: object) -> QueueItem:
    made = await lab.queue_store.items(ME, SCOPE)
    variant = made[0].variant_id if made else (await lab.variant()).id
    needs = {"gpus": 1, "gpu_mem_gb": 6, **resources}
    return (await lab.queue.submit(ME, SCOPE, variant, "train", "/lab", resources=needs))[0]


async def report(lab: Lab, device: UUID, *cards: object, times: int = 1) -> None:
    lab.queue_store.devices.add((ME.user_id, device))
    for _ in range(times):
        await lab.queue_store.report_gpus(ME, device, list(cards), lab.clock.now())  # type: ignore[arg-type]


def busy(index: int, device: UUID, gb: float = 6):  # type: ignore[no-untyped-def]
    size = int(gb * 1024)
    return replace(
        card(index, idle=0, device=device), mem_used_mb=size, processes=({"mem_mb": size},)
    )


def test_a_run_goes_where_its_code_is_ready():
    ready = item(0, workdirs=BOTH)
    assert fits(ready, DEVICE, [card()]) == (0,) and fits(ready, AWAY, [card()]) == (0,)
    assert (workdir_on(ready, DEVICE), workdir_on(ready, AWAY)) == ("/lab", "/far")
    assert fits(item(0, workdirs={HERE: "/lab"}), AWAY, [card()]) is None
    tied = item(0, workdirs=BOTH, device_id=THERE)
    assert fits(tied, DEVICE, [card()]) is None and fits(tied, AWAY, [card()]) == (0,)
    assert workdir_on(item(0), DEVICE) == "/lab"


@pytest.mark.parametrize(
    ("resources", "field"),
    [
        ({"workdirs": {}}, "workdirs"),
        ({"workdirs": {"box": "/lab"}}, "workdirs"),
        ({"workdirs": {HERE: ""}}, "workdirs"),
        ({"workdirs": {HERE: "/a\x00"}}, "workdirs"),
        ({"workdirs": {HERE: 3}}, "workdirs"),
        ({"workdirs": {HERE: "/lab"}, "device_id": THERE}, "device_id"),
    ],
)
def test_places_that_make_no_sense(resources, field):
    with pytest.raises(InvalidQueue, match=field):
        check_item(item(0, **resources))


def test_one_that_is_better_off_elsewhere_lets_the_next_one_in():
    first, second = item(0, gpu_mem_gb=6, workdirs=BOTH), item(1, gpu_mem_gb=6)
    from mantle.research.placement import room

    cards = [busy(0, DEVICE)]
    left = room(cards, [], None, Lab().clock.now())
    args = (DEVICE, [], True, None, cards, left)
    assert choose([first, second], *args) == (first, (0,))
    assert choose([first, second], *args, lambda i: i is first) == (second, (0,))
    # An empty card here is as good as one there.
    assert choose([first], DEVICE, [card()], True, None, [card()], None, lambda _: True) == (
        first,
        (0,),
    )


async def test_an_empty_card_elsewhere_comes_before_sharing_here():
    lab = Lab()
    row = await submit(lab, workdirs=BOTH)
    await report(lab, DEVICE, busy(0, DEVICE))
    await report(lab, AWAY, card(1, device=AWAY), times=2)
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None
    _, why = await lab.queue.overview(ME, Queue(SCOPE), [row])
    assert why == {row.id: "soon"}
    claim = await lab.queue.claim(ME, SCOPE, AWAY)
    assert claim is not None
    assert (claim.item.id, claim.item.workdir, claim.gpus) == (row.id, "/far", (1,))
    # Tied to this device, or with the other one gone, it shares here.
    tied = await submit(lab, workdirs=BOTH, device_id=HERE)
    claim = await lab.queue.claim(ME, SCOPE, DEVICE)
    assert claim is not None and (claim.item.id, claim.item.workdir) == (tied.id, "/lab")


async def test_a_silent_device_is_not_waited_for():
    lab = Lab()
    await submit(lab, workdirs=BOTH)
    await report(lab, AWAY, card(1, device=AWAY), times=2)
    lab.clock.advance(timedelta(minutes=4))
    await report(lab, DEVICE, busy(0, DEVICE))
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is not None


async def test_choosing_and_freeing_a_device():
    lab = Lab()
    old = await submit(lab, device_id=HERE)  # Tied, as every run was before.
    free = await lab.queue.edit(ME, old.id, {"device_id": None})
    assert free.resources == {"gpus": 1, "gpu_mem_gb": 6, "workdirs": {HERE: "/lab"}}
    with pytest.raises(InvalidQueue, match="device_id"):
        await lab.queue.edit(ME, old.id, {"device_id": THERE})
    both = await lab.queue.edit(ME, old.id, {"workdirs": {THERE: "/far"}})
    assert both.resources["workdirs"] == BOTH and "device_id" not in both.resources
    tied = await lab.queue.edit(ME, old.id, {"device_id": THERE})
    assert tied.resources["device_id"] == THERE
    with pytest.raises(InvalidQueue, match="device_id"):
        await lab.queue.edit(ME, old.id, {"workdirs": {THERE: None}})
    with pytest.raises(InvalidQueue, match="workdirs"):
        await lab.queue.edit(ME, old.id, {"device_id": None, "workdirs": {HERE: None, THERE: None}})


async def test_cards_nobody_uses_are_noticed():
    lab = Lab()
    await report(lab, AWAY, card(0, device=AWAY), card(1, device=AWAY), times=9)
    row = await submit(lab, workdirs={HERE: "/lab"})
    assert await lab.queue.idle(ME, SCOPE) == []  # Not for long yet.
    await report(lab, AWAY, card(0, device=AWAY), card(1, device=AWAY), times=2)
    assert await lab.queue.idle(ME, SCOPE) == [Idle(AWAY, (0, 1), (row.id,))]
    await lab.queue_store.set_spare_gpus(ME, AWAY, 1)
    assert await lab.queue.idle(ME, SCOPE) == [Idle(AWAY, (0,), (row.id,))]
    await lab.queue_store.set_spare_gpus(ME, AWAY, 2)
    assert await lab.queue.idle(ME, SCOPE) == []
    await lab.queue_store.set_spare_gpus(ME, AWAY, 0)
    await lab.queue_store.hold(ME, SCOPE, True, "pause")
    assert await lab.queue.idle(ME, SCOPE) == []
    await lab.queue_store.hold(ME, SCOPE, False)
    # Tied by the owner: it is meant to wait, and nothing has run there lately.
    await lab.queue.edit(ME, row.id, {"device_id": HERE})
    assert await lab.queue.idle(ME, SCOPE) == []
    await lab.queue.edit(ME, row.id, {"device_id": None, "workdirs": {THERE: "/far"}})
    assert await lab.queue.idle(ME, SCOPE) == []  # Its worker takes it.
    assert (await lab.queue.claim(ME, SCOPE, AWAY)) is not None
    await lab.queue.started(ME, row.id)
    await lab.queue.finished(ME, row.id, 0)
    assert await lab.queue.idle(ME, SCOPE) == [Idle(AWAY, (1,), ())]
    await report(lab, AWAY, card(0, device=AWAY), card(1, device=AWAY), times=10)
    assert await lab.queue.idle(ME, SCOPE) == [Idle(AWAY, (0, 1), ())]
    lab.clock.advance(timedelta(hours=25))
    await report(lab, AWAY, card(0, device=AWAY), card(1, device=AWAY))
    assert await lab.queue.idle(ME, SCOPE) == []


async def test_devices_over_http(api):
    lab, client = api.lab, api.client
    v = await lab.variant()
    body = {"scope": SCOPE, "variant_id": str(v.id), "command": "train", "workdir": "/lab"}
    api.browser()
    made = (await client.post("queue/items", json={**body, "device_id": HERE})).json()
    assert made["resources"]["workdirs"] == {HERE: "/lab"} and "device_id" not in made["resources"]
    tied = {**body, "device_id": HERE, "only": True, "workdirs": {THERE: "/far"}}
    kept = (await client.post("queue/items", json=tied)).json()["resources"]
    assert (kept["device_id"], kept["workdirs"]) == (HERE, BOTH)
    plain = (await client.post("queue/items", json=body)).json()["resources"]
    assert "workdirs" not in plain and "device_id" not in plain
    code = {"repo": "r", "commit": "a" * 40}
    pinned = await client.post(
        "queue/items", json={**body, "workdir": ".", "device_id": HERE, "code": code}
    )
    assert pinned.json()["resources"]["device_id"] == HERE
    path = f"queue/items/{made['id']}"
    assert (await client.patch(path, json={"device_id": THERE})).status_code == 422
    assert (await client.patch(path, json={"workdirs": {THERE: ""}})).status_code == 422
    done = await client.patch(path, json={"workdirs": {THERE: "/far"}, "device_id": THERE})
    assert done.json()["resources"]["device_id"] == THERE
    api.browser(OTHER)
    assert (await client.patch(path, json={"device_id": None})).status_code == 404


def test_devices_on_the_command_line(monkeypatch, capsys):
    send = Mock(return_value={"id": "item"})
    monkeypatch.setattr(Client, "resolve", lambda *_, **__: {"variant_id": "variant"})
    monkeypatch.setattr(Client, "call", send)
    monkeypatch.setenv("MANTLE_TOKEN", "t")
    monkeypatch.setenv("MANTLE_URL", "http://127.0.0.1:1")
    queue = ["--scope", "lab", "queue"]
    go = [*queue, "submit", "idea/v2", "--cmd", "train", "--workdir", "/lab", "--device", "a"]
    assert _cli.main([*go, "--also", "b=/far"]) == 0
    sent = send.call_args.args[2]
    assert sent["workdirs"] == {"b": "/far"} and "only" not in sent
    assert _cli.main([*go, "--only"]) == 0
    assert send.call_args.args[2]["only"] is True and "workdirs" not in send.call_args.args[2]
    assert _cli.main([*go, "--also", "b"]) != 0
    assert _cli.main([*queue, "edit", "item", "--anywhere"]) == 0
    assert send.call_args.args[2] == {"device_id": None}
    assert _cli.main([*queue, "ready", "item", "--device", "b", "--workdir", "/far"]) == 0
    assert send.call_args.args == (
        "PATCH",
        "/v1/research/queue/items/item",
        {"workdirs": {"b": "/far"}},
    )
