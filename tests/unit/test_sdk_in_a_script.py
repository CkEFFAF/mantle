"""The SDK inside a training script: old Pythons, distributed runs and machines without Mantle (0023 §5)."""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SDK = Path(__file__).parents[2] / "packages/mantle-sdk/src"
RUN = "019a0000-0000-7000-8000-000000000001"
SCRIPT = """
import os
import mantle_sdk as mantle
run = mantle.init(project="toy", config={"epochs": 2}, goal={"metric": "acc"})
run.expect("acc", at_step=1, ref="parent")
for epoch in range(2):
    with mantle.phase("train"):
        mantle.log({"acc": epoch, "epoch": epoch}, step=epoch)
    mantle.evaluated("val", {"mR@50": 1.0}, step=epoch)
mantle.checkpoint("a.pt", step=1)
mantle.artifact("a.pt")
run.log_table("t", [{"a": 1}])
for say in (mantle.note, mantle.alert, mantle.ask):
    say("x")
if os.environ.get("RANK") == "1":
    raise RuntimeError("CUDA out of memory")
"""


def _run(
    tmp_path: Path, python: str = sys.executable, **env: str
) -> tuple[int, list[dict[str, object]], str]:
    (tmp_path / "t.py").write_text(SCRIPT)
    file = tmp_path / "run.jsonl"
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("MANTLE_", "PYTHON"))}
    given = {
        "MANTLE_RUN_FILE": str(file),
        "MANTLE_RUN_ID": RUN,
        "MANTLE_SCOPE": "user:x/project:p",
        "MANTLE_VARIANT": "a/b",
        "MANTLE_CACHE": str(tmp_path / "cache"),
        "PYTHONPATH": str(SDK),
    }
    done = subprocess.run(
        [python, "t.py"], cwd=tmp_path, env={**clean, **given, **env}, capture_output=True,
        text=True, timeout=60, check=False,
    )  # fmt: skip
    lines = file.read_text().splitlines() if file.exists() else []
    return done.returncode, [json.loads(line) for line in lines], done.stderr


def _kinds(rows: list[dict[str, object]]) -> set[str]:
    return {str(row["b"]["kind"]) for row in rows if row["p"] == "event"}  # type: ignore[index]


@pytest.mark.parametrize("version", ["current", "3.8"])
def test_a_script_says_everything_without_a_server(tmp_path: Path, version: str) -> None:
    python = sys.executable
    if version != "current":
        homes = Path.home().glob(".local/share/uv/python/cpython-3.8*/bin/python3.8")
        python = next((str(p) for p in homes), "")
        if not python:
            pytest.skip("Python 3.8 is not installed here")
    code, rows, error = _run(tmp_path, python)
    assert (code, error) == (0, "")
    said = {"best", "phase", "evaluated", "check", "checkpoint", "artifact", "note", "alert"}
    assert {"exp.run." + kind for kind in (*said, "attention", "finished")} <= _kinds(rows)
    assert {row["p"] for row in rows} == {
        *("run", "register", "metrics", "event", "checkpoint", "results", "end")
    }


def test_a_metric_that_stops_getting_better_is_told_once_until_the_next_best(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mantle_sdk as mantle
    from mantle_sdk import _run as sdk

    file = tmp_path / "run.jsonl"
    for name, value in (("RUN_FILE", str(file)), ("RUN_ID", RUN), ("SCOPE", "user:x/project:p")):
        monkeypatch.setenv("MANTLE_" + name, value)
    monkeypatch.setattr(sdk, "run", None)
    mantle.init(project="p", snapshot=False)
    mantle.track("acc", patience=2, then="ask")
    for step, value in enumerate((3, 2, 2, 1, 4, 4, 4, 4)):
        mantle.log({"acc": value, "loss": 1}, step=step)
        mantle.log({"loss": 1}, step=step)  # Says nothing about it.
    with pytest.raises(ValueError, match="patience"):
        mantle.track("acc", patience=-1)
    mantle.finish()
    said = [json.loads(line)["b"] for line in file.read_text().splitlines()]
    kinds = [(e["kind"][8:], e["payload"].get("step")) for e in said if "kind" in e]
    assert [k for k in kinds if k[0] in ("best", "plateau", "attention")] == [
        ("best", 0), ("plateau", 2), ("attention", 2), ("best", 4), ("plateau", 6), ("attention", 6),
    ]  # fmt: skip


def test_only_the_first_process_logs_but_every_error_is_told(tmp_path: Path) -> None:
    code, rows, _ = _run(tmp_path, RANK="1")
    assert code == 1 and [row["p"] for row in rows] == ["event"]
    assert _kinds(rows) == {"exp.run.error"}


def test_a_variant_nobody_linked_does_not_end_the_training(tmp_path: Path) -> None:
    (tmp_path / "run-context.json").write_text("{broken")
    assert _run(tmp_path)[0] == 0


def test_elsewhere_the_same_script_runs_without_mantle(tmp_path: Path) -> None:
    script = SCRIPT.replace('project="toy"', 'project="toy", required=False')
    (tmp_path / "e.py").write_text(script)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MANTLE_")}
    done = subprocess.run(
        [sys.executable, "e.py"], cwd=tmp_path, env={**env, "PYTHONPATH": str(SDK)},
        capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip
    assert done.returncode == 0 and "not recorded" in done.stderr


def test_the_sdk_keeps_to_the_syntax_of_python_3_8() -> None:
    for file in SDK.rglob("*.py"):
        tree = ast.parse(file.read_text(), feature_version=(3, 8))
        assert "from __future__ import annotations" in file.read_text(), file.name
        assert not [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.BitOr)
            and isinstance(node.left, ast.Dict)
        ], file.name
