"""Research workbench helpers (m32 §7): snapshots, events with an offline buffer, variants.

Standard library only. Nothing here reads environment variables wholesale, uploads command lines
from the supervisor, or imports torch (versions come from modules the script already imported).
"""

import hashlib
import json
import os
import platform
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

Transport = Callable[[str, str, "dict[str, Any] | None"], "tuple[int, Any]"]
SECRET_KEY = re.compile(r"(?i)(token|secret|password|passwd|api[_-]?key|credential)")
CACHE = Path(os.environ.get("MANTLE_CACHE", Path.home() / ".cache" / "mantle"))


def uuid7() -> str:
    ms = int(time.time() * 1000)
    rand = secrets.token_bytes(10)
    value = (ms << 80) | (0x7 << 76) | (int.from_bytes(rand[:2], "big") & 0x0FFF) << 64
    value |= (0b10 << 62) | (int.from_bytes(rand[2:], "big") & ((1 << 62) - 1))
    h = f"{value:032x}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def redact(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(k): "[redacted]" if SECRET_KEY.search(str(k)) else redact(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", *args], capture_output=True, text=True, timeout=5, check=False
        )  # noqa: S603, S607
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def git_info() -> dict[str, Any] | None:
    commit = _git("rev-parse", "HEAD")
    if not commit:
        return None
    status = _git("status", "--porcelain", "--untracked-files=no") or ""
    info: dict[str, Any] = {
        "commit": commit,
        "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": bool(status),
    }
    if status:
        diff = _git("diff", "HEAD") or ""
        info["diff_sha256"] = "sha256:" + hashlib.sha256(diff.encode()).hexdigest()
    return info


def gpus() -> list[dict[str, Any]]:
    try:
        done = subprocess.run(  # noqa: S603
            [
                "nvidia-smi",
                "--query-gpu=index,name,uuid,memory.total",
                "--format=csv,noheader,nounits",
            ],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in done.stdout.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 4 and parts[0].isdigit():
            found.append(
                {
                    "index": int(parts[0]),
                    "name": parts[1][:80],
                    "uuid": parts[2][:80],
                    "mem_total_mb": int(float(parts[3] or 0)),
                }
            )
    return found[:16]


def env_info() -> dict[str, Any]:
    env: dict[str, Any] = {"python": platform.python_version()}
    torch = sys.modules.get("torch")
    if torch is not None:
        env["torch"] = str(getattr(torch, "__version__", ""))[:40]
        version = getattr(torch, "version", None)
        if version is not None and getattr(version, "cuda", None):
            env["cuda"] = str(version.cuda)[:20]
        backends = getattr(torch, "backends", None)
        try:
            env["cudnn"] = str(backends.cudnn.version())[:20]  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001, S110
            pass
    return env


def snapshot(
    config: Mapping[str, Any] | None,
    *,
    seed: int | None = None,
    data: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    snap: dict[str, Any] = {
        "config": redact(dict(config or {})),
        "env": env_info(),
        "host": {"hostname": socket.gethostname()[:255], "gpus": gpus()},
        "checkpoints": [],
        "command": " ".join(Path(a).name if i == 0 else a for i, a in enumerate(sys.argv))[:2000],
    }
    if seed is not None:
        snap["seed"] = seed
    if data:
        snap["data"] = redact(dict(data))
    git = git_info()
    if git:
        snap["git"] = git
    return snap


def error_payload(kind: type[BaseException], error: BaseException, trace: Any) -> dict[str, Any]:
    frames = traceback.extract_tb(trace) if trace is not None else []
    user = [
        f for f in frames if "site-packages" not in f.filename and "/lib/python" not in f.filename
    ]
    last = (user or frames)[-1] if (user or frames) else None
    message = str(error).splitlines()[0][:500] if str(error) else ""
    return {
        "exc_type": f"{kind.__module__}.{kind.__qualname__}".removeprefix("builtins.")[:120],
        "message": message,
        "where": f"{Path(last.filename).name}:{last.lineno}" if last else None,
        "frames": [f"{Path(f.filename).name}:{f.name}" for f in user[-2:]],
    }


class Events:
    """Posts events in order; keeps unsent ones in a file and replays them later."""

    def __init__(
        self, send: Transport, scope: str, run_id: str | None, *, queue_item: str | None = None
    ) -> None:
        self._send, self.scope, self.run_id, self.queue_item = send, scope, run_id, queue_item
        self._seq = 0
        self._lock = threading.Lock()
        self._file = CACHE / f"events-{run_id or 'none'}.jsonl"

    def emit(
        self,
        kind: str,
        payload: Mapping[str, Any] | None = None,
        *,
        source: str = "sdk",
        **extra: Any,
    ) -> dict[str, Any]:
        with self._lock:
            self._seq += 1
            event: dict[str, Any] = {
                "id": uuid7(),
                "scope": self.scope,
                "kind": kind,
                "source": source,
                "seq": self._seq,
                "payload": redact(dict(payload or {})),
                "at": datetime.now(timezone.utc).isoformat(),
            }
            if self.run_id:
                event["run_id"] = self.run_id
            if self.queue_item:
                event["queue_item_id"] = self.queue_item
            event.update({k: v for k, v in extra.items() if v is not None})
            pending = self._load() + [event]
            sent = self._post(pending)
            self._store(pending[sent:])
        return event

    def replay(self) -> bool:
        with self._lock:
            pending = self._load()
            sent = self._post(pending)
            self._store(pending[sent:])
            return sent == len(pending)

    def _post(self, events: list[dict[str, Any]]) -> int:
        done = 0
        while done < len(events):
            batch = events[done : done + 100]
            try:
                status, _ = self._send("POST", "/v1/research/events", {"events": batch})
            except OSError:
                return done
            if status >= 500 or status in (0, 429):
                return done
            done += len(batch)  # Refused (4xx) events are dropped, not retried forever.
        return done

    def _load(self) -> list[dict[str, Any]]:
        try:
            return [
                json.loads(line) for line in self._file.read_text().splitlines() if line.strip()
            ]
        except (OSError, ValueError):
            return []

    def _store(self, events: list[dict[str, Any]]) -> None:
        try:
            if not events:
                self._file.unlink(missing_ok=True)
                return
            self._file.parent.mkdir(parents=True, exist_ok=True)
            self._file.write_text("".join(json.dumps(e) + "\n" for e in events[-5000:]))
        except OSError:
            pass


def resolve(send: Transport, ref: str, scope: str | None) -> dict[str, Any]:
    from urllib.parse import urlencode

    query = {"ref": ref} | ({"scope": scope} if scope else {})
    status, reply = send("GET", "/v1/research/resolve?" + urlencode(query), None)
    if status != 200 or not isinstance(reply, dict):
        raise LookupError(f"Unknown variant {ref!r}")
    return reply
