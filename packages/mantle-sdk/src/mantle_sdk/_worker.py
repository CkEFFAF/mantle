"""Queue worker for one of your own devices (m32 §4.5–4.6).

    MANTLE_SCOPE=user:…/project:3dssg python -m mantle_sdk queue worker --device <device-id>

Every 10 s it samples GPUs (``nvidia-smi``), reports when something changed (utilisation ±5 %,
memory ±256 MB, process set) or at least once a minute, and asks for the next queue item. A claimed
item runs as a child process under the supervisor (start, exit, errors, stalls are reported) with
``CUDA_VISIBLE_DEVICES``, ``MANTLE_SCOPE``, ``MANTLE_VARIANT`` and ``MANTLE_QUEUE_ITEM`` set, so an
unchanged ``mantle.init()`` links the run. Other users' processes are reported as ``other`` unless
``--show-users`` is given; command lines, environments and folders are never sent.
"""

import os
import shlex
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ._client import Client
from ._research import Events
from ._supervise import supervise

SAMPLE_EVERY_S = 10.0
HEARTBEAT_S = 60.0


def _smi(args: list[str]) -> list[list[str]]:
    try:
        done = subprocess.run(
            ["nvidia-smi", *args, "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )  # noqa: S603, S607
    except (OSError, subprocess.SubprocessError):
        return []
    return [
        [p.strip() for p in line.split(",")] for line in done.stdout.splitlines() if line.strip()
    ]


def _owner(pid: str) -> str | None:
    if sys.platform == "win32":
        return None
    import pwd

    try:
        return pwd.getpwuid(os.stat(f"/proc/{pid}").st_uid).pw_name
    except (OSError, KeyError, ValueError):
        return None


def sample(
    *,
    show_users: bool = False,
    mine: dict[int, str] | None = None,
    run: Callable[[list[str]], list[list[str]]] = _smi,
) -> list[dict[str, Any]]:
    """Current GPU samples; ``mine`` maps PIDs this worker started to their queue item."""
    me = _owner("self")
    gpus: dict[str, dict[str, Any]] = {}
    for row in run(
        ["--query-gpu=index,name,uuid,utilization.gpu,memory.used,memory.total,temperature.gpu"]
    ):
        if len(row) < 7 or not row[0].isdigit():
            continue

        def num(value: str) -> int:
            try:
                return int(float(value))
            except ValueError:
                return 0

        gpus[row[2]] = {
            "index": int(row[0]),
            "name": row[1][:120],
            "uuid": row[2][:120],
            "util_pct": max(0, min(100, num(row[3]))),
            "mem_used_mb": num(row[4]),
            "mem_total_mb": num(row[5]),
            "temp_c": num(row[6]) if row[6].isdigit() else None,
            "processes": [],
        }
    for row in run(["--query-compute-apps=gpu_uuid,pid,used_memory"]):
        if len(row) < 3 or row[0] not in gpus:
            continue
        owner = _owner(row[1])
        process: dict[str, Any] = {
            "mem_mb": int(float(row[2] or 0)) if row[2].replace(".", "").isdigit() else 0
        }
        process["os_user"] = owner if (show_users or owner == me) and owner else "other"
        if mine and row[1].isdigit() and int(row[1]) in mine:
            process["run_id"] = mine[int(row[1])]
        gpus[row[0]]["processes"].append(process)
    return sorted(gpus.values(), key=lambda g: g["index"])


def changed(old: list[dict[str, Any]] | None, new: list[dict[str, Any]]) -> bool:
    if old is None or len(old) != len(new):
        return True
    for a, b in zip(old, new, strict=True):
        if (
            a.get("uuid") != b.get("uuid")
            or a.get("index") != b.get("index")
            or abs(a["util_pct"] - b["util_pct"]) >= 5
            or abs(a["mem_used_mb"] - b["mem_used_mb"]) >= 256
        ):
            return True
        if sorted(
            (p.get("os_user") or "", p.get("run_id") or "") for p in a["processes"]
        ) != sorted((p.get("os_user") or "", p.get("run_id") or "") for p in b["processes"]):
            return True
    return False


class Worker:
    def __init__(
        self,
        client: Client,
        device_id: str,
        *,
        scope: str | None = None,
        show_users: bool = False,
        once: bool = False,
    ) -> None:
        self.client, self.device_id, self.show_users, self.once = (
            client,
            device_id,
            show_users,
            once,
        )
        self.scope = client._scope(scope)
        self._last: list[dict[str, Any]] | None = None
        self._last_sent = 0.0
        self._running: dict[int, str] = {}
        self._lock = threading.Lock()

    def report(self) -> None:
        with self._lock:
            mine = dict(self._running)
        now = sample(show_users=self.show_users, mine=mine)
        if changed(self._last, now) or time.monotonic() - self._last_sent >= HEARTBEAT_S:
            self.client.call(
                "POST", f"/v1/research/queue/devices/{self.device_id}/gpus", {"gpus": now}
            )
            self._last, self._last_sent = now, time.monotonic()

    def claim(self) -> dict[str, Any] | None:
        reply = self.client.call(
            "POST", "/v1/research/queue/claim", {"scope": self.scope, "device_id": self.device_id}
        )
        return reply if reply and reply.get("item") else None

    def launch(self, claim: dict[str, Any]) -> threading.Thread:
        item = claim["item"]
        workdir = Path(os.path.expanduser(item["workdir"]))
        try:
            command = shlex.split(item["command"])
            if not workdir.is_dir() or not command:
                raise ValueError("workdir or command unusable")
        except ValueError as error:
            self.client.call(
                "POST", f"/v1/research/queue/items/{item['id']}/failed", {"note": str(error)[:500]}
            )
            raise
        env = dict(os.environ)
        env.update(claim.get("env", {}))
        events = Events(self.client._send, self.scope, None, queue_item=item["id"])

        def body() -> None:
            started = False
            try:
                self.client.call("POST", f"/v1/research/queue/items/{item['id']}/started", {})
                started = True
                code = supervise(command, events, env=env, cwd=str(workdir))
                self.client.call(
                    "POST", f"/v1/research/queue/items/{item['id']}/finished", {"exit_code": code}
                )
            except Exception as error:  # noqa: BLE001
                path = "finished" if started else "failed"
                payload = (
                    {"exit_code": 127}
                    if started
                    else {"note": f"could not start: {type(error).__name__}"}
                )
                try:
                    self.client.call(
                        "POST", f"/v1/research/queue/items/{item['id']}/{path}", payload
                    )
                except Exception:  # noqa: BLE001
                    print("mantle: could not report the item state", file=sys.stderr)

        thread = threading.Thread(target=body, name=f"mantle-item-{item['id'][:8]}", daemon=False)
        thread.start()
        return thread

    def loop(self) -> int:
        threads: list[threading.Thread] = []
        while True:
            try:
                self.report()
                claim = self.claim()
                if claim is not None:
                    print(
                        f"mantle: starting queue item {claim['item']['id']} on GPU {claim.get('gpus')}",
                        file=sys.stderr,
                    )
                    threads.append(self.launch(claim))
            except Exception as error:  # noqa: BLE001 - keep the worker alive
                print(f"mantle: {error}", file=sys.stderr)
            threads = [t for t in threads if t.is_alive()]
            if self.once:
                for t in threads:
                    t.join()
                return 0
            time.sleep(SAMPLE_EVERY_S)
