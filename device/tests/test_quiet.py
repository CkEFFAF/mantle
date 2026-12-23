"""Nothing the client starts may put a console window on a Windows screen."""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import mantle_device
import pytest
from mantle_device import launcher, quiet

SOURCE = Path(mantle_device.__file__).parent
STARTS = {"create_subprocess_exec", "create_subprocess_shell", "run", "Popen"}
windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


def test_every_program_is_started_without_a_window() -> None:
    missing = []
    for path in SOURCE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            owner = ast.unparse(node.func.value)
            if node.func.attr not in STARTS or owner not in ("asyncio", "subprocess"):
                continue
            if owner == "asyncio" and node.func.attr == "run":
                continue
            names = {word.arg for word in node.keywords}
            posix = names & {"pass_fds"} or path.name == "remote_terminal.py"
            supervisor = path.name == "launcher.py"  # Decides by whether anybody is watching.
            if "creationflags" not in names and not posix and not supervisor:
                missing.append(f"{path.name}:{node.lineno}")
    assert missing == []


def test_the_client_runs_unseen_only_without_a_console(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[dict[str, object]] = []

    class Ended:
        def __init__(self, _argv: list[str], **options: object) -> None:
            started.append(options)

        def wait(self, _timeout: float | None = None) -> int:
            return 0

        def poll(self) -> int:
            return 0

    monkeypatch.setattr(launcher.subprocess, "Popen", Ended)
    for seen, log in ((True, sys.stderr), (False, sys.stderr), (False, None)):
        monkeypatch.setattr(launcher, "has_console", lambda seen=seen: seen)
        with monkeypatch.context() as patch:
            patch.setattr(sys, "stderr", log)
            assert launcher.supervise(["device", "run"]) == 0
    assert started[0] == {"stdin": subprocess.PIPE}
    # A service without a console may still write to a log.
    assert started[1] == {"stdin": subprocess.PIPE, "creationflags": quiet.NO_WINDOW}
    assert started[2]["stdout"] == started[2]["stderr"] == subprocess.DEVNULL


SHOWN = (
    "import ctypes; k = ctypes.windll.kernel32; k.GetConsoleWindow.restype = ctypes.c_void_p; "
    "h = k.GetConsoleWindow(); u = ctypes.windll.user32; "
    "u.IsWindowVisible.argtypes = [ctypes.c_void_p]; shown = bool(h and u.IsWindowVisible(h)); "
)


@windows
def test_a_program_started_without_a_console_shows_no_window(tmp_path: Path) -> None:
    out = tmp_path / "seen.json"
    inner = SHOWN + "print(shown)"
    outer = (
        "import json, subprocess, sys; from mantle_device.quiet import NO_WINDOW, has_console; "
        f"r = subprocess.run([sys.executable, '-c', {inner!r}], capture_output=True, text=True, "
        "creationflags=NO_WINDOW); "
        f"open({str(out)!r}, 'w').write(json.dumps([has_console(), r.stdout.strip()]))"
    )
    # The python.exe of a virtual environment starts the real one, which would get a new console.
    python = getattr(sys, "_base_executable", sys.executable)
    subprocess.run(
        [python, "-c", outer],
        env={**os.environ, "PYTHONPATH": str(SOURCE.parent)},
        creationflags=subprocess.DETACHED_PROCESS,  # type: ignore[attr-defined]
        timeout=60,
        check=True,
    )
    assert json.loads(out.read_text()) == [False, "False"]


@windows
def test_the_clients_own_window_is_hidden(tmp_path: Path) -> None:
    out = tmp_path / "hidden.json"
    code = (
        "import json; from mantle_device.quiet import hide_own_console; done = hide_own_console(); "
        + SHOWN
        + f"open({str(out)!r}, 'w').write(json.dumps([done, shown]))"
    )
    subprocess.run(
        [sys.executable, "-c", code],
        creationflags=subprocess.CREATE_NEW_CONSOLE,  # type: ignore[attr-defined]
        timeout=60,
        check=True,
    )
    assert json.loads(out.read_text()) == [True, False]
