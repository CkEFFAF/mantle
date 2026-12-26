"""Commands that outlive the call and the client that started them."""

import asyncio
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from mantle_device import background
from mantle_device.background import Background
from mantle_device.files import set_allowed
from mantle_device.operations import OperationError, Operations

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell commands")


@pytest.fixture
def ops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Operations:
    for name in ("config", "work"):
        (tmp_path / name).mkdir()
    set_allowed(tmp_path / "config", [tmp_path / "work"])
    monkeypatch.setattr(background, "LOOK_S", 0.05)
    return Operations(tmp_path / "config")


async def _quiet(level: str, message: str) -> None:
    return None


async def _start(ops: Operations, tmp_path: Path, command: str, **more: object) -> str:
    key = str(uuid4())
    work = str(tmp_path / "work")
    args = {"cwd": work, "allowed_root": work, "command": command, "background": True}
    started = await ops.run("shell.exec", {**args, "job_id": key, **more}, _quiet)
    assert isinstance(started, dict) and started["id"] == key
    return key


async def _call(ops: Operations, op: str, **args: object) -> dict[str, Any]:
    found = await ops.run("background." + op, args, _quiet)
    assert isinstance(found, dict)
    return found


async def test_a_look_names_the_gpus_only_when_asked(
    ops: Operations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked, card = list[int](), {"index": 1, "name": "RTX 3090"}
    monkeypatch.setattr(background, "gpus_of", lambda pid: asked.append(pid) or [card])
    key = await _start(ops, tmp_path, "sleep 30")
    assert "gpus" not in await _call(ops, "look", id=key) and not asked
    assert (await _call(ops, "look", id=key, gpus=True))["gpus"] == [card]
    assert asked == [int((tmp_path / "config/background" / key / "pid").read_text())]
    await _call(ops, "stop", id=key)
    assert "gpus" not in await _call(ops, "look", id=key, gpus=True)


async def test_the_call_returns_at_once_and_the_end_is_reported(
    ops: Operations, tmp_path: Path
) -> None:
    begun = time.monotonic()
    key = await _start(ops, tmp_path, "sleep 0.6; echo out; echo err >&2; pwd; exit 3")
    assert time.monotonic() - begun < 0.6
    assert (await _call(ops, "look", id=key))["state"] == "running"
    assert await _call(ops, "wait", timeout_s=0) == {"over": [], "running": [key]}
    [over] = (await _call(ops, "wait", timeout_s=20))["over"]
    assert (over["id"], over["state"], over["exit_code"]) == (key, "ended", 3)
    assert over["log_tail"] == f"out\nerr\n{tmp_path / 'work'}\n"
    assert "stopped" not in over and over["duration_s"] >= 0.5


async def test_a_result_stays_until_the_gateway_has_it_and_its_log_after_that(
    ops: Operations, tmp_path: Path
) -> None:
    key = await _start(ops, tmp_path, "echo done")
    later = Operations(tmp_path / "config")  # The client was updated or restarted.
    for _ in range(2):
        assert (await _call(later, "wait", timeout_s=20))["over"][0]["id"] == key
    await _call(later, "forget", ids=[key])
    assert await _call(later, "wait", timeout_s=0) == {"over": [], "running": []}
    assert (await _call(later, "look", id=key))["log_tail"] == "done\n"


async def test_stop_ends_everything_the_command_started(ops: Operations, tmp_path: Path) -> None:
    key = await _start(ops, tmp_path, "sleep 47.5 & sleep 47.5")
    found = await _call(ops, "stop", id=key)
    assert found["stopped"] is True and found["state"] == "lost"
    await asyncio.sleep(0.2)
    running = [p for p in Path("/proc").glob("[0-9]*/cmdline") if _bytes(p) == b"sleep\x0047.5\x00"]
    assert not running


def _bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


async def test_a_command_that_went_away_is_lost_not_running(
    ops: Operations, tmp_path: Path
) -> None:
    key = await _start(ops, tmp_path, "sleep 30")
    pid = int((tmp_path / "config/background" / key / "pid").read_text())
    os.killpg(pid, signal.SIGKILL)
    [over] = (await _call(ops, "wait", timeout_s=20))["over"]
    assert over["state"] == "lost" and "stopped" not in over and "exit_code" not in over


async def test_what_may_not_start_leaves_nothing_behind(ops: Operations, tmp_path: Path) -> None:
    key = await _start(ops, tmp_path, "sleep 5")
    with pytest.raises(OperationError) as again:
        await ops.background.start(key, "true", tmp_path, dict(os.environ))
    assert again.value.code == "state_conflict"
    for bad in ("../x", "", None, "a" * 36):
        with pytest.raises(OperationError):
            await _call(ops, "look", id=bad)
    with pytest.raises(OperationError):
        await _start(ops, tmp_path, "true", cwd=str(tmp_path))
    with pytest.raises(OperationError):
        await _call(ops, "look", id=str(uuid4()))
    await _call(ops, "stop", id=key)


async def test_only_so_many_run_at_once(
    ops: Operations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(background, "MAX_RUNNING", 1)
    key = await _start(ops, tmp_path, "sleep 5")
    with pytest.raises(OperationError) as refused:
        await _start(ops, tmp_path, "true")
    assert refused.value.code == "state_conflict"
    await _call(ops, "stop", id=key)
    await _start(ops, tmp_path, "true")


async def test_old_logs_are_removed(ops: Operations, tmp_path: Path) -> None:
    key = await _start(ops, tmp_path, "true")
    await _call(ops, "wait", timeout_s=20)
    await _call(ops, "forget", ids=[key])
    folder = tmp_path / "config/background" / key
    os.utime(folder / "seen", (0, 0))
    await _start(ops, tmp_path, "true")
    assert not folder.exists()


async def test_the_folder_is_private(ops: Operations, tmp_path: Path) -> None:
    key = await _start(ops, tmp_path, "echo secret")
    folder = Background(tmp_path / "config")._folder(key)
    assert folder.stat().st_mode & 0o077 == 0
    assert folder.parent.stat().st_mode & 0o077 == 0


RUN = "019a0000-0000-7000-8000-000000000001"
TRAINING = """
import sys, time
import mantle_sdk as mantle
run = mantle.init(project="toy", config={"train": {"epochs": 3}}, goal={"metric": "mR@50"}, snapshot=False)
run.expect("mR@50", at_step=1, ref="parent")
for epoch in range(int(sys.argv[1])):
    mantle.log({"loss": 1 / (epoch + 1), "mR@50": 10.0 + epoch, "epoch": epoch}, step=epoch)
    time.sleep(float(sys.argv[2]))
mantle.checkpoint("best.pt", step=2, kind="best_val")
mantle.alert("看一下")
mantle.ask("第 2 轮后没有提升")
"""


def _experiment(**context: object) -> dict[str, object]:
    return {"run_id": RUN, "scope": "user:x/project:p", "variant": "a/b", "context": context}


async def _records(ops: Operations, key: str) -> list[dict[str, Any]]:
    found, offset = list[dict[str, Any]](), 0
    while True:
        part = await _call(ops, "records", id=key, offset=offset)
        found += [json.loads(line) for line in part["text"].splitlines()]
        offset = part["next"]
        if not part["more"]:
            return found


async def test_a_training_logs_with_the_sdk_and_nothing_to_configure(
    ops: Operations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PYTHONPATH", raising=False)
    (tmp_path / "work/train.py").write_text(TRAINING)
    parent = {"mR_50": {"1": 10.5}}
    key = await _start(
        ops,
        tmp_path,
        f"env | grep MANTLE_TOKEN; {sys.executable} train.py 3 0",
        experiment=_experiment(variant_id=RUN, parent=parent),
    )
    [over] = (await _call(ops, "wait", timeout_s=30))["over"]
    assert (over["exit_code"], over["log_tail"]) == (0, "")
    rows = await _records(ops, key)
    points = [p for row in rows if row["p"] == "metrics" for p in row["b"]]
    assert [(step, values["mR_50"]) for step, _, values in points] == [(0, 10), (1, 11), (2, 12)]
    events = {row["b"]["kind"]: row["b"]["payload"] for row in rows if row["p"] == "event"}
    assert events["exp.run.check"]["result"] == "pass"
    assert events["exp.run.best"] == {"metric": "mR_50", "value": 12.0, "step": 2, "previous": 11.0}
    assert events["exp.run.attention"]["text"] == "第 2 轮后没有提升"
    assert {"exp.run.alert", "exp.run.checkpoint", "exp.run.finished"} <= set(events)
    progress = [row["b"]["summary"]["_progress"] for row in rows if "_progress" in str(row)]
    assert (progress[-1]["done"], progress[-1]["total"]) == (2, 3)
    # Read on from where it stood; nothing is told twice.
    whole = await _call(ops, "records", id=key, offset=0)
    assert (await _call(ops, "records", id=key, offset=whole["next"]))["text"] == ""


async def test_a_training_that_listens_ends_by_itself_before_it_is_ended(
    ops: Operations, tmp_path: Path
) -> None:
    (tmp_path / "work/train.py").write_text(TRAINING)
    key = await _start(
        ops, tmp_path, f"{sys.executable} train.py 1000 0.05", experiment=_experiment()
    )
    while not await _records(ops, key):
        await asyncio.sleep(0.05)
    asked = await _call(ops, "stop", id=key, grace_s=20, reason="用户停止")
    assert asked["state"] == "running" and asked["stopping_until"] > time.time()
    [over] = (await _call(ops, "wait", timeout_s=15))["over"]
    assert over["stopped"] is True and "StopRequested" in over["log_tail"]
    [end] = [row["b"] for row in await _records(ops, key) if row["p"] == "end"]
    assert end == {"reason": "stopped_by_user", "note": "用户停止"}


async def test_what_does_not_listen_is_ended_after_its_grace(
    ops: Operations, tmp_path: Path
) -> None:
    listens = 'echo x >> "$MANTLE_RUN_FILE"; sleep 60'
    key = await _start(ops, tmp_path, listens, experiment=_experiment())
    while (await _call(ops, "records", id=key))["next"] == 0:
        await asyncio.sleep(0.02)
    assert (await _call(ops, "stop", id=key, grace_s=0.3))["state"] == "running"
    begun = time.monotonic()
    assert (await _call(ops, "wait", timeout_s=20))["over"][0]["stopped"] is True
    assert time.monotonic() - begun < 10
    # Without the SDK there is nobody to ask.
    plain = await _start(ops, tmp_path, "sleep 60", experiment=_experiment())
    assert (await _call(ops, "stop", id=plain, grace_s=60))["state"] != "running"


async def test_an_experiment_must_name_its_run(ops: Operations, tmp_path: Path) -> None:
    for wrong in ("x", {"run_id": "../../etc"}):
        with pytest.raises(OperationError):
            await _start(ops, tmp_path, "true", experiment=wrong)


async def _held(
    ops: Operations, tmp_path: Path, command: str, patience: float, limit: float = 30
) -> tuple[str, dict[str, Any], list[tuple[str, str]]]:
    key, work, lines = str(uuid4()), str(tmp_path / "work"), list[tuple[str, str]]()

    async def emit(level: str, message: str) -> None:
        lines.append((level, message))

    args = {"cwd": work, "allowed_root": work, "command": command, "timeout_s": limit}
    found = await ops.run("shell.exec", {**args, "job_id": key, "patience_s": patience}, emit)
    assert isinstance(found, dict)
    return key, found, lines


async def test_a_command_that_is_quick_enough_answers_as_ever(
    ops: Operations, tmp_path: Path
) -> None:
    command = "echo out; echo err >&2; printf '%s' \"$PWD\"; exit 3"
    _, found, lines = await _held(ops, tmp_path, command, 10)
    work = str(tmp_path / "work")
    plain = await ops.run(
        "shell.exec", {"cwd": work, "allowed_root": work, "command": command}, _quiet
    )
    assert isinstance(plain, dict)
    assert {**found, "duration_s": 0} == {**plain, "duration_s": 0}
    assert found["exit_code"] == 3 and found["stderr_tail"] == "err\n"
    assert set(lines) == {("info", "out"), ("error", "err"), ("info", work)}
    assert not [*(tmp_path / "config/background").iterdir()]


async def test_a_slow_command_goes_on_after_the_answer_and_its_end_is_reported(
    ops: Operations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, found, _ = await _held(ops, tmp_path, "echo first; sleep 1; echo last; echo bad >&2", 0.3)
    assert found["background"] is True and found["id"] == key and "exit_code" not in found
    assert found["stdout_tail"] == "first\n" and found["duration_s"] < 1
    # The gateway is about to note it. Until then nobody else is told, or its end would be lost.
    assert await _call(ops, "wait", timeout_s=0) == {"over": [], "running": []}
    assert (await _call(ops, "look", id=key))["state"] == "running"
    monkeypatch.setattr(background, "SETTLE_S", 0)
    [over] = (await _call(ops, "wait", timeout_s=20))["over"]
    assert (over["id"], over["state"], over["exit_code"]) == (key, "ended", 0)
    assert over["log_tail"] == "first\nlast\n\n--- stderr\nbad\n"


async def test_the_limit_ends_it_whether_or_not_somebody_waits(
    ops: Operations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(background, "SETTLE_S", 0)
    _, waited, _ = await _held(ops, tmp_path, "echo a; sleep 48.5 & sleep 48.5", 10, 0.5)
    assert waited["timed_out"] is True and waited["exit_code"] == -9
    assert waited["stdout_tail"] == "a\n"
    key, found, _ = await _held(ops, tmp_path, "sleep 48.5 & sleep 48.5", 0.2, 0.8)
    assert found["background"] is True
    [over] = (await _call(ops, "wait", timeout_s=20))["over"]
    assert (over["id"], over["exit_code"], over["timed_out"]) == (key, -9, True)
    await asyncio.sleep(0.2)
    assert b"sleep\x0048.5\x00" not in [_bytes(p) for p in Path("/proc").glob("[0-9]*/cmdline")]


async def test_a_cancelled_call_stops_the_command_it_waits_for(
    ops: Operations, tmp_path: Path
) -> None:
    waiting = asyncio.create_task(_held(ops, tmp_path, "sleep 49.5", 20))
    await asyncio.sleep(0.4)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert b"sleep\x0049.5\x00" not in [_bytes(p) for p in Path("/proc").glob("[0-9]*/cmdline")]
    assert not [*(tmp_path / "config/background").iterdir()]


async def test_too_many_running_commands_do_not_keep_a_quick_one_from_running(
    ops: Operations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(background, "MAX_RUNNING", 0)
    _, found, _ = await _held(ops, tmp_path, "echo here", 5)
    assert (found["exit_code"], found["stdout_tail"]) == (0, "here\n")


async def test_large_and_broken_output_is_bounded(ops: Operations, tmp_path: Path) -> None:
    command = "head -c 3000000 /dev/zero | tr '\\0' x; echo; printf '\\377end'"
    _, found, lines = await _held(ops, tmp_path, command, 20)
    assert found["exit_code"] == 0 and len(found["stdout_tail"].encode()) <= 16 * 1024 + 8
    assert found["stdout_tail"].endswith("\ufffdend")
    assert max(len(text) for _, text in lines) <= background.MAX_LINE
    assert lines[-1] == ("info", "\ufffdend")
