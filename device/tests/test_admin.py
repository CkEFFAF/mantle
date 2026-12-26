"""Administrator rights: used only when allowed, and out of reach otherwise."""

import subprocess
import sys
from pathlib import Path

import pytest
from mantle_device import admin
from mantle_device.files import set_allowed
from mantle_device.operations import OperationError, Operations

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
_FLAG = "grep NoNewPrivs /proc/self/status"


@pytest.fixture
def ops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Operations:
    config, work, tools = (tmp_path / name for name in ("config", "work", "bin"))
    for folder in (config, work, tools):
        folder.mkdir()
    set_allowed(config, [work])
    # A stand-in for sudo that says how it was called and runs the rest.
    fake = tools / "sudo"
    fake.write_text(
        '#!/bin/sh\nprintf "%s " "$@" >> "$0.log"; echo >> "$0.log"\nwhile [ "${1#-}" != "$1" ]; do shift; done\nexec "$@"\n'
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    monkeypatch.setattr(admin, "_seen", None)
    monkeypatch.setattr(admin.os, "geteuid", lambda: 1000)
    return Operations(config)


async def _quiet(level: str, message: str) -> None:
    return None


async def _run(ops: Operations, tmp_path: Path, **args: object) -> str:
    request = {"cwd": str(tmp_path / "work"), "allowed_root": str(tmp_path / "work"), **args}
    result = await ops.run("shell.exec", request, _quiet)
    assert isinstance(result, dict) and result["exit_code"] == 0, result
    return str(result["stdout_tail"])


async def test_an_ordinary_command_cannot_gain_rights(ops: Operations, tmp_path: Path) -> None:
    assert (await _run(ops, tmp_path, command=_FLAG)).split() == ["NoNewPrivs:", "1"]
    assert (await _run(ops, tmp_path, argv=["/bin/sh", "-c", _FLAG])).split()[-1] == "1"


async def test_without_setpriv_the_hold_is_the_same(
    ops: Operations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = admin.shutil.which
    monkeypatch.setattr(admin.shutil, "which", lambda n: None if n == "setpriv" else found(n))
    assert admin.without(["true"])[0] == sys.executable
    assert (await _run(ops, tmp_path, command=_FLAG)).split()[-1] == "1"


async def test_an_allowed_command_runs_whole_through_sudo(ops: Operations, tmp_path: Path) -> None:
    assert await _run(ops, tmp_path, command="echo a && echo b", admin=True) == "a\nb\n"
    calls = (tmp_path / "bin/sudo.log").read_text().splitlines()
    assert calls[-1] == "-n -H -- /bin/sh -c echo a && echo b "


async def test_a_device_that_cannot_says_so_and_holds_nothing(
    ops: Operations, tmp_path: Path
) -> None:
    (tmp_path / "bin/sudo").write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(OperationError) as refused:
        await _run(ops, tmp_path, command="id", admin=True)
    assert refused.value.code == "forbidden"
    assert admin.held() == "none" and admin.without(["id"]) == ["id"]
    info = await ops.run("system.info", {}, _quiet)
    assert isinstance(info, dict) and info["admin"] == "none"


def test_a_client_that_is_root_needs_no_sudo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admin.os, "geteuid", lambda: 0)
    assert admin.held() == "root"
    assert admin.as_root(["id"]) == admin.without(["id"]) == ["id"]


def test_what_root_started_is_stopped_through_sudo(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(admin.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(subprocess, "run", lambda argv, **_: seen.append(argv))
    admin.kill_session(4321)
    assert seen[0][1:4] == ["-n", "-H", "--"] and seen[0][-1] == "4321"


def test_only_what_is_left_of_a_session_is_stopped_as_root(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[int] = []
    monkeypatch.setattr(admin, "held", lambda **_: "sudo")
    monkeypatch.setattr(admin, "kill_session", stopped.append)
    process = subprocess.Popen(["/bin/sh", "-c", "sleep 30"], start_new_session=True)
    try:
        admin.stop_rest(process.pid)
        assert stopped == [process.pid]
    finally:
        admin.os.killpg(process.pid, 9)
        process.wait()
    admin.stop_rest(process.pid)
    assert stopped == [process.pid]
