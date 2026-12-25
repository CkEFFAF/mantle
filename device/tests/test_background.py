"""Commands that outlive the call and the client that started them."""

import asyncio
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
