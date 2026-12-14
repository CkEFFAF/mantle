"""Training logs written to files become experiment metrics (M7-03)."""

import json
from pathlib import Path
from typing import Any

import pytest
from mantle_sdk import __main__ as cli
from mantle_sdk import _ingest as ingest
from mantle_sdk import _run as sdk


class Recorder:
    def __init__(self) -> None:
        self.logged: list[tuple[int | None, dict[str, Any]]] = []

    def log(self, values: dict[str, Any], step: int | None = None) -> None:
        self.logged.append((step, dict(values)))


def test_records_keep_metrics_and_take_their_step_from_known_fields() -> None:
    assert ingest.record({"step": 5, "loss": 0.5, "eval": {"acc": 0.9}, "note": "x"}) == (
        5,
        {"loss": 0.5, "eval": {"acc": 0.9}},
    )
    assert ingest.record({"global_step": 7.0, "epoch": 0.5, "_runtime": 3, "time": 1.0}) == (
        7,
        {"epoch": 0.5},
    )
    assert ingest.record({"iteration": -1, "loss": 1})[0] is None
    assert ingest.record({"step": True, "loss": 1})[0] is None
    assert ingest.record({"step": 2.5, "loss": 1}) == (None, {"loss": 1})


def test_json_lines_csv_and_trainer_state_are_detected_and_read(tmp_path: Path) -> None:
    lines = tmp_path / "metrics.jsonl"
    lines.write_text('{"step": 0, "loss": 2}\nnot json\n[1, 2]\n\n{"step": 1, "loss": 1}\n')
    run = Recorder()
    counts = ingest.ingest(run, lines)
    assert run.logged == [(0, {"loss": 2}), (1, {"loss": 1})]
    assert (counts.records, counts.skipped_lines, counts.formats) == (2, 2, {"jsonl"})

    table = tmp_path / "log.csv"
    table.write_text("step,loss,phase,acc\n0,2.0,train,\n1,1.5,train,0.5\n2,1.0\n")
    run = Recorder()
    counts = ingest.ingest(run, table)
    assert run.logged == [(0, {"loss": 2.0}), (1, {"loss": 1.5, "acc": 0.5})]
    assert counts.skipped_lines == 1

    tabs = tmp_path / "log.tsv"
    tabs.write_text("iter\tval/acc\n3\t0.25\n")
    run = Recorder()
    ingest.ingest(run, tabs)
    assert run.logged == [(3, {"val/acc": 0.25})]

    state = tmp_path / "trainer_state.json"
    history = [{"step": 10, "loss": 1.2, "epoch": 0.1}, {"step": 20, "eval_loss": 0.9}]
    state.write_text(json.dumps({"global_step": 20, "log_history": history}))
    run = Recorder()
    ingest.ingest(run, state)
    assert run.logged == [(10, {"loss": 1.2, "epoch": 0.1}), (20, {"eval_loss": 0.9})]
    assert ingest.detect(tmp_path / "log.csv") == "csv"
    other = tmp_path / "out.txt"
    other.write_text('{"loss": 1}\n')
    assert ingest.detect(other) == "jsonl"
    with pytest.raises(ValueError, match="format"):
        ingest.ingest(Recorder(), other, fmt="yaml")


def test_following_a_growing_log_reads_each_line_once(tmp_path: Path) -> None:
    path = tmp_path / "metrics.jsonl"
    path.write_text('{"step": 0, "loss": 3}\n{"step": 1, "lo')
    writes = iter(['ss": 2}\n{"step": 2, "loss": 1}\n', '{"step": 3, "loss": 0.5}'])
    polls: list[float] = []

    def keep_going() -> bool:
        return len(polls) < 2

    def sleep(seconds: float) -> None:
        polls.append(seconds)
        with path.open("a") as handle:
            handle.write(next(writes))

    run = Recorder()
    counts = ingest.ingest(run, path, follow=True, keep_going=keep_going, poll_s=0.5, sleep=sleep)
    # The half-written line waits for its end; the unterminated last line is read at the end.
    assert [step for step, _ in run.logged] == [0, 1, 2, 3]
    assert counts.records == 4 and polls == [0.5, 0.5]


def test_following_a_rewritten_trainer_state_reads_only_new_entries(tmp_path: Path) -> None:
    path = tmp_path / "trainer_state.json"
    history: list[dict[str, Any]] = [{"step": 1, "loss": 2}]
    path.write_text(json.dumps({"log_history": history}))
    rounds = iter(range(3))

    def sleep(seconds: float) -> None:
        round_number = next(rounds)
        if round_number == 0:
            path.write_text("{ partial")  # Caught mid-rewrite: read again next time.
        else:
            history.append({"step": 1 + round_number, "loss": 2 - round_number / 2})
            path.write_text(json.dumps({"log_history": history}))

    calls = iter([True, True, True, False])
    run = Recorder()
    ingest.ingest(run, path, follow=True, keep_going=lambda: next(calls), sleep=sleep)
    assert run.logged == [(1, {"loss": 2}), (2, {"loss": 1.5}), (3, {"loss": 1.0})]


def test_the_command_line_imports_a_log_into_a_finished_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[str, str, Any]] = []

    def server(method: str, path: str, body: Any) -> tuple[int, Any]:
        calls.append((method, path, body))
        if path == "/v1/experiments":
            return 201, {"id": "e1"}
        return 200, {}

    monkeypatch.setattr(sdk, "http_transport", lambda url, token: server)
    monkeypatch.setattr(sdk, "_install_hooks", lambda: None)
    monkeypatch.setenv("MANTLE_URL", "https://mantle.example.test")
    monkeypatch.setenv("MANTLE_TOKEN", "token")
    folder = tmp_path / "exp7"
    folder.mkdir()
    log = folder / "metrics.jsonl"
    log.write_text('{"step": 0, "loss": 1}\n{"step": 1, "loss": 0.5}\n')
    config = tmp_path / "config.json"
    config.write_text('{"lr": 0.1}')
    code = cli.main(
        ["import", str(log), "--project", "3dssg", "--config", str(config), "--tag", "baseline"]
    )
    assert code == 0
    created = calls[0][2]
    assert (created["project"], created["name"], created["config"], created["tags"]) == (
        "3dssg",
        "exp7",
        {"lr": 0.1},
        ["baseline"],
    )
    points = [p for _, path, body in calls if path.endswith("/metrics") for p in body["points"]]
    assert [(p["key"], p["step"], p["value"]) for p in points] == [
        ("loss", 0, 1.0),
        ("loss", 1, 0.5),
    ]
    assert calls[-1][2]["status"] == "finished"
    assert "Imported 2 records into 3dssg/exp7." in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["import", str(log), "--project", "p", "--pid", "1"])


def test_a_live_process_is_seen_without_signalling_it() -> None:
    import os

    assert ingest.alive(os.getpid())
    assert not ingest.alive(2**22 + 12345)
