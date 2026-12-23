"""Start the newest installed client, and go back when an update does not work (m15 §4).

Updates never touch the environment this file was installed into. Each one is unpacked into
``<config>/client/<version>`` and put in front of it, so it works the same with pip, uv, a service
manager or Windows, where files in use cannot be replaced. ``mantle device run`` stays as a small
parent process: it starts the client, starts it again when an update is ready, and starts the
previous one when a new one exits or cannot connect before it has ever been online.

The parent may be much older than the client it runs. The exit codes, ``state.json`` and the
arguments below are the whole contract between them.
"""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from . import VERSION
from .quiet import NO_WINDOW, has_console, hide_own_console

RESTART, NOT_CONNECTED, BUSY = 75, 76, 77
STOP_S = 15
_VERSION = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}")
_CHILD = (
    "import sys; p = sys.argv.pop(1); p and sys.path.insert(0, p); "
    "from mantle_device.launcher import child; sys.exit(child(sys.argv[1:]))"
)


def parts(version: object) -> tuple[int, ...]:
    """Comparable, and empty for anything that is not a plain release number."""
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        return ()
    numbers = [int(n) for n in version.split(".")]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def config_directory(argv: list[str]) -> Path:
    for i, word in enumerate(argv):
        if word == "--config-dir" and i + 1 < len(argv):
            return Path(argv[i + 1]).expanduser()
        if word.startswith("--config-dir="):
            return Path(word.partition("=")[2]).expanduser()
        if word == "device":
            break
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "mantle"


class State:
    """What is installed next to the original client: ``active``, ``trial``, ``failed``, ``auto``."""

    def __init__(self, directory: Path) -> None:
        self.home = directory / "client"
        self.path = self.home / "state.json"

    def read(self) -> dict[str, Any]:
        try:
            value = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def write(self, **changes: object) -> None:
        """Change some fields; ``None`` removes one."""
        value = {k: v for k, v in {**self.read(), **changes}.items() if v is not None}
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=self.home, prefix=".state-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(value, out)
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def folder(self, version: str) -> Path:
        return self.home / version

    def chosen(self, base: str) -> tuple[str, str]:
        """(version, folder) to run; the folder is empty for the original client."""
        active = self.read().get("active")
        if parts(active) > parts(base) and (self.folder(active) / "mantle_device").is_dir():
            return active, str(self.folder(active))
        return base, ""

    def failure(self, version: str, reason: str) -> dict[str, object]:
        before = self.read().get("failed")
        same = isinstance(before, dict) and before.get("version") == version
        count = int(before.get("count", 0)) + 1 if same else 1
        return {"version": version, "reason": reason, "count": count, "at": int(time.time())}

    def go_back(self, version: str, reason: str) -> None:
        self.write(
            active=self.read().get("previous"),
            previous=None,
            trial=None,
            failed=self.failure(version, reason),
        )


def python_command(module: str) -> list[str]:
    """Run a module of this client in a new process, from the folder this one was loaded from."""
    root = str(Path(__file__).resolve().parent.parent)
    code = f"import sys; sys.path.insert(0, sys.argv.pop(1)); from {module} import main; main()"
    return [sys.executable, "-P", "-c", code, root]


def _command(folder: str, argv: list[str]) -> list[str]:
    return [sys.executable, "-P", "-c", _CHILD, folder, *argv]


def _leave_with_parent() -> None:
    """The parent holds the other end of our input: when it is gone, so are we."""
    channel = os.dup(0)
    silence = os.open(os.devnull, os.O_RDONLY)
    os.dup2(silence, 0)  # What we start must see an empty input, not the parent's channel.
    os.close(silence)

    def watch() -> None:
        with suppress(OSError):
            while os.read(channel, 64):
                pass
        if os.name != "nt":
            os.kill(os.getpid(), signal.SIGTERM)
        import _thread

        _thread.interrupt_main()
        time.sleep(STOP_S)
        os._exit(1)

    threading.Thread(target=watch, daemon=True).start()


def child(argv: list[str]) -> int:
    from .cli import main as command

    if _runs(argv):
        _leave_with_parent()
        hide_own_console()
    return command(argv)


def _runs(argv: list[str]) -> bool:
    words = argv[argv.index("device") + 1 :] if "device" in argv else []
    return words[:1] == ["run"] and not {"-h", "--help"} & set(words)


def _stop(process: "subprocess.Popen[bytes]") -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(STOP_S)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _wait(process: "subprocess.Popen[bytes]", parent: int | None) -> int | None:
    """The exit code, or ``None`` when the SSH session that started us has ended."""
    while True:
        try:
            return process.wait(2 if parent is not None else None)
        except subprocess.TimeoutExpired:
            if parent is not None and os.name != "nt" and os.getppid() != parent:
                return None


def supervise(argv: list[str]) -> int:
    state = State(config_directory(argv))
    parent = os.getppid() if any(word.startswith("--via-port") for word in argv) else None
    process: subprocess.Popen[bytes] | None = None
    # Without a console there is nowhere to print, and the client must not open a window for it.
    unseen: dict[str, Any] = (
        {}
        if has_console()
        else {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "creationflags": NO_WINDOW,
        }
    )

    def leave(*_: object) -> None:
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, leave)
    try:
        while True:
            version, folder = state.chosen(VERSION)
            process = subprocess.Popen(_command(folder, argv), stdin=subprocess.PIPE, **unseen)
            code = _wait(process, parent)
            if code is None:
                return 0
            if code == RESTART:
                continue
            if code == BUSY:
                return 1
            if code and folder and state.read().get("trial") == version:
                state.go_back(version, "not_connected" if code == NOT_CONNECTED else "crashed")
                print(f"mantle device: {version} did not work, going back", file=sys.stderr)
                continue
            return code
    except KeyboardInterrupt:
        return 130
    finally:
        if process is not None:
            _stop(process)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if _runs(argv):
        return supervise(argv)
    _, folder = State(config_directory(argv)).chosen(VERSION)
    if folder:
        try:
            return subprocess.call(_command(folder, argv))
        except KeyboardInterrupt:
            return 130
    from .cli import main as command

    return command(argv)
