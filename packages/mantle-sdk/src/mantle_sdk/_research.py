"""Research workbench helpers (m32 §7): snapshots, events with an offline buffer, variants.

Standard library only. Nothing here reads environment variables wholesale, uploads command lines
from the supervisor, or requires torch to be installed.
"""

from __future__ import annotations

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
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

Transport = Callable[[str, str, "dict[str, Any] | None"], "tuple[int, Any]"]
SECRET_KEY = re.compile(
    r"(?i)(token|secret|password|passwd|api[_-]?key|credential|cookie|authorization|private[_-]?key|request[_-]?body)"
)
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
            try:
                memory = int(float(parts[3]))
            except (ValueError, OverflowError):
                continue
            found.append(
                {
                    "index": int(parts[0]),
                    "name": parts[1][:80],
                    "uuid": parts[2][:80],
                    "mem_total_mb": memory,
                }
            )
    return found[:16]


def visible(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only the GPUs ``CUDA_VISIBLE_DEVICES`` exposes (by index or UUID)."""
    mask = os.environ.get("CUDA_VISIBLE_DEVICES")
    if mask is None:
        return found
    wanted = [m.strip() for m in mask.split(",") if m.strip()]
    return [g for g in found if str(g["index"]) in wanted or g.get("uuid") in wanted]


def driver() -> str | None:
    try:
        done = subprocess.run(  # noqa: S603
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    line = done.stdout.strip().splitlines()
    return line[0][:40] if line else None


def packages_hash() -> str | None:
    try:
        from importlib import metadata

        names = sorted(
            f"{d.metadata['Name']}=={d.version}"
            for d in metadata.distributions()
            if d.metadata["Name"]
        )
    except Exception:  # noqa: BLE001
        return None
    return "sha256:" + hashlib.sha256("\n".join(names).encode()).hexdigest()


SPLIT_LIMIT = 2 * 1024**3


def split_hash(name: str, paths: list[str]) -> dict[str, Any]:
    """Hash the files that define a data split; directories go file by file in sorted order."""
    files: list[Path] = []
    for raw in paths:
        path = Path(raw).expanduser()
        if path.is_dir():
            files.extend(sorted(p for p in path.rglob("*") if p.is_file()))
        elif path.is_file():
            files.append(path)
    total = sum(f.stat().st_size for f in files)
    digest = hashlib.sha256()
    approx = total > SPLIT_LIMIT
    for f in files:
        digest.update(str(f).encode())
        if approx:
            digest.update(str(f.stat().st_size).encode())
            continue
        with f.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    result: dict[str, Any] = {
        "split_name": name[:120],
        "split_hash": "sha256:" + digest.hexdigest(),
        "hashed_paths": [str(p)[:300] for p in paths][:50],
    }
    if approx:
        result["approx"] = True
    return result


def env_info() -> dict[str, Any]:
    env: dict[str, Any] = {"python": platform.python_version()}
    import importlib.util

    if (
        "torch" not in sys.modules
        and importlib.util.find_spec("torch") is not None
        and os.environ.get("MANTLE_SNAPSHOT_TORCH", "1") == "1"
    ):
        try:
            importlib.import_module("torch")
        except Exception:  # noqa: BLE001, S110
            pass
    torch = sys.modules.get("torch")
    if torch is not None:
        env["torch"] = str(getattr(torch, "__version__", ""))[:40]
        version = getattr(torch, "version", None)
        if version is not None and getattr(version, "cuda", None):
            env["cuda"] = str(version.cuda)[:20]
        backends = getattr(torch, "backends", None)
        try:
            if backends is not None:
                env["cudnn"] = str(backends.cudnn.version())[:20]
        except Exception:  # noqa: BLE001, S110
            pass
    found = driver()
    if found:
        env["driver"] = found
    packages = packages_hash()
    if packages:
        env["packages_hash"] = packages
    return env


def snapshot(
    config: Mapping[str, Any] | None,
    *,
    seed: int | None = None,
    data: Mapping[str, Any] | None = None,
    split: Mapping[str, Any] | None = None,
    full: bool = True,
) -> dict[str, Any]:
    snap: dict[str, Any] = {
        "config": redact(dict(config or {})),
        "env": env_info() if full else {"python": platform.python_version()},
        "host": {"hostname": socket.gethostname()[:255], "gpus": visible(gpus()) if full else []},
        "checkpoints": [],
        # Arguments (including positional values) can contain credentials.
        "command": Path(sys.argv[0]).name[:2000] if sys.argv else "",
    }
    if seed is not None:
        snap["seed"] = seed
    if data:
        snap["data"] = redact(dict(data))
    if split:
        try:
            snap["data"] = {
                **snap.get("data", {}),
                **split_hash(str(split.get("name", "")), list(split.get("paths", []))),
            }
        except OSError:
            snap.setdefault("data", {})["split_name"] = str(split.get("name", ""))[:120]
    device = os.environ.get("MANTLE_DEVICE_ID")
    if device:
        snap["host"]["device_id"] = device
    git = git_info() if full else None
    if git:
        snap["git"] = git
    return snap


# Keep only known diagnostics for the gateway classifier. Raw exceptions and stderr
# can include request bodies or credentials even when there are no secret-looking keys.
_DIAGNOSTICS = (
    "CUDA out of memory",
    "OutOfMemoryError",
    "CUBLAS_STATUS_ALLOC_FAILED",
    "ProcessGroupNCCL",
    "NCCL",
    "CUDA driver",
    "CUDA error: an illegal",
    "CUDA error: unspecified launch",
    "CUDA error: device-side assert",
    "cudaErrorLaunchFailure",
    "No space left on device",
    "Disk quota exceeded",
    "DataLoader worker",
    "corrupt",
    "UnicodeDecodeError",
    "non-finite",
    "loss is nan",
)


def diagnostic(text: str) -> str:
    folded = text.casefold()
    return next((phrase for phrase in _DIAGNOSTICS if phrase.casefold() in folded), "")


def error_payload(kind: type[BaseException], error: BaseException, trace: Any) -> dict[str, Any]:
    frames = traceback.extract_tb(trace) if trace is not None else []
    user = [
        f for f in frames if "site-packages" not in f.filename and "/lib/python" not in f.filename
    ]
    last = (user or frames)[-1] if (user or frames) else None
    message = diagnostic(str(error))
    return {
        "exc_type": f"{kind.__module__}.{kind.__qualname__}".replace("builtins.", "", 1)[:120],
        "message": message,
        "where": f"{Path(last.filename).name}:{last.lineno}" if last else None,
        "frames": [f"{Path(f.filename).name}:{f.name}" for f in user[-2:]],
    }


class Events:
    """Posts events in order; keeps unsent ones in a file and replays them later."""

    def __init__(
        self,
        send: Transport,
        scope: str,
        run_id: str | None,
        *,
        queue_item: str | None = None,
        supervisor: bool = False,
    ) -> None:
        self._send, self.scope, self.run_id, self.queue_item = send, scope, run_id, queue_item
        self._seq = 0
        self._lock = threading.Lock()
        # one offline buffer per run (or queue item), so concurrent items never overwrite each
        # other's unsent events and a restarted process still finds and replays them; only an
        # unlinked process falls back to its pid
        key = run_id or queue_item or f"none-{os.getpid()}"
        if not re.fullmatch("[A-Za-z0-9_-]{1,100}", key):
            key = hashlib.sha256(key.encode()).hexdigest()
        suffix = "-supervisor" if supervisor else ""
        self._file = CACHE / f"events-{key}{suffix}.jsonl"

    def heartbeat(self) -> None:
        """An empty batch keeps a supervised, SDK-free run alive."""
        if not self.run_id:
            return
        from uuid import UUID

        try:
            run = UUID(self.run_id)
            self._send("POST", f"/v1/experiments/{run}/metrics", {"points": []})
        except (OSError, ValueError):
            return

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
            event.update(redact({k: v for k, v in extra.items() if v is not None}))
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

    query = {"ref": ref, **({"scope": scope} if scope else {})}
    status, reply = send("GET", "/v1/research/resolve?" + urlencode(query), None)
    if status != 200 or not isinstance(reply, dict):
        raise LookupError(f"Unknown variant {ref!r}")
    return reply
