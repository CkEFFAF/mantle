"""Research SDK against an in-memory transport, local Git and simulated GPU inventory."""

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import mantle_sdk as sdk
import pytest
from mantle_sdk import _research, _testeval
from mantle_sdk._rules import StopRules


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(_research, "CACHE", tmp_path / "cache")
    monkeypatch.setenv("MANTLE_SNAPSHOT_TORCH", "0")
    monkeypatch.delenv("MANTLE_QUEUE_ITEM", raising=False)


def test_snapshot_git_split_and_gpu_visibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    git = subprocess.run

    def local(*args: str) -> str:
        return git(["git", *args], check=True, capture_output=True, text=True).stdout.strip()

    local("init", "-b", "train")
    split = tmp_path / "fold.txt"
    split.write_text("a")
    local("add", "fold.txt")
    local(
        "-c",
        "user.name=SDK",
        "-c",
        "user.email=sdk@example.test",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-m",
        "split",
    )
    head = local("rev-parse", "HEAD")
    assert _research.git_info() == {"commit": head, "branch": "train", "dirty": False}
    split.write_text("b")

    def fake(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if command[0] == "git":
            return git(command, **kwargs)
        assert command[0] == "nvidia-smi"
        out = (
            "550.9"
            if "driver_version" in command[1]
            else ("0, A, GPU-a, 1024\n1, B, GPU-b, 2048\n2, C, GPU-c, 3072\n3, D, GPU-d, [N/A]")
        )
        return subprocess.CompletedProcess(command, 0, out)

    monkeypatch.setattr(subprocess, "run", fake)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1,GPU-c")
    monkeypatch.setenv("PRIVATE_DATA", "do-not-export")
    snap = _research.snapshot({"lr": 0.1}, split={"name": "fold", "paths": ["fold.txt"]}, seed=3)
    assert snap["seed"] == 3 and snap["git"]["dirty"] and snap["git"]["commit"] == head
    assert snap["git"]["diff_sha256"].startswith("sha256:")
    assert snap["env"]["driver"] == "550.9"
    assert snap["env"]["packages_hash"].startswith("sha256:")
    assert "do-not-export" not in json.dumps(snap)
    assert [gpu["uuid"] for gpu in snap["host"]["gpus"]] == ["GPU-b", "GPU-c"]
    assert snap["data"] == _research.split_hash("fold", ["fold.txt"])
    split.write_text("c")
    assert snap["data"]["split_hash"] != _research.split_hash("fold", ["fold.txt"])["split_hash"]
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    assert _research.visible(snap["host"]["gpus"]) == []


def test_unavailable_commands_do_not_break_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=FileNotFoundError()))
    snap = _research.snapshot({})
    assert snap["host"]["gpus"] == [] and "git" not in snap and "driver" not in snap["env"]


def test_secret_config_is_redacted_before_both_experiment_and_snapshot_upload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "argv", ["train.py", "--token", "private-value"])
    config = {
        "nested": [
            {
                "lr": 0.1,
                "API-Key": "private-value",
                "password": "private-value",
                "Cookie": "private-value",
            }
        ]
    }
    send = Mock(side_effect=[(201, {"id": "r"}), (200, {}), (200, {})])
    run = sdk.Run(send, project="lab", name="run", config=config, background=False)
    run.attach(scope="lab", config=config, snapshot=False)
    assert "private-value" not in str(send.call_args_list)
    uploaded = send.call_args_list[0].args[2]["config"]
    assert uploaded["nested"][0]["lr"] == 0.1
    assert uploaded == send.call_args_list[1].args[2]["snapshot"]["config"]
    assert config["nested"][0]["password"] == "private-value"


def test_errors_and_offline_events_never_cache_credentials(tmp_path: Path) -> None:
    send = Mock(side_effect=[OSError(), (200, {})])
    events = _research.Events(send, "scope", "r")
    exc = ValueError("request body: private-value")
    error = _research.error_payload(type(exc), exc, None)
    event = events.emit(
        "exp.run.error",
        {**error, "cookie": "private-value", "params": [{"token": "private-value"}]},
    )
    cached = tmp_path / "cache/events-r.jsonl"
    assert "private-value" not in cached.read_text()
    assert events.replay() and not cached.exists()
    assert send.call_args.args[2] == {"events": [event]}
    assert event["payload"]["exc_type"] == "ValueError"


@pytest.mark.parametrize(
    ("rule", "values"),
    [
        ({"op": "nonfinite"}, [0.3, math.nan]),
        ({"op": "below_value", "at_step": 1, "value": 0.5}, [0.3, 0.4]),
        ({"op": "below_baseline", "at_step": 1, "baseline": "B-01", "target": 0.5}, [0.3, 0.4]),
        ({"op": "no_improve", "patience": 2}, [0.3, 0.4, 0.3, 0.4]),
    ],
)
def test_local_rule_terminates_and_reports_once(rule: dict[str, Any], values: list[float]) -> None:
    send = Mock(
        side_effect=lambda method, path, body: (
            (201, {"id": "run"}) if path == "/v1/experiments" else (200, {})
        )
    )
    run = sdk.Run(send, project="lab", name="r", background=False)
    run.attach(scope="scope", snapshot=False)
    spec = {"id": "stop", "rule": {"metric": "acc", **rule}}
    run._rules = StopRules.load(run, [spec])
    for value in values[:-1]:
        run.log({"acc": value})
        assert run.status == "running"
    with pytest.raises(sdk.StopRequested) as error:
        run.log({"acc": values[-1]})
    assert error.value.rule == spec
    assert run.status == "finished"
    ends = [c.args[2] for c in send.call_args_list if c.args[1].endswith("/end")]
    assert (
        len(ends) == 1
        and ends[0]["reason"] == "stopped_by_rule"
        and ends[0]["stop_rule_id"] == "stop"
    )
    events = [
        c.args[2]["events"][0]["kind"] for c in send.call_args_list if c.args[1].endswith("/events")
    ]
    assert events[-2:] == ["exp.run.stopped", "exp.run.finished"]
    assert ("exp.run.nonfinite" in events) == (rule["op"] == "nonfinite")


def test_declarative_checks_run_once_on_matching_step() -> None:
    def reply(method: str, path: str, body: Any) -> tuple[int, Any]:
        if path == "/v1/experiments":
            return 201, {"id": "run"}
        if "/resolve?" in path:
            return 200, {"variant_id": "v"}
        if "/reference?" in path:
            assert "metric=val%2Facc" in path and "step=3" in path
            return 200, {"value": 0.75}
        if "/baselines?" in path:
            return 200, [{"code": "B-01", "metrics": {"val/acc": 0.9}}]
        return 200, {}

    send = Mock(side_effect=reply)
    run = sdk.Run(send, project="lab", name="r", background=False)
    run.attach(scope="scope", variant="idea/v2", snapshot=False)
    run.expect("val/acc", at_step=3, value=0.8)
    run.expect("val/acc", at_step=3, ref="parent", margin=0.1)
    run.expect("val/acc", at_step=3, ref="baseline:B-01", op="<")
    run.expect("val/acc", at_step=3, ref="baseline:B-99")
    for step in (2, 3, 3):
        run.log({"val": {"acc": 0.8}}, step=step)
    events = [c.args[2]["events"][0] for c in send.call_args_list if c.args[1].endswith("/events")]
    checks = [e["payload"] for e in events if e["kind"] == "exp.run.check"]
    assert [p["result"] for p in checks] == ["pass", "fail", "pass", "skip"]
    assert checks[1]["target"] == pytest.approx(0.85)
    assert checks[1]["delta"] == pytest.approx(0.05)
    assert checks[-1]["reason"] == "no reference value"


@pytest.mark.parametrize("decision", ["approved", "rejected", "timeout", "conflict"])
def test_evaluation_requires_approval_until_single_record(
    decision: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    replies = [(200, {"variant_id": "v"}), (201, {"id": "e", "state": "requested"})]
    if decision == "conflict":
        replies[-1] = (409, {"error": {"message": "already evaluated"}})
    elif decision != "timeout":
        replies.extend([(200, {"id": "e", "state": decision}), (200, {"state": "done"})])
    send = Mock(side_effect=replies)
    clock = Mock()
    clock.monotonic.return_value = 1
    monkeypatch.setattr(_testeval, "time", clock)
    evaluation = sdk.test_eval(
        client=sdk.connect(scope="scope", transport=send),
        variant="idea/v2",
        run_id="run",
        checkpoint="best.pt",
        step=10,
        timeout_s=0 if decision == "timeout" else 60,
    )
    if decision == "approved":
        with evaluation as ev:
            assert ev.record({"acc": 0.75})["state"] == "done"
            with pytest.raises(sdk.TestEvalRejected):
                ev.record({"acc": 0.9})
        assert send.call_count == 4
        assert send.call_args.args == (
            "POST",
            "/v1/research/test-evals/e/result",
            {"metrics": {"acc": 0.75}, "split_hash": ""},
        )
    else:
        with pytest.raises(sdk.TestEvalRejected), evaluation:
            pytest.fail("Evaluation must not start before approval")
        assert send.call_count == (3 if decision == "rejected" else 2)
    assert send.call_args_list[1].args[2]["checkpoint"] == {
        "path": "best.pt",
        "rule": "best_val",
        "step": 10,
    }


@pytest.mark.parametrize(
    "failure", [(403, {"error": {"message": "private-value"}}), OSError("private-value")]
)
def test_client_and_run_do_not_echo_transport_failures(
    failure: tuple[int, dict[str, object]] | OSError,
) -> None:
    send = Mock(side_effect=[failure, failure])
    with pytest.raises(sdk.MantleError) as error:
        sdk.connect(scope="lab", transport=send).queue()
    assert "private-value" not in str(error.value)
    with pytest.raises(sdk.MantleError) as error:
        sdk.Run(send, project="lab", name="train", background=False)
    assert "private-value" not in str(error.value)


def test_event_metadata_and_request_fields_are_redacted() -> None:
    send = Mock(return_value=(200, {}))
    events = _research.Events(send, "scope", "run")
    event = events.emit(
        "exp.run.finished",
        {"request_body": {"text": "private-value"}},
        goal={"token": "private-value"},
    )
    assert "private-value" not in json.dumps(event)
