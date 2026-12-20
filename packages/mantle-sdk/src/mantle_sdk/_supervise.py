"""Supervise a training command (m32 §4.15.3): start, exit code and signal, OOM, stalls.

    MANTLE_SCOPE=user:…/project:x python -m mantle_sdk run -- python train.py --cfg a.yaml

Works without the SDK inside the script. Only reports; never kills the process. The command line,
environment and working directory are never sent. stderr is passed through locally, with only
fixed diagnostic phrases sent to the server on failure.
"""

import collections
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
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


def supervise(
    command: list[str],
    events: Events,
    *,
    stall_minutes: float = STALL_MINUTES,
    clock: Callable[[], float] = time.monotonic,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    on_start: Callable[[subprocess.Popen[str]], None] | None = None,
) -> int:
    env = dict(os.environ if env is None else env)
    env["MANTLE_SUPERVISED"] = "1"
    started = clock()
    process = subprocess.Popen(
        command, stderr=subprocess.PIPE, text=True, errors="replace", env=env, cwd=cwd
    )  # noqa: S603
    if on_start is not None:
        on_start(process)
    events.emit("exp.run.started", {"pid": process.pid}, source="supervisor")
    tail: collections.deque[str] = collections.deque(maxlen=TAIL_LINES)
    last_output = [clock()]
    stalled = [False]

    def pump() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            sys.stderr.write(line)
            tail.append(line.rstrip("\n")[:1000])
            last_output[0] = clock()
            stalled[0] = False

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    while process.poll() is None:
        time.sleep(5)
        idle = (clock() - last_output[0]) / 60
        if idle >= stall_minutes and not stalled[0]:
            stalled[0] = True
            events.emit("exp.run.stalled", {"idle_minutes": round(idle, 1)}, source="supervisor")
    reader.join(timeout=5)
    code = process.returncode
    minutes = round((clock() - started) / 60, 1)
    if code != 0:
        text = "\n".join(tail)
        payload: dict[str, Any] = {
            "exit_code": code,
            "signal": _signal_name(code),
            "message": diagnostic(text),
            "minutes": minutes,
        }
        last = next((line for line in reversed(tail) if line.strip()), "")
        if ":" in last and not last.startswith(" "):
            exc = last.partition(":")[0]
            if exc.endswith(("Error", "Exception")) and all(
                part.isidentifier() for part in exc.split(".")
            ):
                payload["exc_type"] = exc[:120]
        payload["kernel_oom"] = code in (137, -9) and any(
            "Killed" in line or "oom" in line.lower() for line in tail
        )
        events.emit("exp.run.error", payload, source="supervisor")
    return code


def main(command: list[str]) -> int:
    from . import _run as sdk

    scope = os.environ.get("MANTLE_SCOPE")
    url, token = os.environ.get("MANTLE_URL"), os.environ.get("MANTLE_TOKEN")
    if not command:
        print("mantle: give a command after --", file=sys.stderr)
        return 2
    if not scope or not url or not token or os.environ.get("MANTLE_MODE", "").lower() == "disabled":
        return subprocess.call(command)  # noqa: S603
    events = Events(
        sdk.http_transport(url, token),
        scope,
        os.environ.get("MANTLE_RUN_ID") or None,
        queue_item=os.environ.get("MANTLE_QUEUE_ITEM") or None,
    )
    try:
        stall = float(os.environ.get("MANTLE_STALL_MINUTES", STALL_MINUTES))
    except ValueError:
        stall = STALL_MINUTES
    return supervise(command, events, stall_minutes=max(1.0, stall))
