"""Queue worker for one of your own devices (m32 §4.5–4.6).

    MANTLE_SCOPE=user:…/project:3dssg python -m mantle_sdk queue worker --device <device-id>

Every 10 s it samples GPUs (``nvidia-smi``), reports when something changed (utilisation ±5 %,
memory ±256 MB, process set) or at least once a minute, and asks for the next queue item. A claimed
item runs as a child process under the supervisor (start, exit, errors, stalls are reported) with
``CUDA_VISIBLE_DEVICES``, ``MANTLE_SCOPE``, ``MANTLE_VARIANT`` and ``MANTLE_QUEUE_ITEM`` set, so an
unchanged ``mantle.init()`` links the run. Other users' processes are reported as ``other`` unless
``--show-users`` is given; command lines, environments and folders are never sent.
"""

from __future__ import annotations

import os
import shlex
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import _machine
from ._client import Client, _research_id
from ._research import Events
from ._supervise import capture_for, capture_watch, supervise, watching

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
        if show_users and owner != me:
            process["other"] = True  # The name alone does not tell whose machine account this is.
        if mine and row[1].isdigit() and int(row[1]) in mine:
            process["run_id"] = mine[int(row[1])]
        gpus[row[0]]["processes"].append(process)
    return sorted(gpus.values(), key=lambda g: g["index"])


def changed(old: list[dict[str, Any]] | None, new: list[dict[str, Any]]) -> bool:
    if old is None or len(old) != len(new):
        return True
    for a, b in zip(old, new):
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


class CheckoutError(Exception):
    """A queue item's pinned commit could not be prepared on this device (message is shown)."""


def _git(path: Path, *args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(path), *args],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def checkout(repo_path: str | None, commit: str, item_id: str, workdir: str) -> Path:
    """A clean worktree of ``commit`` for one queue item (m32 §4.18).

    Code written on another device reaches this one through the repository's remote: fetch if the
    commit is missing, then add ``<repo>/.mantle/runs/<item>`` at that commit. Outputs written
    inside it stay there after the run. ``workdir`` is relative to the repository root.
    """
    if not repo_path:
        raise CheckoutError(
            "这台设备没有登记这个仓库（在仓库里登记本机路径，或用 --repo 名称=路径 启动 worker）"
        )
    root = Path(os.path.expanduser(repo_path))
    if not (root / ".git").exists():
        raise CheckoutError("本机仓库路径不存在或不是 git 仓库")
    try:
        if _git(root, "cat-file", "-e", commit + "^{commit}").returncode != 0:
            _git(root, "fetch", "--all", "--quiet", timeout=600)
            if _git(root, "cat-file", "-e", commit + "^{commit}").returncode != 0:
                raise CheckoutError(f"设备上找不到提交 {commit[:12]}，请先 push 到远程仓库")
        target = root / ".mantle" / "runs" / item_id
        # The whole id: its beginning is only a time, shared by items of the same minute.
        if target.exists():
            head = _git(target, "rev-parse", "HEAD")
            if head.returncode != 0 or head.stdout.strip() != commit:
                raise CheckoutError("这次运行的代码工作区里是另一个提交")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            made = _git(root, "worktree", "add", "--detach", str(target), commit, timeout=600)
            if made.returncode != 0:
                raise CheckoutError("无法为这次运行创建代码工作区")
    except (OSError, subprocess.SubprocessError):
        raise CheckoutError("无法在本机准备代码") from None
    relative = Path(workdir)
    if relative.is_absolute() or ".." in relative.parts:
        raise CheckoutError("固定提交时 workdir 必须是仓库内的相对路径")
    return target / relative


@dataclass
class _Child:
    process: subprocess.Popen[str]
    signalled: bool = False
    run_id: str | None = None
    receipt_attempted: threading.Event = field(default_factory=threading.Event)


class Worker:
    def __init__(
        self,
        client: Client,
        device_id: str,
        *,
        scope: str | None = None,
        show_users: bool = False,
        once: bool = False,
        repos: dict[str, str] | None = None,
    ) -> None:
        self.client, self.device_id, self.show_users, self.once = (
            client,
            device_id,
            show_users,
            once,
        )
        self.repos = dict(repos or {})
        self.scope = client._scope(scope)
        self._last: list[dict[str, Any]] | None = None
        self._last_sent = 0.0
        self._running: dict[str, _Child] = {}
        # Everything claimed and not yet reported as over, also before its process exists.
        self._owned: set[str] = set()
        # Receipts are sent by the polling thread, independently of child lifetime.
        self._receipts: dict[str, int] = {}
        self._lock = threading.Lock()
        self._dispatch_failed = threading.Event()

    def report(self) -> None:
        with self._lock:
            mine = {
                child.process.pid: item
                for item, child in self._running.items()
                if child.process.poll() is None
            }
        now = sample(show_users=self.show_users, mine=mine)
        if changed(self._last, now) or time.monotonic() - self._last_sent >= HEARTBEAT_S:
            self.client.call(
                "POST", f"/v1/research/queue/devices/{self.device_id}/gpus", {"gpus": now}
            )
            self._last, self._last_sent = now, time.monotonic()

    def _flush_receipts(self) -> None:
        for stop_id, version in list(self._receipts.items()):
            try:
                # A lost reply can leave an already delivered stop at a newer version.
                self.client.call(
                    "POST",
                    f"/v1/research/stops/{quote(stop_id, safe='')}/delivered",
                    {"version": version},
                    ok=(200, 404, 409),
                )
            except Exception:  # noqa: BLE001 - keep the receipt for the next poll
                print("mantle: stop acknowledgment unavailable", file=sys.stderr)
            else:
                del self._receipts[stop_id]

    def poll_stops(self) -> None:
        """Act only on approved requests for a child owned throughout this poll."""
        with self._lock:
            children = dict(self._running)
        try:
            stops = self.client.queue_signals(self.device_id, scope=self.scope)
        except Exception:  # noqa: BLE001 - transient transport or decoding failure
            print("mantle: stop requests unavailable", file=sys.stderr)
            stops = []
        stopped: list[_Child] = []
        for stop in stops:
            item, stop_id, version = stop.get("queue_item_id"), stop.get("id"), stop.get("version")
            if (
                not isinstance(item, str)
                or not isinstance(stop_id, str)
                or not stop_id
                or type(version) is not int
                or version < 1
                or stop_id in self._receipts
            ):
                continue
            child = children.get(item)
            with self._lock:
                if (
                    not child
                    or self._running.get(item) is not child
                    or child.signalled
                    or stop.get("run_id") not in (None, child.run_id)
                    or stop.get("device_id") not in (None, self.device_id)
                ):
                    continue
                try:
                    if child.process.poll() is not None:
                        continue
                    # Use the exact Popen handle, never a PID supplied by the server.
                    # POSIX sends SIGTERM, Windows calls TerminateProcess.
                    child.process.terminate()
                except OSError:
                    print("mantle: could not stop child process", file=sys.stderr)
                    continue
                child.signalled = True
                self._receipts[stop_id] = version
                stopped.append(child)
        self._flush_receipts()
        for child in stopped:
            child.receipt_attempted.set()

    def claim(self) -> dict[str, Any] | None:
        with self._lock:
            known = sorted(self._owned)
        reply = self.client.call(
            "POST",
            "/v1/research/queue/claim",
            {"scope": self.scope, "device_id": self.device_id, "running": known},
        )
        return reply if reply and reply.get("item") else None

    def open_run(self, item: dict[str, Any], claim: dict[str, Any]) -> str | None:
        """Return an acknowledged queue link before the supervisor may spawn the command."""
        import re

        item_id = self._project_item(item)
        if item_id is None:
            return None
        run_id = None
        match = re.search(r"project:([A-Za-z0-9][A-Za-z0-9_.-]{0,99})", self.scope)
        variant = str(claim.get("env", {}).get("MANTLE_VARIANT", "queue"))
        try:
            variant_id = _research_id(item.get("variant_id"))
            reply = self.client.call(
                "POST",
                "/v1/experiments",
                {
                    "project": match.group(1) if match else "research",
                    "name": f"{variant} · {item['id'][:8]}"[:200],
                    "config": {},
                    "tags": ["queue"],
                    "notes": "",
                    "host": socket.gethostname()[:255],
                },
                ok=(201,),
            )
            run_id = _research_id(reply["id"])
            link = self.client.call(
                "PUT",
                f"/v1/research/runs/{run_id}",
                {
                    "variant_id": variant_id,
                    "queue_item_id": item_id,
                    "snapshot": {},
                    "launched_by": {"kind": "user", "via": "queue"},
                },
            )
            if (
                link.get("experiment_id") != run_id
                or link.get("variant_id") != variant_id
                or link.get("queue_item_id") != item_id
                or link.get("end_reason") is not None
            ):
                raise ValueError("Unexpected queue link")
            return run_id
        except Exception:  # noqa: BLE001 - never forward remote errors or run an untracked command
            if run_id:
                try:
                    self.client.call("PATCH", f"/v1/experiments/{run_id}", {"status": "failed"})
                except Exception:  # noqa: BLE001 - stale heartbeat reconciliation will close it
                    print("mantle: could not close the unstarted run", file=sys.stderr)
            try:
                self.client.call(
                    "POST",
                    f"/v1/research/queue/items/{item_id}/failed",
                    {"note": "could not register the run"},
                )
            except Exception:  # noqa: BLE001
                print("mantle: could not report the item state", file=sys.stderr)
            raise ValueError("Queue registration failed") from None

    def _project_item(self, item: dict[str, Any]) -> str | None:
        # Compatibility for unscoped legacy claims only. Missing data from a
        # project queue must never cause execution without an archive entry.
        if (
            not self.scope.startswith("user:")
            and "scope_id" not in item
            and "variant_id" not in item
        ):
            return None
        key = _research_id(item.get("id"))
        if (
            key != item["id"]
            or item.get("scope_id") != self.scope
            or item.get("device_id") != self.device_id
        ):
            raise ValueError("Unexpected queue placement")
        return key

    def launch(self, claim: dict[str, Any]) -> threading.Thread:
        item_id = claim["item"]["id"]
        with self._lock:
            self._owned.add(item_id)
        try:
            return self._launch(claim)
        except BaseException:
            self._disown(item_id)
            raise

    def _disown(self, item_id: str) -> None:
        with self._lock:
            self._owned.discard(item_id)

    def _launch(self, claim: dict[str, Any]) -> threading.Thread:
        item = claim["item"]
        self._project_item(item)
        workdir = Path(os.path.expanduser(item["workdir"]))
        env = dict(os.environ)
        try:
            command = shlex.split(item["command"])
            code_env = claim.get("env", {})
            if code_env.get("MANTLE_CODE_COMMIT"):
                repo = code_env["MANTLE_CODE_REPO"]
                path = code_env.get("MANTLE_CODE_PATH") or self.repos.get(repo)
                commit = code_env["MANTLE_CODE_COMMIT"]
                path = path or str(_machine.clone(repo))
                root = checkout(path, commit, item["id"], ".")
                workdir = checkout(path, commit, item["id"], item["workdir"])
                env = _machine.ready_env(repo, root, env)
            if not workdir.is_dir() or not command:
                raise ValueError("workdir or command unusable")
        except (CheckoutError, _machine.MachineError) as error:
            self.client.call(
                "POST", f"/v1/research/queue/items/{item['id']}/failed", {"note": str(error)}
            )
            raise ValueError("checkout failed") from None
        except ValueError:
            self.client.call(
                "POST",
                f"/v1/research/queue/items/{item['id']}/failed",
                {"note": "invalid command or workdir"},
            )
            raise
        env.update(claim.get("env", {}))
        # A stale parent id must never attach this script to the previous job.
        env.pop("MANTLE_RUN_ID", None)
        env["MANTLE_SCOPE"] = self.scope
        env["MANTLE_QUEUE_ITEM"] = item["id"]
        run_id = self.open_run(item, claim)
        if run_id:
            env["MANTLE_RUN_ID"] = run_id
        events = Events(
            self.client._send, self.scope, run_id, queue_item=item["id"], supervisor=True
        )

        owned: _Child | None = None

        def register(process: subprocess.Popen[str]) -> None:
            nonlocal owned
            owned = _Child(process, run_id=run_id)
            with self._lock:
                self._running[item["id"]] = owned

        def body() -> None:
            started = False
            code = 127
            try:
                ack = self.client.call(
                    "POST",
                    f"/v1/research/queue/items/{item['id']}/started",
                    {"run_id": run_id} if run_id else {},
                )
                if run_id and (
                    ack.get("run_id") != run_id
                    or ack.get("state") != "running"
                    or ack.get("variant_id") != item["variant_id"]
                    or ack.get("id") != item["id"]
                    or ack.get("scope_id") != self.scope
                    or ack.get("device_id") != self.device_id
                ):
                    raise ValueError("Unexpected start receipt")
                started = True
                try:
                    capture = capture_for(workdir, self.client._send, run_id)
                    with capture_watch(capture):
                        code = supervise(
                            command,
                            events,
                            env=env,
                            cwd=str(workdir),
                            on_start=register,
                            on_line=watching(self.client._send, run_id, capture),
                        )
                finally:
                    with self._lock:
                        if self._running.get(item["id"]) is owned:
                            self._running.pop(item["id"], None)
                    # A process may die immediately after terminate(). Give the
                    # delivery receipt a chance to arrive before /finished.
                    if owned is not None and owned.signalled:
                        owned.receipt_attempted.wait(timeout=10)
                self.client.call(
                    "POST",
                    f"/v1/research/queue/items/{item['id']}/finished",
                    {"exit_code": code, **({"run_id": run_id} if run_id else {})},
                )
            except Exception:  # noqa: BLE001
                self._dispatch_failed.set()
                path = "finished" if started else "failed"
                payload = (
                    {"exit_code": code, **({"run_id": run_id} if run_id else {})}
                    if started
                    else {"note": "could not start"}
                )
                try:
                    self.client.call(
                        "POST", f"/v1/research/queue/items/{item['id']}/{path}", payload
                    )
                except Exception:  # noqa: BLE001
                    print("mantle: could not report the item state", file=sys.stderr)

        def owned_body() -> None:
            try:
                body()
            finally:
                self._disown(item["id"])

        thread = threading.Thread(
            target=owned_body, name=f"mantle-item-{item['id'][:8]}", daemon=False
        )
        thread.start()
        return thread

    def loop(self) -> int:
        while True:
            self.poll_stops()
            thread = None
            try:
                self.report()
                claim = self.claim()
                if claim is not None:
                    thread = self.launch(claim)
            except Exception:  # noqa: BLE001 - keep the worker alive
                print("mantle: queue operation failed", file=sys.stderr)
                if self.once:
                    return 1
            if self.once:
                # Only claim once, but keep polling while the child is alive.
                while thread is not None and thread.is_alive():
                    thread.join(timeout=SAMPLE_EVERY_S)
                    if thread.is_alive():
                        self.poll_stops()
                for _ in range(2):
                    if not self._receipts:
                        break
                    self._flush_receipts()
                return int(bool(self._receipts) or self._dispatch_failed.is_set())
            time.sleep(SAMPLE_EVERY_S)
