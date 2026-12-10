"""Operations stay inside allowed folders, stream output and stop on cancel."""

import asyncio
import base64
import sys
from pathlib import Path

import pytest
from mantle_device.operations import OperationError, Operations, allowed_roots, set_allowed


@pytest.fixture
def ops(tmp_path: Path) -> Operations:
    config = tmp_path / "config"
    config.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    set_allowed(config, [work])
    return Operations(config)


async def _quiet(level: str, message: str) -> None:
    return None


async def test_nothing_is_allowed_until_the_owner_allows_a_folder(tmp_path: Path) -> None:
    blank = Operations(tmp_path)
    with pytest.raises(OperationError) as refused:
        await blank.run("files.list", {"path": str(tmp_path)}, _quiet)
    assert refused.value.code == "forbidden"
    info = await blank.run("system.info", {}, _quiet)
    assert info["allowed"] == []  # type: ignore[index]


async def test_paths_cannot_escape_the_allowed_folder(ops: Operations, tmp_path: Path) -> None:
    work = tmp_path / "work"
    (tmp_path / "secret.txt").write_text("no")
    (work / "link").symlink_to(tmp_path / "secret.txt")
    for path in (str(tmp_path / "secret.txt"), str(work / ".." / "secret.txt"), str(work / "link")):
        with pytest.raises(OperationError) as refused:
            await ops.run("files.read", {"path": path}, _quiet)
        assert refused.value.code == "forbidden"
    assert allowed_roots(ops.directory) == [work.resolve()]


async def test_writes_and_bot_reads_respect_resolved_roots(ops: Operations, tmp_path: Path) -> None:
    work = tmp_path / "work"
    other = tmp_path / "other"
    other.mkdir()
    original = other / "original.txt"
    original.write_bytes(b"original")
    alias = work / "alias"
    alias.symlink_to(original)
    for mode in ("overwrite", "append"):
        with pytest.raises(OperationError, match="outside the allowed folders"):
            await ops.run("files.write", {"path": str(alias), "mode": mode, "data": "eA=="}, _quiet)
    set_allowed(ops.directory, [work, other])
    with pytest.raises(OperationError, match="outside the granted folder"):
        await ops.run("files.read", {"path": str(alias), "allowed_root": str(work)}, _quiet)
    assert original.read_bytes() == b"original"


async def test_files_round_trip_in_chunks(ops: Operations, tmp_path: Path) -> None:
    target = tmp_path / "work" / "notes" / "a.txt"
    data = base64.b64encode(b"hello world").decode()
    written = await ops.run("files.write", {"path": str(target), "data": data}, _quiet)
    assert written == {"path": str(target), "written": 11}
    with pytest.raises(OperationError):
        await ops.run("files.write", {"path": str(target), "data": data}, _quiet)
    chunk = await ops.run("files.read", {"path": str(target), "offset": 6, "length": 3}, _quiet)
    assert base64.b64decode(chunk["data"]) == b"wor" and chunk["eof"] is False  # type: ignore[index]
    listing = await ops.run("files.list", {"path": str(target.parent)}, _quiet)
    assert [e["name"] for e in listing["entries"]] == ["a.txt"]  # type: ignore[index]


async def test_commands_stream_lines_and_report_exit_codes(ops: Operations, tmp_path: Path) -> None:
    lines: list[tuple[str, str]] = []

    async def collect(level: str, message: str) -> None:
        lines.append((level, message))

    code = "import sys; print('one'); print('two'); print('bad', file=sys.stderr); sys.exit(3)"
    result = await ops.run(
        "shell.exec", {"argv": [sys.executable, "-c", code], "cwd": str(tmp_path / "work")}, collect
    )
    assert result["exit_code"] == 3 and result["timed_out"] is False  # type: ignore[index]
    assert ("info", "one") in lines and ("error", "bad") in lines
    assert "two" in result["stdout_tail"]  # type: ignore[index]
    with pytest.raises(OperationError):
        await ops.run("shell.exec", {"argv": ["true"], "cwd": str(tmp_path)}, collect)


async def test_timeouts_and_cancellation_stop_the_process(ops: Operations, tmp_path: Path) -> None:
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    cwd = str(tmp_path / "work")
    result = await ops.run("shell.exec", {"argv": sleeper, "cwd": cwd, "timeout_s": 0.3}, _quiet)
    assert result["timed_out"] is True  # type: ignore[index]
    task = asyncio.create_task(ops.run("shell.exec", {"argv": sleeper, "cwd": cwd}, _quiet))
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
