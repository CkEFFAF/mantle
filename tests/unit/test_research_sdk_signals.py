"""Queue-worker stop delivery uses only local child handles. No shells, network or real GPUs."""

import io
import json
import threading
from pathlib import Path
from unittest.mock import Mock

import mantle_sdk as sdk
import pytest
from mantle_sdk import __main__, _cli, _research, _supervise, _worker

SIGNALS = "/v1/research/queue/devices/device/signals"
ACK = "/v1/research/stops/stop/delivered"
STOP = {"id": "stop", "scope_id": "lab", "state": "approved", "queue_item_id": "item", "version": 2}


def test_signals_cli_is_read_only_and_filtered(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    send = Mock(
        return_value=(200, [STOP, {**STOP, "state": "requested"}, {**STOP, "scope_id": "other"}])
    )
    client = sdk.connect(scope="lab", transport=send)
    monkeypatch.setattr(_cli, "connect", lambda scope: client)
    assert __main__.main(["queue", "signals", "--device", "device"]) == 0
    assert json.loads(capsys.readouterr().out) == [STOP]
    send.assert_called_once_with("GET", SIGNALS, None)


def child() -> Mock:
    process = Mock(pid=42)
    process.poll.return_value = None
    return process


def test_ignores_foreign_ids_incomplete_requests_and_exited_processes() -> None:
    send = Mock(
        return_value=(
            200,
            [
                {**STOP, "queue_item_id": "elsewhere", "pid": 42},
                {**STOP, "queue_item_id": None},
                {**STOP, "queue_item_id": "exited"},
                {**STOP, "version": True},
                {**STOP, "version": 0},
                {**STOP, "id": None},
                {**STOP, "scope_id": "other"},
                {**STOP, "state": "rejected"},
            ],
        )
    )
    worker = _worker.Worker(sdk.connect(scope="lab", transport=send), "device")
    alive, exited = child(), child()
    exited.poll.return_value = 0
    worker._running = {"item": _worker._Child(alive), "exited": _worker._Child(exited)}
    worker.poll_stops()
    alive.terminate.assert_not_called()
    exited.terminate.assert_not_called()
    send.assert_called_once_with("GET", SIGNALS, None)


def test_no_signal_when_child_is_replaced_during_fetch() -> None:
    new, old = child(), child()

    def fetch(*args: object) -> tuple[int, list[dict[str, object]]]:
        worker._running["item"] = _worker._Child(new)
        return 200, [STOP]

    send = Mock(side_effect=fetch)
    worker = _worker.Worker(sdk.connect(scope="lab", transport=send), "device")
    worker._running["item"] = _worker._Child(old)
    worker.poll_stops()
    new.terminate.assert_not_called()
    old.terminate.assert_not_called()
    send.assert_called_once_with("GET", SIGNALS, None)


def test_request_and_termination_failure_never_acks_or_echoes_input(
    capsys: pytest.CaptureFixture[str],
) -> None:
    process = child()
    process.terminate.side_effect = [OSError("hidden"), None]
    send = Mock(
        side_effect=[OSError("hidden"), (200, [STOP]), (200, [STOP]), (200, {}), (200, [STOP])]
    )
    worker = _worker.Worker(sdk.connect(scope="lab", transport=send), "device")
    worker._running["item"] = _worker._Child(process)
    worker.poll_stops()
    worker.poll_stops()
    assert send.call_count == 2
    assert process.terminate.call_count == 1
    worker.poll_stops()
    send.assert_called_with("POST", ACK, {"version": 2})
    worker.poll_stops()
    assert process.terminate.call_count == 2 and send.call_count == 5
    err = capsys.readouterr().err
    assert "stop requests unavailable" in err and "could not stop child process" in err
    assert "hidden" not in err


@pytest.mark.parametrize("final_status", [200, 404, 409])
def test_receipt_retried_after_process_exit_without_resending_stop(final_status: int) -> None:
    process = child()
    send = Mock(
        side_effect=[
            (200, [STOP, STOP]),
            OSError(),
            (200, [STOP]),
            (503, {}),
            OSError(),
            (final_status, {}),
            (200, []),
        ]
    )
    worker = _worker.Worker(sdk.connect(scope="lab", transport=send), "device")
    worker._running["item"] = _worker._Child(process)
    worker.poll_stops()
    worker.poll_stops()
    worker._running.clear()
    worker.poll_stops()
    worker.poll_stops()
    assert [call.args for call in send.call_args_list if call.args[0] == "POST"] == [
        ("POST", ACK, {"version": 2})
    ] * 3
    process.terminate.assert_called_once_with()
    assert worker._receipts == {}


@pytest.mark.parametrize("persistent_failure", [True, False])
def test_once_supervises_its_own_child_until_exit_and_flushes_receipt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, persistent_failure: bool
) -> None:
    process = child()
    process.stdout = io.StringIO()
    process.stderr = io.StringIO()
    process.returncode = -15
    terminated = threading.Event()

    def terminate() -> None:
        process.poll.return_value = -15
        terminated.set()

    process.terminate.side_effect = terminate
    monkeypatch.setattr(_research, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(_supervise.subprocess, "Popen", Mock(return_value=process))

    def wait_for_stop(_: float) -> None:
        if not terminated.wait(timeout=3):
            process.poll.return_value = 1

    monkeypatch.setattr(_supervise, "time", Mock(sleep=wait_for_stop))
    monkeypatch.setattr(_worker, "SAMPLE_EVERY_S", 0.01)
    monkeypatch.setattr(_worker, "sample", lambda **kwargs: [])
    calls: list[str] = []

    def transport(method: str, path: str, body: object) -> tuple[int, object]:
        calls.append(path)
        if path == SIGNALS:
            return 200, [STOP] if not terminated.is_set() else []
        if path == ACK:
            if not terminated.is_set():
                calls.append("premature")
            if persistent_failure or calls.count(ACK) == 1:
                return 503, {}
            return 200, {}
        if path.endswith("/claim"):
            return 200, {"item": {"id": "item", "command": "train", "workdir": str(tmp_path)}}
        return 200, {}

    worker = _worker.Worker(sdk.connect(scope="lab", transport=transport), "device", once=True)
    assert worker.loop() == int(persistent_failure)
    assert calls.count("/v1/research/queue/claim") == 1 and calls.count(SIGNALS) >= 2
    assert "premature" not in calls
    assert calls.count(ACK) == (3 if persistent_failure else 2)
    assert calls.index("/v1/research/queue/items/item/started") < calls.index(ACK)
    assert "/v1/research/queue/items/item/finished" in calls
    process.terminate.assert_called_once_with()
    assert not worker._running


def test_worker_cli_claims_only_once_when_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    send = Mock(side_effect=[(200, []), (200, {}), (200, {"item": None})])
    monkeypatch.setattr(_worker, "sample", lambda **kwargs: [])
    monkeypatch.setattr(_cli, "connect", lambda scope: sdk.connect(scope="lab", transport=send))
    assert __main__.main(["queue", "worker", "--device", "device", "--once"]) == 0
    assert [c.args[1] for c in send.call_args_list] == [
        SIGNALS,
        "/v1/research/queue/devices/device/gpus",
        "/v1/research/queue/claim",
    ]


def test_failed_child_start_cleans_registration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    send = Mock(return_value=(200, {}))
    worker = _worker.Worker(sdk.connect(scope="lab", transport=send), "device")

    def failed_process(*args: object, **kwargs: object) -> None:
        register = kwargs["on_start"]
        assert callable(register)
        register(child())
        raise OSError("hidden")

    monkeypatch.setattr(_worker, "supervise", failed_process)
    thread = worker.launch({"item": {"id": "item", "command": "train", "workdir": str(tmp_path)}})
    thread.join(timeout=3)
    assert not thread.is_alive() and not worker._running
    assert "hidden" not in str(send.call_args_list)
    assert "hidden" not in capsys.readouterr().err


def test_worker_once_failure_is_nonzero_and_keeps_log_fixed(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_worker, "sample", lambda **kwargs: [])
    send = Mock(side_effect=[(200, []), OSError("hidden")])
    assert sdk.connect(scope="lab", transport=send).queue_worker("device", once=True) == 1
    assert capsys.readouterr().err.strip() == "mantle: queue operation failed"


def test_version_in_transport_and_package_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    import tomllib
    from unittest.mock import MagicMock

    from mantle_sdk import _run

    project = Path(__file__).resolve().parents[2] / "packages" / "mantle-sdk" / "pyproject.toml"
    assert tomllib.loads(project.read_text())["project"]["version"] == sdk.__version__ == "0.3.0"
    open_url = MagicMock()
    reply = open_url.return_value.__enter__.return_value
    reply.status = 200
    reply.read.return_value = b"[]"
    monkeypatch.setattr(_run.urllib.request, "urlopen", open_url)
    assert (
        sdk.connect(scope="lab", url="https://example.invalid", token="test").queue_signals(
            "device"
        )
        == []
    )
    assert open_url.call_args.args[0].get_header("User-agent") == f"mantle-sdk/{sdk.__version__}"
