"""Offline worker registration and dispatch. No subprocess, host queries, or external transport."""

from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import mantle_sdk as sdk
import pytest
from mantle_sdk import _worker

ITEM, VARIANT, DEVICE, EXP, OWNER = [str(UUID(int=n)) for n in range(8, 13)]
SCOPE = f"user:{OWNER}/domain:research/project:lab"
RECEIPT = {
    "id": ITEM,
    "run_id": EXP,
    "variant_id": VARIANT,
    "state": "running",
    "device_id": DEVICE,
    "scope_id": SCOPE,
}
LINK = {"experiment_id": EXP, "variant_id": VARIANT, "queue_item_id": ITEM}


def claim(folder: Path) -> dict:
    return {
        "item": {
            "id": ITEM,
            "scope_id": SCOPE,
            "variant_id": VARIANT,
            "device_id": DEVICE,
            "workdir": str(folder),
            "command": "train",
        },
        "env": {"MANTLE_RUN_ID": "stale", "MANTLE_VARIANT": "first"},
    }


@pytest.mark.parametrize(
    "failure", ["creation", "link", "variant", "item", "experiment", "closed", "invalid"]
)
def test_cannot_start_an_unlinked_variant(tmp_path, monkeypatch, failure, capsys):
    spawn = Mock()
    monkeypatch.setattr(_worker, "supervise", spawn)
    replies = {
        "creation": [(503, {"detail": "private-value"})],
        "link": [(201, {"id": EXP}), OSError("private-value")],
        "variant": [(201, {"id": EXP}), (200, {**LINK, "variant_id": ITEM})],
        "item": [(201, {"id": EXP}), (200, {**LINK, "queue_item_id": VARIANT})],
        "experiment": [(201, {"id": EXP}), (200, {**LINK, "experiment_id": ITEM})],
        "closed": [(201, {"id": EXP}), (200, {**LINK, "end_reason": "failed"})],
        "invalid": [(201, {"id": "../private-value"})],
    }
    send = Mock(side_effect=[*replies[failure], (200, {}), (200, {})])
    worker = _worker.Worker(sdk.connect(scope=SCOPE, transport=send), DEVICE)
    with pytest.raises(ValueError, match="Queue registration failed"):
        worker.launch(claim(tmp_path))
    spawn.assert_not_called()
    assert send.call_args.args == (
        "POST",
        f"/v1/research/queue/items/{ITEM}/failed",
        {"note": "could not register the run"},
    )
    assert all(not c.args[1].endswith("/started") for c in send.call_args_list)
    if failure not in ("creation", "invalid"):
        assert send.call_args_list[-2].args == (
            "PATCH",
            f"/v1/experiments/{EXP}",
            {"status": "failed"},
        )
    assert "private-value" not in str(send.call_args_list) + capsys.readouterr().err


@pytest.mark.parametrize("field", ["device_id", "scope_id"])
def test_claim_must_belong_to_current_worker(tmp_path, field):
    send = Mock()
    worker = _worker.Worker(sdk.connect(scope=SCOPE, transport=send), DEVICE)
    payload = claim(tmp_path)
    payload["item"][field] = "other"
    with pytest.raises(ValueError, match="Unexpected queue placement"):
        worker.launch(payload)
    send.assert_not_called()


def test_link_before_spawn_and_finish_same_experiment(tmp_path, monkeypatch):
    send = Mock(side_effect=[(201, {"id": EXP}), (200, LINK), (200, RECEIPT), (200, {})])
    worker = _worker.Worker(sdk.connect(scope=SCOPE, transport=send), DEVICE)
    launch = Mock(return_value=0)
    monkeypatch.setattr(_worker, "supervise", launch)
    thread = worker.launch(claim(tmp_path))
    thread.join(timeout=3)
    assert not thread.is_alive()
    launch.assert_called_once()
    env = launch.call_args.kwargs["env"]
    assert (env["MANTLE_RUN_ID"], env["MANTLE_SCOPE"], env["MANTLE_QUEUE_ITEM"]) == (
        EXP,
        SCOPE,
        ITEM,
    )
    start, end = send.call_args_list[2:]
    assert start.args == ("POST", f"/v1/research/queue/items/{ITEM}/started", {"run_id": EXP})
    assert end.args == (
        "POST",
        f"/v1/research/queue/items/{ITEM}/finished",
        {"exit_code": 0, "run_id": EXP},
    )


@pytest.mark.parametrize("field", ["run_id", "scope_id", "variant_id", "device_id", "id", "state"])
def test_stale_start_receipt_does_not_launch(tmp_path, monkeypatch, field):
    monkeypatch.setattr(_worker, "sample", lambda **_: [])
    launch = Mock(return_value=0)
    monkeypatch.setattr(_worker, "supervise", launch)
    send = Mock(
        side_effect=[
            (200, []),
            (200, {}),
            (200, claim(tmp_path)),
            (201, {"id": EXP}),
            (200, LINK),
            (200, {**RECEIPT, field: "stale"}),
            (409, {}),
        ]
    )
    worker = _worker.Worker(sdk.connect(scope=SCOPE, transport=send), DEVICE, once=True)
    assert worker.loop() == 1
    launch.assert_not_called()
    assert send.call_args_list[-2].args[1].endswith("/started")


def test_worker_names_what_it_runs_when_it_asks_for_more(tmp_path, monkeypatch):
    asked = []

    def send(method, path, body=None):
        if path.endswith("/claim"):
            asked.append(body["running"])
            return 200, {"item": None}
        if path == "/v1/experiments":
            return 201, {"id": EXP}
        return 200, LINK if "/runs/" in path else RECEIPT

    worker = _worker.Worker(sdk.connect(scope=SCOPE, transport=send), DEVICE)

    def supervise(*_, **__):
        worker.claim()
        return 0

    monkeypatch.setattr(_worker, "supervise", supervise)
    worker.launch(claim(tmp_path)).join(timeout=10)
    worker.claim()
    assert asked == [[ITEM], []]
    with pytest.raises(ValueError):
        worker.launch(claim(tmp_path / "missing"))
    worker.claim()
    assert asked[-1] == []
