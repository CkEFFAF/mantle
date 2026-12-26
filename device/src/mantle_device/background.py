"""Commands that go on after the call that started them, and after this client (0011 §4.6).

Each has a folder of its own with the command, its log and, once it is over, how it ended. A small
parent process holds a lock while the command runs, so any later client can tell whether it still
does, on every system and without trusting a process number. The gateway waits for ends with one
long call and confirms what it has saved; until then a result stays here.
"""

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from . import admin
from .errors import OperationError
from .quiet import NO_WINDOW
from .status import gpus_of

type Emit = Callable[[str, str], Awaitable[None]]

LOG_TAIL = 16_000
MAX_RUNNING = 32
WAIT_S = 300.0
LOOK_S = 1.0
KEEP_S = 14 * 86400
SETTLE_S = 20.0
RECORDS = "run.jsonl"
"""What the experiment SDK writes in a command Mantle started for an experiment (0023 §5)."""
MAX_PART = 512 * 1024
HELD_TAIL = 16 * 1024
MAX_LINE = 4000
MAX_CONTEXT = 400_000
MAX_GRACE_S = 600.0
_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")

# Runs on its own: the client's code may be replaced while it works.
_PARENT = r"""
import json, os, subprocess, sys, time
folder = sys.argv[1]
at = lambda name: os.path.join(folder, name)
held = open(at("alive"), "r+b")
if os.name == "nt":
    import msvcrt
    msvcrt.locking(held.fileno(), msvcrt.LK_LOCK, 1)
else:
    import fcntl
    fcntl.flock(held, fcntl.LOCK_EX)
with open(at("spec.json"), encoding="utf-8") as f:
    spec = json.load(f)
code, begun = 127, time.time()
def ended(code, **more):
    with open(at("done.tmp"), "w", encoding="utf-8") as f:
        now = time.time()
        json.dump({"exit_code": code, "ended_at": now, "duration_s": now - begun, **more}, f)
    os.replace(at("done.tmp"), at("done.json"))
def too_long():
    ended(-9, timed_out=True)
    if os.name == "nt":
        kill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        subprocess.call([kill, "/PID", str(os.getpid()), "/T", "/F"], creationflags=spec["flags"])
    else:
        os.killpg(0, 9)
if spec.get("limit_s"):
    import threading
    limit = threading.Timer(spec["limit_s"], too_long)
    limit.daemon = True
    limit.start()
with open(at("log"), "ab", 0) as log, open(at("err" if spec.get("split") else "log"), "ab", 0) as err:
    with open(at("pid"), "w") as f:
        f.write(str(os.getpid()))
    print("started", flush=True)
    os.close(1)
    os.open(os.devnull, os.O_WRONLY)
    try:
        code = subprocess.call(
            spec["run"], shell=isinstance(spec["run"], str), cwd=spec["cwd"],
            stdin=subprocess.DEVNULL, stdout=log, stderr=err,
            creationflags=spec["flags"],
        )
    except OSError as error:
        err.write(("Mantle could not start this command: %s\n" % error).encode())
if spec.get("limit_s"):
    limit.cancel()
ended(code)
"""


def _refuse(message: str, code: str = "validation_failed") -> OperationError:
    return OperationError(code, message)


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _alive(folder: Path) -> bool:
    """Whether the parent process still holds its lock."""
    try:
        with (folder / "alive").open("r+b") as held:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
                msvcrt.locking(held.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def _tail(path: Path, size: int = LOG_TAIL) -> str:
    try:
        with path.open("rb") as log:
            end = log.seek(0, os.SEEK_END)
            log.seek(max(0, end - size))
            return log.read(size).decode("utf-8", "replace").replace("\x00", "\ufffd")
    except OSError:
        return ""


def _said(folder: Path, size: int = LOG_TAIL) -> str:
    """The end of the log, and of what went to the error output when that is kept apart."""
    log, err = _tail(folder / "log", size), _tail(folder / "err", size)
    return f"{log}\n--- stderr\n{err}" if err else log


def _hidden(folder: Path) -> bool:
    """A call still waits for it, or has only just said that it goes on by itself: the gateway
    does not know it yet and would drop what it hears about it."""
    if not (folder / "held").exists():
        return False
    try:
        return time.time() - (folder / "handed").stat().st_mtime < SETTLE_S
    except OSError:
        return True


class Background:
    def __init__(self, directory: Path) -> None:
        self._home = directory / "background"

    def _folder(self, raw: object) -> Path:
        if not isinstance(raw, str) or not _ID.fullmatch(raw):
            raise _refuse("Unknown background command")
        return self._home / raw

    def _known(self) -> list[Path]:
        with suppress(OSError):
            return [f for f in self._home.iterdir() if _ID.fullmatch(f.name) and f.is_dir()]
        return []

    def _state(self, folder: Path) -> dict[str, Any]:
        """``running``, ``ended`` or, when it went away without a word, ``lost``."""
        found: dict[str, Any] = {"id": folder.name}
        # The parent writes the result before it lets go of the lock, so look in this order.
        alive = _alive(folder)
        done = _read(folder / "done.json")
        if done:
            found |= {"state": "ended", **done}
        elif alive:
            return found | {"state": "running"}
        else:
            found |= {"state": "lost", "ended_at": time.time()}
        if (folder / "stop").exists():
            found["stopped"] = True
        return found

    async def run(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        if op == "background.wait":
            return await self._wait(args)
        if op == "background.look":
            folder = self._folder(args.get("id"))
            return await asyncio.to_thread(self._look, folder, args.get("gpus") is True)
        if op == "background.records":
            return await asyncio.to_thread(
                self._records, self._folder(args.get("id")), args.get("offset", 0)
            )
        if op == "background.stop":
            folder, grace = self._folder(args.get("id")), args.get("grace_s")
            if isinstance(grace, (int, float)) and grace > 0:
                asked = await asyncio.to_thread(
                    self._ask_to_stop, folder, float(grace), str(args.get("reason") or "")
                )
                if asked is not None:
                    return asked
            return await asyncio.to_thread(self._stop, folder)
        if op == "background.forget":
            ids = args.get("ids")
            if not isinstance(ids, list) or len(ids) > 1000:
                raise _refuse("Name the background commands to forget")
            await asyncio.to_thread(self._forget, [self._folder(key) for key in ids])
            return {}
        raise OperationError("not_found", f"This device does not offer {op}")

    def experiment(self, key: object, told: object) -> dict[str, str]:
        """What the SDK needs in the experiment ``told`` describes: no address and no token."""
        if not isinstance(told, dict):
            raise _refuse("Describe the run this command belongs to")
        found = {
            "MANTLE_RUN_FILE": str(self._folder(key) / RECORDS),
            "MANTLE_RUN_ID": str(told.get("run_id")),
        }
        if not _ID.fullmatch(found["MANTLE_RUN_ID"]):
            raise _refuse("Unknown run")
        for name in ("scope", "variant"):
            if isinstance(value := told.get(name), str) and value.isprintable():
                found["MANTLE_" + name.upper()] = value[:1024]
        return found

    async def start(
        self,
        key: object,
        run: list[str] | str,
        cwd: Path,
        env: dict[str, str],
        context: object = None,
        kit: Path | None = None,
    ) -> dict[str, Any]:
        """``context`` is what the server tells the SDK in ``kit``; ``None`` for other commands."""
        folder = self._folder(key)
        return await asyncio.to_thread(self._start, folder, run, cwd, env, context, kit)

    def _start(
        self,
        folder: Path,
        run: list[str] | str,
        cwd: Path,
        env: dict[str, str],
        context: object = None,
        kit: Path | None = None,
        limit_s: float | None = None,
    ) -> dict[str, Any]:
        """``limit_s``: a call waits for it. The command ends then even if this client is gone."""
        if sum(_alive(known) for known in self._known()) >= MAX_RUNNING:
            raise _refuse(f"{MAX_RUNNING} commands already run in the background", "state_conflict")
        self._prune()
        self._home.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            folder.mkdir(mode=0o700)
        except FileExistsError:
            raise _refuse("This command was already started", "state_conflict") from None
        try:
            spec: dict[str, Any] = {"run": run, "cwd": str(cwd), "flags": NO_WINDOW}
            if limit_s is not None:
                spec |= {"limit_s": limit_s, "split": True}
            (folder / "spec.json").write_text(json.dumps(spec), "utf-8")
            files = [("alive", b"0"), ("log", b"")]
            if limit_s is not None:
                files += [("err", b""), ("held", b"")]
            if isinstance(context, dict):
                said = json.dumps(context).encode()
                if len(said) > MAX_CONTEXT:
                    raise _refuse("Too much context for this run")
                files += [("run-context.json", said), (RECORDS, b"")]
                if kit is not None:
                    # A copy: this client may be replaced while the training works with it.
                    shutil.copytree(
                        kit / "mantle_sdk",
                        folder / "sdk/mantle_sdk",
                        ignore=shutil.ignore_patterns("__pycache__"),
                    )
                    rest = env.get("PYTHONPATH")
                    env = {
                        **env,
                        "PYTHONPATH": os.pathsep.join(p for p in (rest, str(folder / "sdk")) if p),
                    }
            for name, content in files:
                descriptor = os.open(folder / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(descriptor, "wb") as file:
                    file.write(content)
            flags = NO_WINDOW
            if sys.platform == "win32":
                flags |= subprocess.CREATE_NEW_PROCESS_GROUP
            process = subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", _PARENT, str(folder)],
                cwd=tempfile.gettempdir(),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=sys.platform != "win32",
                creationflags=flags,
            )
            assert process.stdout is not None
            with process.stdout:
                if process.stdout.readline().strip() != b"started":
                    process.kill()
                    process.wait()
                    raise _refuse("The command could not be started", "internal_error")
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        # Nothing else collects it while this client lives.
        _threaded_wait(process)
        return {"id": folder.name, "log": str(folder / "log")}

    async def hold(
        self,
        key: object,
        run: list[str] | str,
        cwd: Path,
        env: dict[str, str],
        emit: Emit,
        patience: float,
        limit: float,
    ) -> dict[str, Any] | None:
        """Wait ``patience`` seconds for a command. What takes longer goes on by itself, up to the
        same ``limit``. ``None``: it was not started here."""
        folder = self._folder(key)
        try:
            await asyncio.to_thread(self._start, folder, run, cwd, env, None, None, limit)
        except OperationError:
            return None
        begun, pause = time.monotonic(), 0.01
        streams = (_Lines(folder / "log", "info", emit), _Lines(folder / "err", "error", emit))
        try:
            while True:
                state = await asyncio.to_thread(self._state, folder)
                for stream in streams:
                    await stream.read(last=state["state"] != "running")
                lasted = time.monotonic() - begun
                if state["state"] != "running" or lasted >= patience:
                    break
                await asyncio.sleep(min(pause, patience - lasted))
                pause = min(pause * 1.5, 0.5)
        except BaseException:
            await asyncio.shield(asyncio.to_thread(self._drop, folder))
            raise
        found = {
            "duration_s": round(state.get("duration_s", lasted), 3),
            "stdout_tail": _tail(folder / "log", HELD_TAIL),
            "stderr_tail": _tail(folder / "err", HELD_TAIL),
        }
        if state["state"] == "running":
            (folder / "handed").touch()
            return {**found, "background": True, "id": folder.name}
        await asyncio.to_thread(shutil.rmtree, folder, True)
        return {
            **found,
            "exit_code": state.get("exit_code", -9),
            "timed_out": state.get("timed_out") is True,
        }

    def _drop(self, folder: Path) -> None:
        self._stop(folder)
        shutil.rmtree(folder, ignore_errors=True)

    async def _wait(self, args: dict[str, Any]) -> dict[str, Any]:
        """Answer as soon as something is over. Says too what runs, to find what got lost."""
        limit = min(float(args.get("timeout_s", WAIT_S)), WAIT_S)
        deadline = time.monotonic() + limit
        while True:
            states = await asyncio.to_thread(
                lambda: [
                    self._state(f)
                    for f in self._known()
                    if not (f / "seen").exists() and not _hidden(f) and not self._out_of_grace(f)
                ]
            )
            over = [state for state in states if state["state"] != "running"]
            if over or time.monotonic() >= deadline:
                for state in over:
                    folder = self._home / state["id"]
                    state["log_tail"] = await asyncio.to_thread(_said, folder, 4000)
                over = over[:20]
                return {
                    "over": over,
                    "running": [s["id"] for s in states if s["state"] == "running"],
                }
            await asyncio.sleep(min(LOOK_S, max(0.0, deadline - time.monotonic())))

    def _look(self, folder: Path, gpus: bool = False) -> dict[str, Any]:
        if not folder.is_dir():
            raise OperationError("not_found", "This background command is no longer known here")
        found = {**self._state(folder), "log_tail": _said(folder)}
        if gpus and found["state"] == "running":
            # The lock is held, so the number still belongs to the parent of this command.
            with suppress(OSError, ValueError):
                found["gpus"] = gpus_of(int((folder / "pid").read_text()))
        return found

    def _records(self, folder: Path, offset: object) -> dict[str, Any]:
        """The next whole lines the SDK wrote, from ``offset``."""
        if type(offset) is not int or offset < 0:
            raise _refuse("Give an offset")
        if not folder.is_dir():
            raise OperationError("not_found", "This background command is no longer known here")
        try:
            with (folder / RECORDS).open("rb") as file:
                size = file.seek(0, os.SEEK_END)
                file.seek(min(offset, size))
                part = file.read(MAX_PART)
        except FileNotFoundError:
            return {"text": "", "next": 0, "more": False}
        whole = part[: part.rfind(b"\n") + 1]
        if not whole and len(part) == MAX_PART:
            whole = part  # No record is this long: go on after it.
        after = min(offset, size) + len(whole)
        return {
            "text": whole.decode("utf-8", "replace"),
            "next": after,
            "more": bool(whole) and after < size,
        }

    def _ask_to_stop(self, folder: Path, grace: float, reason: str) -> dict[str, Any] | None:
        """Let a script that uses the SDK save its state first. ``None``: it does not use it."""
        try:
            listens = (folder / RECORDS).stat().st_size > 0
        except OSError:
            listens = False
        if not listens or not _alive(folder) or (folder / "done.json").exists():
            return None
        until = time.time() + min(grace, MAX_GRACE_S)
        said = {"reason": reason[:300], "until": until}
        waiting = folder / "run-stop.tmp"
        waiting.write_text(json.dumps(said), "utf-8")
        os.replace(waiting, folder / "run-stop.json")
        (folder / "stop").touch()
        return {**self._state(folder), "stopping_until": until}

    def _out_of_grace(self, folder: Path) -> bool:
        """End what was asked to stop and did not. ``True`` while that is under way."""
        until = _read(folder / "run-stop.json").get("until")
        if not isinstance(until, (int, float)) or time.time() < until or not _alive(folder):
            return False
        if (folder / "done.json").exists():
            return False
        self._stop(folder)
        return _alive(folder)

    def _stop(self, folder: Path) -> dict[str, Any]:
        if not folder.is_dir():
            raise OperationError("not_found", "This background command is no longer known here")
        if _alive(folder) and not (folder / "done.json").exists():
            (folder / "stop").touch()
            # The lock is held, so the number still belongs to the parent of this command.
            pid = int((folder / "pid").read_text())
            _kill(pid)
            for _ in range(50):
                if not _alive(folder):
                    break
                time.sleep(0.1)
        return self._state(folder)

    def _forget(self, folders: list[Path]) -> None:
        """The gateway has the result. The log stays for a while, for whoever wants all of it."""
        for folder in folders:
            # The result is there a moment before the parent is gone.
            if folder.is_dir() and ((folder / "done.json").exists() or not _alive(folder)):
                (folder / "seen").touch()

    def _prune(self) -> None:
        for folder in self._known():
            with suppress(OSError):
                # Nobody asks for a held command that its client did not live to answer for.
                left = (folder / "held").exists() and not (folder / "handed").exists()
                if left and _alive(folder):
                    continue
                if time.time() - (folder / ("held" if left else "seen")).stat().st_mtime > KEEP_S:
                    shutil.rmtree(folder, ignore_errors=True)


class _Lines:
    """Hands on the whole lines a file got since the last look, each cut to a bound."""

    def __init__(self, path: Path, level: str, emit: Emit) -> None:
        self._path, self._level, self._emit = path, level, emit
        self._at, self._rest = 0, b""

    async def read(self, *, last: bool) -> None:
        while True:
            with self._path.open("rb") as file:
                file.seek(self._at)
                part = file.read(MAX_PART)
            self._at += len(part)
            *lines, self._rest = (self._rest + part).replace(b"\r", b"\n").split(b"\n")
            self._rest = self._rest[: 4 * MAX_LINE]
            if last and len(part) < MAX_PART and self._rest:
                lines, self._rest = [*lines, self._rest], b""
            for line in lines:
                if text := line[: 4 * MAX_LINE].decode("utf-8", "replace")[:MAX_LINE]:
                    await self._emit(self._level, text)
            if len(part) < MAX_PART:
                return


def _kill(pid: int) -> None:
    if sys.platform == "win32":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/taskkill.exe"
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                [str(taskkill), "/PID", str(pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
                creationflags=NO_WINDOW,
            )
        return
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, 9)
    with suppress(OSError, subprocess.SubprocessError):
        admin.stop_rest(pid)


def _threaded_wait(process: "subprocess.Popen[bytes]") -> None:
    threading.Thread(target=process.wait, daemon=True).start()
