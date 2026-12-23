"""Offline epoch estimation, queue projection and SDK transport contract."""

import json
from dataclasses import replace
from unittest.mock import Mock

import mantle_sdk as sdk
import pytest
from mantle_sdk import _cli

from mantle.research.queue import remaining_seconds
from mantle.substrate.research_queue_protocol import EpochSamples, Queue, QueueItem, QueueNotFound
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, RUN, SCOPE, Lab

SAMPLES = EpochSamples(RUN, 10, ((5, 6.0), (4, 5.0), (3, 4.0), (2, 3.0), (1, 2.0)))


def test_only_consecutive_complete_positive_epochs_are_used():
    assert remaining_seconds(SAMPLES) == 16
    assert remaining_seconds(replace(SAMPLES, epochs=6)) == 0
    assert remaining_seconds(replace(SAMPLES, epochs=5)) is None
    assert remaining_seconds(replace(SAMPLES, points=SAMPLES.points[:4])) is None
    for bad in [(0, 2.0), (1, float("inf")), (1, -1.0), (1, float("nan")), (1, 0.0)]:
        assert remaining_seconds(replace(SAMPLES, points=(*SAMPLES.points[:4], bad))) is None


async def test_wait_time_is_cumulative_in_rank_order_and_unknown_after_missing_duration():
    lab = Lab()
    v = await lab.variant()
    run = QueueItem(lab.next_id(), SCOPE, v.id, "train", "/work", state="running", run_id=RUN)
    head = replace(
        run, id=lab.next_id(), state="queued", run_id=None, resources={"estimated_seconds": 11}
    )
    next_item = replace(head, id=lab.next_id(), rank=1, resources={})
    last = replace(next_item, id=lab.next_id(), rank=2)
    queue = Queue(SCOPE)
    items = [last, next_item, head, run]
    assert await lab.queue.estimates(ME, queue, items) == {}
    lab.queue_store.samples[(ME.user_id, SCOPE, run.id, v.id)] = SAMPLES
    lab.queue_store._items[(ME.user_id, run.id)] = run
    assert await lab.queue.estimates(ME, queue, items) == {
        run.id: 16,
        head.id: 16,
        next_item.id: 27,
    }
    for q in (replace(queue, held=True), replace(queue, backfill=True)):
        assert await lab.queue.estimates(ME, q, items) == {run.id: 16}
    parallel = replace(run, id=lab.next_id(), state="dispatching")
    assert await lab.queue.estimates(ME, queue, [*items, parallel]) == {run.id: 16}
    with pytest.raises(QueueNotFound):
        await lab.queue.estimates(ME, queue, [replace(run, scope_id=SCOPE + "-other")])


async def test_eta_visible_to_owner_only_and_invalid_seconds_are_rejected(api):
    v = await api.lab.variant()
    client = api.client
    api.browser()
    item = {"scope": SCOPE, "variant_id": str(v.id), "command": "train", "workdir": "/work"}
    for invalid in [0, -1, 1.5, True, 2**31]:
        assert (
            await client.post("queue/items", json={**item, "estimated_seconds": invalid})
        ).status_code == 422
    for data in ({**item, "estimated_seconds": 17}, item):
        assert (await client.post("queue/items", json=data)).status_code == 201
    resp = await client.get("queue", params={"scope": SCOPE})
    assert resp.status_code == 200
    assert [t["wait_seconds"] for t in resp.json()["queued"]] == [0, 17]
    assert (await client.get("queue", params={"scope": f"user:{ME.user_id}"})).status_code == 422
    api.browser(OTHER)
    assert (await client.get("queue", params={"scope": SCOPE})).status_code == 404
    api.token("experiments.write")
    assert (await client.get("queue", params={"scope": SCOPE})).status_code == 403


def test_cli_and_sdk_report_only_eta_without_raw_job_data(monkeypatch, capsys):
    public = {"id": "a", "state": "running", "remaining_seconds": 16, "wait_seconds": None}
    send = Mock(
        return_value=(200, {"running": [{**public, "command": "private command"}], "queued": []})
    )
    client = sdk.connect(scope="lab", transport=send)
    assert client.queue_eta() == [public]
    monkeypatch.setattr(_cli, "connect", lambda scope: client)
    assert _cli.main(["queue", "eta"]) == 0
    assert json.loads(capsys.readouterr().out) == [public]
    assert send.call_args.args[1] == "/v1/research/queue?scope=lab"
    send.side_effect = [(200, {"variant_id": "variant"}), (201, {"id": "queued"})]
    assert (
        _cli.main(
            [
                "queue",
                "submit",
                "demo/main",
                "--cmd",
                "train",
                "--workdir",
                "lab",
                "--estimated-seconds",
                "90",
            ]
        )
        == 0
    )
    assert send.call_args.args[2]["estimated_seconds"] == 90
