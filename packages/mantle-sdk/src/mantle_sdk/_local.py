"""Records for a command Mantle started itself (0023 §5).

Mantle gives such a command a file to write to. Its device client hands the file on, also when the
network or this process is gone in the meantime, so a training needs no address and no token. The
rest of the SDK sees an ordinary transport and works as it does over HTTP.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

FILE = "MANTLE_RUN_FILE"
MAX_LINE = 400_000
"""One record travels in one message of the device client."""
_EXPERIMENT = re.compile(r"/v1/experiments/[0-9a-f-]{36}(/metrics)?")
_RUN = re.compile(r"/v1/research/runs/[0-9a-f-]{36}(?:/(results|checkpoints|end))?")
_REFERENCE = re.compile(r"/v1/research/variants/[^/]+/reference")
_KINDS = {
    ("PATCH", None): "run",
    ("POST", "/metrics"): "metrics",
    ("PUT", None): "register",
    ("POST", "results"): "results",
    ("POST", "checkpoints"): "checkpoint",
    ("POST", "end"): "end",
}


def path() -> Path | None:
    """Where this process writes its records, when Mantle started it."""
    raw = os.environ.get(FILE)
    return Path(raw) if raw and os.environ.get("MANTLE_RUN_ID") else None


def _compact(points: list[dict[str, Any]]) -> list[list[Any]]:
    """``[step, at, {key: value}]`` instead of one object per number."""
    rows: list[list[Any]] = []
    for p in points:
        if not rows or rows[-1][0] != p["step"] or rows[-1][1] != p["at"]:
            rows.append([p["step"], p["at"], {}])
        rows[-1][2][p["key"]] = p["value"]
    return rows


class FileTransport:
    """``(method, path, body) -> (status, reply)``: writes what is sent, answers what is asked."""

    def __init__(self, file: Path) -> None:
        self.file = file
        self._lock = threading.Lock()
        try:
            found = json.loads(file.with_name("run-context.json").read_text("utf-8"))
        except (OSError, ValueError):
            found = {}
        self.context: dict[str, Any] = found if isinstance(found, dict) else {}

    def write(self, kind: str, body: Any) -> bool:
        line = json.dumps({"p": kind, "b": body}, allow_nan=False).encode() + b"\n"
        if len(line) > MAX_LINE:
            return False
        with self._lock:
            # One write to the end of the file: other processes of the same run may do so too.
            descriptor = os.open(str(self.file), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(descriptor, line)
            finally:
                os.close(descriptor)
        return True

    def __call__(self, method: str, where: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        target = urlsplit(where)
        if method == "GET":
            return self._answer(target.path, parse_qs(target.query))
        body = body or {}
        if target.path == "/v1/research/events":
            events = body.get("events", [])
            return (200, []) if all([self.write("event", e) for e in events]) else (413, None)
        found = _EXPERIMENT.fullmatch(target.path) or _RUN.fullmatch(target.path)
        kind = _KINDS.get((method, found[1])) if found else None
        if kind is None:
            return 404, None
        if kind == "metrics":
            points = body.get("points", [])
            if not points:
                return 200, {}  # That the command runs is known without it.
            return (200, {}) if self.write(kind, _compact(points)) else (413, None)
        return (201 if kind == "results" else 200, {}) if self.write(kind, body) else (413, None)

    def _answer(self, where: str, query: dict[str, list[str]]) -> tuple[int, Any]:
        """What the server put beside the file when it started this command."""
        said = self.context
        if where == "/v1/research/resolve":
            return 200, {"variant_id": said.get("variant_id")}  # Linked when it was started.
        if where == "/v1/research/stop-rules":
            return 200, said.get("stop_rules", [])
        if where == "/v1/research/baselines":
            return 200, said.get("baselines", [])
        if _REFERENCE.fullmatch(where):
            series = said.get("parent", {}).get(query.get("metric", [""])[0], {})
            return 200, {"value": series.get(query.get("step", [""])[0])}
        if _EXPERIMENT.fullmatch(where):
            return 200, {"project": said.get("project", ""), "name": said.get("name", "")}
        return 404, None

    def stop(self) -> str | None:
        """Why the run is asked to stop, when it is."""
        try:
            said = json.loads(self.file.with_name("run-stop.json").read_text("utf-8"))
        except (OSError, ValueError):
            return None
        return str(said.get("reason") or "已请求停止") if isinstance(said, dict) else None
