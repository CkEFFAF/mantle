"""Supervise a training command (m32 §4.15.3): start, exit code and signal, OOM, stalls.

    MANTLE_SCOPE=user:…/project:x python -m mantle_sdk run -- python train.py --cfg a.yaml

Works without the SDK inside the script. Only reports; never kills the process. The command line,
environment and working directory are never sent. stderr is passed through locally, with only
fixed diagnostic phrases sent to the server on failure.
"""

from __future__ import annotations

import collections
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from ._research import Events, diagnostic

TAIL_LINES = 200
STALL_MINUTES = 30.0


def _signal_name(code: int) -> str | None:
    if code >= 0:
        return None
    try:
        return signal.Signals(-code).name
    except ValueError:
        return f"SIG{-code}"


_FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+), in (\S+)')
_EXC = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Interrupt|Exit))(?::|$)")


def traceback_info(lines: list[str]) -> dict[str, Any]:
    """Exception type and the two innermost user frames (file base name and function only)."""
    frames: list[tuple[str, str, str]] = []
    exc = None
    for line in lines:
        m = _FRAME.match(line)
        if m:
            frames.append((m.group(1), m.group(2), m.group(3)))
            continue
        e = _EXC.match(line.strip())
        if e and frames:
            exc = e.group(1)
    if exc is None:  # a bare "SomethingError: message" line without a traceback
        last = next((ln.strip() for ln in reversed(lines) if ln.strip()), "")
        e = _EXC.match(last)
        if e and all(part.isidentifier() for part in e.group(1).split(".")):
            exc = e.group(1)
    user = [
        f
        for f in frames
        if "site-packages" not in f[0] and "/lib/python" not in f[0] and not f[0].startswith("<")
    ]
    pick = user or frames
    out: dict[str, Any] = {}
    if exc:
        out["exc_type"] = exc[:120]
    if pick:
        out["frames"] = [f"{os.path.basename(f[0])}:{f[2]}" for f in pick[-2:]]
        out["where"] = f"{os.path.basename(pick[-1][0])}:{pick[-1][1]}"
    return out


def _descendants(pid: int) -> set[int]:
    """The process and its children (Linux /proc); just the process elsewhere."""
    pids = {pid}
    try:
        parents: dict[int, int] = {}
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                try:
                    with open(f"/proc/{entry}/stat") as fh:
                        parents[int(entry)] = int(fh.read().rsplit(")", 1)[1].split()[1])
                except (OSError, ValueError, IndexError):
                    continue
        grew = True
        while grew:
            grew = False
            for child, parent in parents.items():
                if parent in pids and child not in pids:
                    pids.add(child)
                    grew = True
    except OSError:
        pass
    return pids


def gpu_busy(pid: int) -> bool | None:
    """True if any GPU used by the process tree is above 5 % utilisation; None if unknown."""
    try:
        apps = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,gpu_uuid", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )  # noqa: S603, S607
        gpus = subprocess.run(
            ["nvidia-smi", "--query-gpu=uuid,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )  # noqa: S603, S607
    except (OSError, subprocess.SubprocessError):
        return None
    tree = _descendants(pid)
    mine = {
        parts[1].strip()
        for parts in (line.split(",") for line in apps.stdout.splitlines())
        if len(parts) == 2 and parts[0].strip().isdigit() and int(parts[0]) in tree
    }
    if not mine:
        return None
    util = {
        parts[0].strip(): parts[1].strip()
        for parts in (line.split(",") for line in gpus.stdout.splitlines())
        if len(parts) == 2
    }
    # MIG, WDDM and some older drivers return N/A for utilisation.
    # Missing samples must not unwind supervision while the child is alive.
    known = [
        int(util[u])
        for u in mine
        if u in util and util[u].isascii() and util[u].isdecimal() and len(util[u]) <= 3
    ]
    if any(5 <= value <= 100 for value in known):
        return True
    return False if len(known) == len(mine) and all(value < 5 for value in known) else None


_EPOCH = re.compile(
    r"(?<!best )(?<!best_)(?<!best-)(?<![A-Za-z0-9_])ep(?:och)?\s*[:=#]?\s*[\[(]?\s*"
    r"(\d{1,6})(?![\d.]*\d)(?:\s*(?:/|of)\s*(\d{1,6}))?",
    re.IGNORECASE,
)


class EpochLines:
    """Tells Mantle which epoch a script prints, for one that does not use the SDK. Two numbers
    and nothing else of the output, at most every half minute."""

    def __init__(self, send: Any, run_id: str, clock: Callable[[], float] = time.monotonic) -> None:
        self._send, self._path, self._clock = send, f"/v1/experiments/{run_id}", clock
        self._told: tuple[int, int | None] | None = None
        self._next = 0.0

    def line(self, text: str) -> None:
        found = _EPOCH.search(text[:2000])
        if found is None:
            return
        done, total = int(found[1]), int(found[2]) if found[2] else None
        said = (done, total if total and total >= done else None)
        now = self._clock()
        if said == self._told or now < self._next:
            return
        self._told, self._next = said, now + 30
        progress = {"done": said[0], "total": said[1], "unit": "epoch"}
        # The network must not hold up the output of the script.
        threading.Thread(target=self._tell, args=(progress,), daemon=True).start()

    def _tell(self, progress: dict[str, Any]) -> None:
        try:
            self._send("PATCH", self._path, {"summary": {"_log_progress": progress}})
        except Exception:  # noqa: BLE001 - only a display depends on it
            pass


def watching(send: Any, run_id: str | None, capture: Any) -> Callable[[str], None] | None:
    """What reads along with the output of a run."""
    hooks = [EpochLines(send, run_id).line] if run_id else []
    if capture is not None:
        hooks.append(capture.line)

    def line(text: str) -> None:
        for hook in hooks:
            hook(text)

    return line if hooks else None


def supervise(
    command: list[str],
    events: Events,
    *,
    stall_minutes: float = STALL_MINUTES,
    clock: Callable[[], float] = time.monotonic,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    on_start: Callable[[subprocess.Popen[str]], None] | None = None,
    gpu_check: Callable[[int], bool | None] = gpu_busy,
    on_line: Callable[[str], None] | None = None,
) -> int:
    env = dict(os.environ if env is None else env)
    env["MANTLE_SUPERVISED"] = "1"
    started = clock()
    process = subprocess.Popen(  # noqa: S603
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        env=env,
        cwd=cwd,
    )
    if on_start is not None:
        on_start(process)
    events.emit("exp.run.started", {"pid": process.pid}, source="supervisor")
    tail: collections.deque[str] = collections.deque(maxlen=TAIL_LINES)
    last_output = [clock()]
    stalled = [False]

    def pump(stream: Any, sink: Any, keep: bool) -> None:
        for line in stream:
            sink.write(line)
            sink.flush()
            if on_line is not None:
                try:
                    on_line(line)
                except Exception:  # noqa: BLE001 - capture never breaks the job
                    pass
            if keep:
                tail.append(line.rstrip("\n")[:1000])
            last_output[0] = clock()
            stalled[0] = False

    readers = [
        threading.Thread(target=pump, args=(process.stdout, sys.stdout, False), daemon=True),
        threading.Thread(target=pump, args=(process.stderr, sys.stderr, True), daemon=True),
    ]
    for reader in readers:
        reader.start()
    last_heartbeat = started
    while process.poll() is None:
        time.sleep(5)
        now = clock()
        if now - last_heartbeat >= 60:
            events.heartbeat()
            last_heartbeat = now
        idle = (now - last_output[0]) / 60
        if idle >= stall_minutes and not stalled[0]:
            busy = gpu_check(process.pid)
            if busy is True:  # quiet but computing: not stuck
                last_output[0] = clock() - stall_minutes * 30
                continue
            stalled[0] = True
            events.emit(
                "exp.run.stalled",
                {"idle_minutes": round(idle, 1), "gpu_busy": busy},
                source="supervisor",
            )
    for reader in readers:
        reader.join(timeout=5)
    code = process.returncode
    minutes = round((clock() - started) / 60, 1)
    if code != 0:
        lines = list(tail)
        payload: dict[str, Any] = {
            "exit_code": code,
            "signal": _signal_name(code),
            "message": diagnostic("\n".join(lines)),
            "minutes": minutes,
            **traceback_info(lines),
        }
        payload["kernel_oom"] = code in (137, -9) and any(
            "Killed" in line or "oom" in line.lower() for line in lines
        )
        events.emit("exp.run.error", payload, source="supervisor")
    return code


def _own_run(client: Any, scope: str) -> str | None:
    """A standalone supervised command gets its own run (linked to MANTLE_VARIANT when given)."""
    import re
    import socket

    match = re.search(r"project:([A-Za-z0-9][A-Za-z0-9_.-]{0,99})", scope)
    variant = os.environ.get("MANTLE_VARIANT") or None
    try:
        variant_id = client.resolve(variant)["variant_id"] if variant else None
        reply = client.call(
            "POST",
            "/v1/experiments",
            {
                "project": match.group(1) if match else "research",
                "name": (variant or "supervised")[:200],
                "config": {},
                "tags": ["supervised"],
                "notes": "",
                "host": socket.gethostname()[:255],
            },
            ok=(201,),
        )
        run_id = str(reply["id"])
        client.call(
            "PUT",
            f"/v1/research/runs/{run_id}",
            {
                "variant_id": variant_id,
                "snapshot": {},
                "launched_by": {"kind": "user", "via": "sdk"},
            },
        )
        return run_id
    except Exception:  # noqa: BLE001
        print("mantle: could not create a run; events will not be linked to one", file=sys.stderr)
        return None


def _close_own_run(client: Any, run_id: str, code: int) -> None:
    """If the script did not end the run itself, end it from the exit code."""
    try:
        # /end is first-writer-wins. A write-only SDK token cannot GET the run.
        reason = (
            "finished" if code == 0 else "crashed" if code < 0 or code in (137, 143) else "failed"
        )
        info = client.call(
            "POST",
            f"/v1/research/runs/{run_id}/end",
            {"reason": reason, "note": f"进程退出码 {code}"},
        )
        actual = info.get("end_reason") or reason
        status = actual if actual in ("failed", "crashed") else "finished"
        client.call("PATCH", f"/v1/experiments/{run_id}", {"status": status})
    except Exception:  # noqa: BLE001
        print("mantle: could not close the run", file=sys.stderr)


def capture_for(start: Path, send: Any, run_id: str | None) -> Any:
    """A capture for the nearest ``.mantle/capture.toml`` (m32 §4.19), or None."""
    if not run_id:
        return None
    from ._capture import Capture, ClientSink, find_rules

    root = find_rules(start)
    if root is None:
        return None
    try:
        capture = Capture(root, ClientSink(send, run_id))
    except ValueError as error:
        print(f"mantle: {error}", file=sys.stderr)
        return None
    return capture if capture.active else None


def capture_watch(capture: Any) -> Any:
    from contextlib import nullcontext

    from ._capture import Watcher

    return Watcher(capture) if capture is not None else nullcontext()


def attend(folder: Path, lines: Iterable[str]) -> int:
    """Read along with a run whose worker looks elsewhere (m32 §4.18.1): its epochs, and the files
    its capture rules name. Reads to the end whatever happens, then looks at the files once more.
    """
    from . import _run as sdk

    url, token = os.environ.get("MANTLE_URL"), os.environ.get("MANTLE_TOKEN")
    run_id = os.environ.get("MANTLE_RUN_ID")
    hook, capture = None, None
    if url and token and run_id:
        send = sdk.http_transport(url, token)
        try:
            capture = capture_for(folder, send, run_id)
        except Exception:  # noqa: BLE001 - a repository's rules must not cost the epochs
            print("mantle: cannot use the capture rules", file=sys.stderr)
        hook = watching(send, run_id, capture)
    with capture_watch(capture):
        for line in lines:
            if hook is not None:
                try:
                    hook(line)
                except Exception:  # noqa: BLE001, S112 - reading along never breaks the job
                    continue
    return 0


def main(command: list[str]) -> int:
    from . import _run as sdk
    from ._client import Client

    scope = os.environ.get("MANTLE_SCOPE")
    url, token = os.environ.get("MANTLE_URL"), os.environ.get("MANTLE_TOKEN")
    if not command:
        print("mantle: give a command after --", file=sys.stderr)
        return 2
    if not scope or not url or not token or os.environ.get("MANTLE_MODE", "").lower() == "disabled":
        return subprocess.call(command)  # noqa: S603
    transport = sdk.http_transport(url, token)
    client = Client(transport, scope)
    run_id = os.environ.get("MANTLE_RUN_ID") or None
    own = False
    env = dict(os.environ)
    if run_id is None:
        run_id = _own_run(client, scope)
        own = run_id is not None
        if run_id:
            env["MANTLE_RUN_ID"] = run_id
    events = Events(
        transport,
        scope,
        run_id,
        queue_item=os.environ.get("MANTLE_QUEUE_ITEM") or None,
        supervisor=True,
    )
    try:
        stall = float(os.environ.get("MANTLE_STALL_MINUTES", STALL_MINUTES))
    except ValueError:
        stall = STALL_MINUTES
    try:
        capture = capture_for(Path.cwd(), transport, run_id)
        with capture_watch(capture):
            code = supervise(
                command,
                events,
                stall_minutes=max(1.0, stall),
                env=env,
                on_line=watching(transport, run_id, capture),
            )
    except OSError:
        print("mantle: supervised command unavailable", file=sys.stderr)
        code = 127
    if own and run_id:
        _close_own_run(client, run_id, code)
    return code
