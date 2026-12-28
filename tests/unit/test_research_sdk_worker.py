"""Queue CLI, GPU reporting and supervision without HTTP, GPU hardware or real child processes."""

import io
import json
from unittest.mock import Mock

import mantle_sdk as sdk
import pytest
from mantle_sdk import _cli, _supervise, _worker


def test_queue_cli_resolves_variant_preserves_environment_and_uses_revision(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    send = Mock(
        side_effect=[
            (200, {"variant_id": "variant"}),
            (201, {"id": "item"}),
            (200, {"revision": 2}),
            (200, {"revision": 3}),
            (204, None),
        ]
    )
    monkeypatch.setattr(_cli, "connect", lambda scope: sdk.connect(scope=scope, transport=send))
    args = ["--scope", "lab", "queue"]
    assert (
        _cli.main(
            [
                *args,
                "submit",
                "idea/v2",
                "--cmd",
                "python train.py",
                "--workdir",
                "lab",
                "--gpus",
                "2",
                "--env",
                "HP_BATCH=32",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {"id": "item"}
    assert send.call_args.args == (
        "POST",
        "/v1/research/queue/items",
        {
            "scope": "lab",
            "variant_id": "variant",
            "command": "python train.py",
            "workdir": "lab",
            "gpus": 2,
            "min_mem_gb": 0,
            "device_id": None,
            "env": {"HP_BATCH": "32"},
        },
    )
    assert _cli.main([*args, "order", "second", "item"]) == 0
    assert send.call_args.args == (
        "PUT",
        "/v1/research/queue/order",
        {"scope": "lab", "revision": 2, "item_ids": ["second", "item"]},
    )
    assert _cli.main([*args, "cancel", "item"]) == 0
    assert send.call_args.args == ("DELETE", "/v1/research/queue/items/item", None)


def test_queue_settings_change_only_the_explicit_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    send = Mock(return_value=(200, {"revision": 2}))
    monkeypatch.setattr(_cli, "connect", lambda scope: sdk.connect(scope=scope, transport=send))
    args = ["--scope", "lab", "queue", "settings"]
    assert _cli.main(args) == 0
    assert send.call_args.args == ("GET", "/v1/research/queue?scope=lab", None)
    for flags, fields in [
        (["--backfill", "--revision", "0"], {"backfill": True, "revision": 0}),
        (["--no-backfill"], {"backfill": False}),
        (["--device", "a", "--device", "b"], {"allowed_devices": ["a", "b"]}),
        (["--all-devices"], {"allowed_devices": []}),
    ]:
        assert _cli.main([*args, *flags]) == 0
        assert send.call_args.args == ("PATCH", "/v1/research/queue", {"scope": "lab", **fields})


def test_queue_conflict_no_implicit_retry(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    send = Mock(
        return_value=(
            409,
            {"error": {"details": {"reason": "queue_changed", "queue": {"revision": 5}}}},
        )
    )
    monkeypatch.setattr(_cli, "connect", lambda scope: sdk.connect(scope="lab", transport=send))
    assert _cli.main(["queue", "order", "a", "b", "--revision", "4"]) == 1
    assert send.call_count == 1
    assert "409" in capsys.readouterr().err


def test_sample_hides_process_owners_and_handles_mixed_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owners = {"self": "me", "1": "me", "2": "me", "3": "other-user"}
    monkeypatch.setattr(_worker, "_owner", owners.get)

    def smi(args: list[str]) -> list[list[str]]:
        if args[0].startswith("--query-gpu="):
            return [
                ["1", "B", "GPU-b", "[N/A]", "10", "1024", "-"],
                ["0", "A", "GPU-a", "20", "11", "2048", "60"],
            ]
        return [["GPU-a", "1", "10"], ["GPU-a", "2", "1"], ["GPU-b", "3", "-"]]

    gpus = _worker.sample(run=smi, mine={1: "run"})
    assert [gpu["index"] for gpu in gpus] == [0, 1]
    assert gpus[0]["processes"] == [
        {"mem_mb": 10, "os_user": "me", "run_id": "run"},
        {"mem_mb": 1, "os_user": "me"},
    ]
    assert gpus[1]["processes"] == [{"mem_mb": 0, "os_user": "other"}]
    assert _worker.sample(run=smi, show_users=True)[1]["processes"][0]["os_user"] == "other-user"
    assert not _worker.changed(gpus, gpus)
    assert _worker.changed(gpus, _worker.sample(run=smi))


def test_gpu_change_thresholds_and_device_identity() -> None:
    original = {"uuid": "GPU-a", "index": 0, "mem_used_mb": 100, "util_pct": 10, "processes": []}
    assert _worker.changed(None, [original])
    assert _worker.changed([original], [])
    assert not _worker.changed([original], [{**original, "util_pct": 14, "mem_used_mb": 355}])
    for change in ({"util_pct": 5}, {"mem_used_mb": 356}, {"uuid": "GPU-b"}):
        assert _worker.changed([original], [{**original, **change}])


def test_worker_reports_heartbeat_while_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    send = Mock(return_value=(200, {}))
    worker = _worker.Worker(sdk.connect(scope="lab", transport=send), "device")
    monkeypatch.setattr(_worker, "sample", lambda **kwargs: [])
    clock = Mock()
    monkeypatch.setattr(_worker, "time", clock)
    for tick in (0, 10, 59, 60):
        clock.monotonic.return_value = tick
        worker.report()
    assert send.call_count == 2
    assert send.call_args.args == ("POST", "/v1/research/queue/devices/device/gpus", {"gpus": []})


@pytest.mark.parametrize(
    ("code", "stderr", "signal", "oom"),
    [
        (0, "", None, False),
        (137, "oom-kill\n", None, True),
        (-15, "", "SIGTERM", False),
        (1, "RuntimeError: CUDA out of memory, token=private-value\n", None, False),
    ],
)
def test_supervisor_start_exit_and_safe_error_events(
    code: int, stderr: str, signal: str | None, oom: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = Mock(pid=12, returncode=code, stdout=io.StringIO(""), stderr=io.StringIO(stderr))
    process.poll.return_value = code
    spawn = Mock(return_value=process)
    monkeypatch.setattr(_supervise.subprocess, "Popen", spawn)
    events = Mock()
    assert (
        _supervise.supervise(
            ["train", "--secret", "private-value"],
            events,
            env={"PRIVATE": "private-value"},
            cwd="work-dir",
            clock=lambda: 0,
        )
        == code
    )
    assert spawn.call_args.kwargs["env"]["MANTLE_SUPERVISED"] == "1"
    assert "private-value" not in str(events.emit.call_args_list)
    assert "work-dir" not in str(events.emit.call_args_list)
    assert spawn.call_args.kwargs["cwd"] == "work-dir"
    assert events.emit.call_args_list[0].args == ("exp.run.started", {"pid": 12})
    if code == 0:
        assert events.emit.call_count == 1
        return
    assert events.emit.call_count == 2
    kind, payload = events.emit.call_args.args
    assert kind == "exp.run.error"
    assert payload["exit_code"] == code and payload["signal"] == signal
    assert payload["kernel_oom"] is oom
    if code == 1:
        assert payload["exc_type"] == "RuntimeError"
        assert "CUDA out of memory" in payload["message"]


def test_supervisor_reports_stall_once_without_killing(monkeypatch: pytest.MonkeyPatch) -> None:
    process = Mock(pid=13, returncode=0, stdout=io.StringIO(), stderr=io.StringIO())
    process.poll.side_effect = [None, None, 0]
    monkeypatch.setattr(_supervise.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(_supervise, "time", Mock())
    events = Mock()
    clock = Mock(side_effect=[0, 0, 60, 120, 120])
    assert (
        _supervise.supervise(
            ["train"], events, stall_minutes=1, clock=clock, gpu_check=lambda pid: None
        )
        == 0
    )
    assert events.emit.call_count == 2
    events.emit.assert_called_with(
        "exp.run.stalled", {"idle_minutes": 1.0, "gpu_busy": None}, source="supervisor"
    )
    process.terminate.assert_not_called()
    process.kill.assert_not_called()


def test_supervisor_does_not_call_a_quiet_run_stalled_while_its_gpu_is_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = Mock(pid=14, returncode=0, stdout=io.StringIO(), stderr=io.StringIO())
    process.poll.side_effect = [None, None, 0]
    monkeypatch.setattr(_supervise.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(_supervise, "time", Mock())
    events = Mock()
    ticks = iter([0, 0, 60, 60, 120])
    assert (
        _supervise.supervise(
            ["train"],
            events,
            stall_minutes=1,
            clock=lambda: next(ticks, 120),
            gpu_check=lambda pid: True,
        )
        == 0
    )
    assert [c.args[0] for c in events.emit.call_args_list] == ["exp.run.started"]


def test_traceback_info_reads_type_and_innermost_user_frames() -> None:
    lines = [
        "Traceback (most recent call last):",
        '  File "/home/u/p/train.py", line 60, in main',
        '  File "/usr/lib/python3.11/site-packages/torch/nn/module.py", line 1, in __call__',
        '  File "/home/u/p/model.py", line 33, in forward',
        "KeyError: 'edge_feat'",
    ]
    info = _supervise.traceback_info(lines)
    assert info == {
        "exc_type": "KeyError",
        "frames": ["train.py:main", "model.py:forward"],
        "where": "model.py:33",
    }
    assert "/home/u" not in str(info)
