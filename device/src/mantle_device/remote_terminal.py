"""A login shell behind a pseudo terminal: ``openpty`` on POSIX, ConPTY on Windows."""

import asyncio
import base64
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, Protocol

from .files import allowed_roots
from .remote import clean_environment, number, refuse

HELD = 256 * 1024
"""Output waiting to be fetched. The shell pauses once this much is unread."""
CHUNK = 64 * 1024
MAX_TYPED = 256 * 1024
# The new session takes the terminal as its own before the shell starts: job control needs that.
_ENTER = (
    "import fcntl,os,sys,termios\n"
    "fcntl.ioctl(0,termios.TIOCSCTTY,0)\n"
    "os.execv(sys.argv[1],sys.argv[2:])"
)


def obstacle() -> str | None:
    if sys.platform != "win32":
        return None
    import ctypes

    return None if hasattr(ctypes.windll.kernel32, "CreatePseudoConsole") else "missing"


class _Pty(Protocol):
    def read(self) -> bytes:
        """Block for output; empty once the shell is gone."""

    def write(self, data: bytes) -> None: ...

    def resize(self, cols: int, rows: int) -> None: ...

    def close(self) -> None: ...


def _session(leader: int) -> list[int]:
    import psutil

    found = []
    for pid in psutil.pids():
        with suppress(ProcessLookupError, PermissionError):
            if pid != leader and os.getsid(pid) == leader:
                found.append(pid)
    return [*found, leader]


class _Posix:
    def __init__(self, folder: Path, cols: int, rows: int) -> None:
        import pty
        import pwd

        try:
            shell = pwd.getpwuid(os.getuid()).pw_shell
        except KeyError:
            shell = ""
        if not shell or not os.access(shell, os.X_OK):
            shell = "/bin/sh"
        self.master, slave = pty.openpty()
        self.resize(cols, rows)
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-ISc", _ENTER, shell, "-" + os.path.basename(shell)],
                stdin=slave,
                stdout=slave,
                stderr=slave,
                cwd=folder,
                env={**clean_environment(), "TERM": "xterm-256color", "COLORTERM": "truecolor"},
                start_new_session=True,
            )
        except BaseException:
            os.close(self.master)
            raise
        finally:
            os.close(slave)
        self._closing = threading.Lock()
        self._closed = False

    def read(self) -> bytes:
        import select

        while not self._closed:
            if select.select([self.master], [], [], 0.3)[0]:
                try:
                    return os.read(self.master, CHUNK)
                except OSError:
                    return b""
            if self.process.poll() is not None:
                return b""  # Something it left behind may still hold the terminal.
        return b""

    def write(self, data: bytes) -> None:
        import select

        until = time.monotonic() + 5
        while data and time.monotonic() < until and not self._closed:
            if select.select([], [self.master], [], 0.5)[1]:
                data = data[os.write(self.master, data[:1024]) :]

    def resize(self, cols: int, rows: int) -> None:
        import fcntl
        import struct
        import termios

        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def close(self) -> None:
        with self._closing:
            if self._closed:
                return
            self._closed = True
        # Like a closed ssh window: every command of this terminal hears about it, background
        # ones too, and what was started with nohup goes on.
        for pid in _session(self.process.pid):
            with suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGHUP)
        try:
            self.process.wait(1.5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        time.sleep(0.35)  # The reader looks at the descriptor for at most this long.
        os.close(self.master)


class Terminal:
    def __init__(self, pty: _Pty) -> None:
        self.ended: str | None = None
        self._pty = pty
        self._loop = asyncio.get_running_loop()
        self._data = bytearray()
        self._room = threading.Condition()
        self._news = asyncio.Event()
        self._closed = False
        threading.Thread(target=self._pump, name="mantle-terminal", daemon=True).start()

    def _tell(self, act: Callable[[], None]) -> None:
        with suppress(RuntimeError):  # The client is shutting down.
            self._loop.call_soon_threadsafe(act)

    def _pump(self) -> None:
        while True:
            try:
                data = self._pty.read()
            except (OSError, ValueError):
                data = b""
            if not data:
                break
            with self._room:
                self._data += data
                self._tell(self._news.set)
                self._room.wait_for(lambda: len(self._data) < HELD or self._closed)

        def over() -> None:
            self.ended = "exited"
            self._news.set()

        self._tell(over)

    async def next(self) -> list[dict[str, Any]]:
        await self._news.wait()
        with self._room:
            data = bytes(self._data[:HELD])
            del self._data[:HELD]
            if not self._data and self.ended is None:
                self._news.clear()
            self._room.notify_all()
        return [{"t": "data", "d": base64.b64encode(data).decode("ascii")}] if data else []

    async def handle(self, item: dict[str, Any]) -> None:
        if item.get("t") == "size":
            cols, rows = number(item.get("cols"), 2, 500), number(item.get("rows"), 1, 300)
            if not self._closed and self.ended is None:
                self._pty.resize(cols, rows)
        elif item.get("t") == "data" and isinstance(typed := item.get("d"), str):
            if len(typed) > MAX_TYPED:
                raise refuse("Too much input at once")
            if not self._closed and self.ended is None:
                await asyncio.to_thread(self._pty.write, typed.encode("utf-8", "replace"))
        else:
            raise refuse("Invalid terminal input")

    async def close(self) -> None:
        self._closed = True
        self.ended = self.ended or "closed"
        self._news.set()
        with self._room:
            self._room.notify_all()
        await asyncio.to_thread(self._pty.close)


def _folder(directory: Path) -> Path:
    home, roots = Path.home(), allowed_roots(directory)
    if any(home.is_relative_to(root) for root in roots) and home.is_dir():
        return home
    return next((root for root in roots if root.is_dir()), Path(home.anchor))


async def open_terminal(directory: Path, args: dict[str, Any]) -> Terminal:
    cols, rows = number(args.get("cols", 80), 2, 500), number(args.get("rows", 24), 1, 300)
    folder = await asyncio.to_thread(_folder, directory)
    make: Callable[[Path, int, int], _Pty] = _Posix
    if sys.platform == "win32":
        from .remote_windows import ConPty

        make = ConPty
    try:
        return Terminal(await asyncio.to_thread(make, folder, cols, rows))
    except OSError:
        raise refuse("The shell did not start", "service_unavailable") from None
