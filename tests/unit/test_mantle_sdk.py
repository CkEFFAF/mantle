"""The Python SDK buffers points, retries outages and closes runs with a status."""

import math
import threading
from typing import Any
from uuid import UUID

import pytest
from mantle_sdk import _run as sdk


class FakeServer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []
        self.points: list[dict[str, Any]] = []
        self.down = 0
        self.lock = threading.Lock()

    def __call__(self, method: str, path: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        with self.lock:
            self.calls.append((method, path, body))
            if self.down:
                self.down -= 1
                raise OSError("connection refused")
        if method == "POST" and path == "/v1/experiments":
            assert body is not None
            if body["project"] == "forbidden":
                return 403, {"error": {"message": "Missing experiments.write"}}
            return 201, {"id": "e1", **body}
        if method == "POST" and path.endswith("/metrics"):
            assert body is not None
            with self.lock:
                self.points.extend(body["points"])
            return 200, {"accepted": len(body["points"])}
        return 200, {}


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sdk.time, "sleep", lambda seconds: None)


def test_points_are_flattened_numbered_and_sent_in_batches() -> None:
    server = FakeServer()
    run = sdk.Run(server, project="vision", name="r1", config={"lr": 0.1}, background=False)
    assert server.calls[0][2] is not None and server.calls[0][2]["config"] == {"lr": 0.1}
    for _ in range(3):
        run.log({"loss": 1.5, "eval": {"acc": 0.5, "ok": True}, "name": "skip me"})
    run.log({"loss": math.nan, "lr": 0.01}, step=10)
    run.log({"loss": 0.25})
    for step in range(2500):
        run.log({"x": step}, step=100 + step)
    assert run.flush()
    by_key = {(p["key"], p["step"]): p["value"] for p in server.points}
    assert by_key[("loss", 0)] == 1.5 and by_key[("eval/acc", 2)] == 0.5
    assert by_key[("eval/ok", 1)] == 1.0 and ("name", 0) not in by_key
    assert ("loss", 10) not in by_key and by_key[("lr", 10)] == 0.01
    assert by_key[("loss", 11)] == 0.25  # Steps continue after the largest one seen.
    batches = [c for c in server.calls if c[1].endswith("/metrics")]
    assert all(len(c[2]["points"]) <= sdk.BATCH for c in batches if c[2] is not None)
    run.finish()
    method, path, body = server.calls[-1]
    assert (method, path) == ("PATCH", "/v1/experiments/e1")
    assert body == {
        "status": "finished",
        "summary": {"_sdk": {"dropped_points": 0, "skipped_non_finite": 1}},
    }
    with pytest.raises(sdk.MantleError):
        run.log({"late": 1})


def test_a_full_summary_does_not_block_the_final_status(caplog: pytest.LogCaptureFixture) -> None:
    server = FakeServer()

    def full(method: str, path: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        if path.endswith("/metrics") or method == "PATCH" and body and "summary" in body:
            server.calls.append((method, path, body))
            return 422, {}
        return server(method, path, body)

    run = sdk.Run(full, project="p", name="r", background=False)
    run.log({"loss": 1, "accuracy": 0.5})
    run.finish("failed")
    assert run.status == "failed" and not server.points
    assert server.calls[-2][2] == {
        "status": "failed",
        "summary": {"_sdk": {"dropped_points": 2, "skipped_non_finite": 0}},
    }
    assert server.calls[-1] == ("PATCH", "/v1/experiments/e1", {"status": "failed"})
    assert "refused 2 points" in caplog.text and "SDK counters rejected" in caplog.text


def test_outages_keep_points_for_the_next_flush() -> None:
    server = FakeServer()
    run = sdk.Run(server, project="p", name="r", background=False)
    run.log({"a": 1.0})
    server.down = 3  # Every attempt of one flush fails.
    assert not run.flush()
    assert server.points == []
    assert run.flush()
    assert [p["key"] for p in server.points] == ["a"]


def test_finish_can_be_retried_after_metrics_or_final_status_fail() -> None:
    server = FakeServer()
    run = sdk.Run(server, project="p", name="r", background=False)
    run.log({"loss": 1})
    server.down = 3
    with pytest.raises(sdk.MantleError, match="metrics could not be sent"):
        run.finish(timeout_s=0)
    assert run.status == "running" and server.points == []
    assert not any(method == "PATCH" for method, _, _ in server.calls)

    assert run.flush()
    server.down = 3
    with pytest.raises(sdk.MantleError, match="unreachable"):
        run.finish()
    assert run.status == "running"
    run.finish()
    assert run.status == "finished" and len(server.points) == 1


def test_create_is_not_retried_when_the_response_is_lost() -> None:
    server = FakeServer()
    server.down = 1
    with pytest.raises(sdk.MantleError, match="unreachable"):
        sdk.Run(server, project="p", name="r", background=False)
    assert len(server.calls) == 1


def test_refusals_raise_and_context_managers_mark_failures() -> None:
    def fail_job() -> None:
        raise ValueError("boom")

    server = FakeServer()
    with pytest.raises(sdk.MantleError, match="experiments.write"):
        sdk.Run(server, project="forbidden", name="r", background=False)
    with pytest.raises(ValueError, match="boom"), sdk.Run(server, project="p", name="r") as run:
        run.log({"a": 1})
        fail_job()
    assert run.status == "failed"
    assert server.calls[-1][2] == {"status": "failed"}
    assert [p["key"] for p in server.points] == ["a"]


def test_module_helpers_and_disabled_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MANTLE_MODE", "disabled")
    started = sdk.init("p", "r")
    sdk.log({"a": 1})
    sdk.finish()
    assert started.id is None and started.status == "finished"
    monkeypatch.delenv("MANTLE_MODE")
    monkeypatch.delenv("MANTLE_URL", raising=False)
    with pytest.raises(sdk.MantleError, match="MANTLE_URL"):
        sdk.init("p")
    server = FakeServer()
    monkeypatch.setattr(sdk, "_install_hooks", lambda: None)
    real = sdk.init("p", "r", transport=server)
    sdk.log({"a": 2}, step=5)
    sdk.finish("crashed")
    assert real.status == "crashed" and server.points[0]["step"] == 5


def test_a_training_says_when_it_should_be_looked_at() -> None:
    from unittest.mock import Mock

    from mantle_sdk import _cli
    from mantle_sdk._supervise import EpochLines

    send = Mock(return_value=(200, {"id": "x"}))
    run = sdk.Run(send, project="p", name="n", existing=str(UUID(int=1)), background=False)
    run.look_at(70, 40, 40)
    assert send.call_args.args == (
        "PATCH", f"/v1/experiments/{UUID(int=1)}", {"summary": {"_look_at": [40, 70]}},
    )  # fmt: skip
    for bad in ((0,), (True,), (1.5,), tuple(range(1, 14))):
        with pytest.raises(ValueError):
            run.look_at(*bad)
    parse = _cli._parser().parse_args
    given = ["queue", "submit", "a/b", "--cmd", "x", "--workdir", "/w", "--look-at"]
    assert parse([*given, "40, 55"]).look_at == "40,55"
    with pytest.raises(SystemExit):
        parse([*given, "40;55"])

    now, told = [100.0], Mock()
    watch = EpochLines(told, "r", lambda: now[0])
    watch._tell = told  # type: ignore[method-assign]
    for line in ("loading\n", "Epoch [3/100] loss 0.1\n", "Epoch [4/100]\n", "best epoch: 2\n"):
        watch.line(line)
    now[0] += 31
    watch.line("ep 7: loss 0.2")
    for thread in threading.enumerate():
        if thread is not threading.current_thread() and thread.daemon:
            thread.join(0.2)
    assert sorted(c.args[0]["done"] for c in told.call_args_list) == [3, 7]
