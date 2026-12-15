"""The run object, its background sender and the module-level helpers."""

import atexit
import json
import logging
import math
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from functools import cache
from types import TracebackType
from typing import Any

_LOG = logging.getLogger("mantle_sdk")

Transport = Callable[[str, str, "dict[str, Any] | None"], "tuple[int, Any]"]
"""(method, path, body) -> (status, decoded JSON); raises OSError when unreachable."""

FLUSH_EVERY_S = 2.0
HEARTBEAT_EVERY_S = 60.0
BATCH = 1000
BUFFER_LIMIT = 200_000
_TERMINAL = ("finished", "failed", "crashed")


class MantleError(RuntimeError):
    pass


def http_transport(url: str, token: str, timeout_s: float = 15.0) -> Transport:
    base = url.rstrip("/")

    def send(method: str, path: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body, allow_nan=False).encode()
        request = urllib.request.Request(
            base + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "mantle-sdk/0.1",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as reply:  # noqa: S310
                raw = reply.read()
                return reply.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read()
            try:
                return error.code, json.loads(raw) if raw else None
            except ValueError:
                return error.code, None

    return send


def _flatten(values: Mapping[str, Any], prefix: str = "") -> dict[str, float]:
    flat: dict[str, float] = {}
    for key, value in values.items():
        name = f"{prefix}{key}"
        if isinstance(value, Mapping):
            flat.update(_flatten(value, name + "/"))
            continue
        if hasattr(value, "item"):  # numpy and torch scalars
            try:
                value = value.item()
            except (TypeError, ValueError):
                continue
        if isinstance(value, bool):
            value = float(value)
        if isinstance(value, (int, float)):
            flat[name] = float(value)
    return flat


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Run:
    """One experiment. Use ``init`` rather than constructing this directly."""

    def __init__(
        self,
        transport: Transport,
        *,
        project: str,
        name: str,
        config: Mapping[str, Any] | None = None,
        tags: list[str] | None = None,
        notes: str = "",
        flush_every_s: float = FLUSH_EVERY_S,
        heartbeat_every_s: float = HEARTBEAT_EVERY_S,
        background: bool = True,
    ) -> None:
        self._send = transport
        status, reply = self._call(
            "POST",
            "/v1/experiments",
            {
                "project": project,
                "name": name,
                "config": json.loads(json.dumps(dict(config or {}), default=str)),
                "tags": list(tags or []),
                "notes": notes,
                "host": socket.gethostname()[:255],
            },
        )
        if status != 201:
            raise MantleError(f"Could not create the experiment ({status}): {_message(reply)}")
        self.id: str = reply["id"]
        self.project = project
        self.name = name
        self._path = f"/v1/experiments/{self.id}"
        self._pending: deque[dict[str, Any]] = deque()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._step = 0
        self._dropped = 0
        self._skipped = 0
        self._last_sent = time.monotonic()
        self._flush_every_s = flush_every_s
        self._heartbeat_every_s = heartbeat_every_s
        self.status = "running"
        self._thread: threading.Thread | None = None
        if background:
            self._thread = threading.Thread(target=self._loop, name="mantle-sdk", daemon=True)
            self._thread.start()

    def _call(
        self, method: str, path: str, body: dict[str, Any] | None, *, attempts: int = 1
    ) -> tuple[int, Any]:
        delay = 0.5
        for attempt in range(attempts):
            try:
                status, reply = self._send(method, path, body)
            except OSError as error:
                if attempt == attempts - 1:
                    raise MantleError(f"Mantle is unreachable: {error}") from None
            else:
                if status < 500 and status != 429:
                    return status, reply
                if attempt == attempts - 1:
                    return status, reply
            time.sleep(delay)
            delay = min(delay * 2, 10.0)
        raise AssertionError("unreachable")

    def log(self, values: Mapping[str, Any], step: int | None = None) -> None:
        """Record scalar values at a step (by default one more than the last step)."""
        if self.status != "running":
            raise MantleError("The run has finished")
        if step is None:
            step = self._step
        if step < 0:
            raise ValueError("step must be >= 0")
        self._step = max(self._step, step + 1)
        at = _now()
        points = []
        for key, value in _flatten(values).items():
            if not math.isfinite(value):
                self._skipped += 1
                continue
            points.append({"key": key, "step": step, "value": value, "at": at})
        with self._lock:
            self._pending.extend(points)
            while len(self._pending) > BUFFER_LIMIT:
                self._pending.popleft()
                self._dropped += 1
            full = len(self._pending) >= BATCH
        if full:
            self._wake.set()

    def summary(self, values: Mapping[str, Any]) -> None:
        """Set summary values shown with the run (merged into the latest metric values)."""
        body = json.loads(json.dumps(dict(values), default=str))
        status, reply = self._call("PATCH", self._path, {"summary": body}, attempts=3)
        if status != 200:
            raise MantleError(f"Could not set the summary ({status}): {_message(reply)}")

    def flush(self, *, strict: bool = False) -> bool:
        """Send every buffered point now; False if some could not be sent."""
        while True:
            with self._lock:
                batch = [self._pending.popleft() for _ in range(min(BATCH, len(self._pending)))]
            if not batch:
                return True
            try:
                status, reply = self._call(
                    "POST", f"{self._path}/metrics", {"points": batch}, attempts=3
                )
            except MantleError as error:
                status, reply = 0, str(error)
            if status == 200:
                self._last_sent = time.monotonic()
                continue
            if status in (0, 429) or status >= 500:
                with self._lock:  # Keep them for the next try.
                    self._pending.extendleft(reversed(batch))
                return False
            if strict:
                raise MantleError(f"Mantle refused {len(batch)} points ({status})")
            _LOG.warning("Mantle refused %d points (%s): %s", len(batch), status, _message(reply))

    def _heartbeat(self) -> None:
        try:
            status, _ = self._call("POST", f"{self._path}/metrics", {"points": []})
        except MantleError:
            return
        if status == 200:
            self._last_sent = time.monotonic()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self._flush_every_s)
            self._wake.clear()
            if self._stop.is_set():
                return
            if not self.flush():
                continue
            if time.monotonic() - self._last_sent >= self._heartbeat_every_s:
                self._heartbeat()

    def finish(self, status: str = "finished", timeout_s: float = 30.0) -> None:
        """Send what is left and close the run with a final status."""
        if self.status != "running":
            return
        if status not in _TERMINAL:
            raise ValueError(f"status must be one of {_TERMINAL}")
        self._stop.set()
        self._wake.set()
        deadline = time.monotonic() + timeout_s
        if self._thread is not None:
            self._thread.join(timeout=max(0, deadline - time.monotonic()))
            if self._thread.is_alive():
                raise MantleError("The background sender has not finished. Retry finish().")
        while not self.flush():
            if time.monotonic() >= deadline:
                raise MantleError("Some metrics could not be sent. Retry finish().")
            time.sleep(1.0)
        body: dict[str, Any] = {"status": status}
        if self._dropped or self._skipped:
            body["summary"] = {
                "_sdk": {"dropped_points": self._dropped, "skipped_non_finite": self._skipped}
            }
        code, reply = self._call("PATCH", self._path, body, attempts=3)
        if code != 200:
            raise MantleError(f"Could not finish the run ({code}): {_message(reply)}")
        self.status = status

    def __enter__(self) -> "Run":
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if kind is None:
            self.finish()
        else:
            _finish_on_exit(self, "failed")


class _Disabled:
    id = None
    status = "running"

    def log(self, values: Mapping[str, Any], step: int | None = None) -> None:
        return None

    def summary(self, values: Mapping[str, Any]) -> None:
        return None

    def flush(self) -> bool:
        return True

    def finish(self, status: str = "finished", timeout_s: float = 30.0) -> None:
        self.status = status

    def __enter__(self) -> "_Disabled":
        return self

    def __exit__(self, *args: object) -> None:
        self.finish()


def _message(reply: Any) -> str:
    if isinstance(reply, dict):
        error = reply.get("error")
        if isinstance(error, dict):
            return str(error.get("message", ""))[:300]
    return str(reply)[:300]


run: "Run | _Disabled | None" = None


def init(
    project: str,
    name: str | None = None,
    *,
    config: Mapping[str, Any] | None = None,
    tags: list[str] | None = None,
    notes: str = "",
    url: str | None = None,
    token: str | None = None,
    transport: Transport | None = None,
) -> "Run | _Disabled":
    """Start an experiment and make it the current run for ``log`` and ``finish``."""
    global run
    if run is not None and run.status == "running":
        run.finish()
    if os.environ.get("MANTLE_MODE", "").lower() == "disabled":
        run = _Disabled()
        return run
    if transport is None:
        url = url or os.environ.get("MANTLE_URL")
        token = token or os.environ.get("MANTLE_TOKEN")
        if not url or not token:
            raise MantleError("Set MANTLE_URL and MANTLE_TOKEN, or pass url= and token=")
        transport = http_transport(url, token)
    name = name or f"{project}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    run = Run(transport, project=project, name=name, config=config, tags=tags, notes=notes)
    _install_hooks()
    return run


def current() -> "Run | _Disabled":
    """The run started by the last ``init``."""
    if run is None:
        raise MantleError("Call mantle_sdk.init() first")
    return run


def log(values: Mapping[str, Any], step: int | None = None) -> None:
    current().log(values, step)


def summary(values: Mapping[str, Any]) -> None:
    current().summary(values)


def finish(status: str = "finished") -> None:
    if run is not None:
        run.finish(status)


@cache
def _install_hooks() -> None:
    previous = sys.excepthook

    def on_error(
        kind: type[BaseException], error: BaseException, trace: TracebackType | None
    ) -> None:
        if run is not None and run.status == "running":
            _finish_on_exit(run, "failed")
        previous(kind, error, trace)

    sys.excepthook = on_error

    def on_exit() -> None:
        if run is not None and run.status == "running":
            _finish_on_exit(run, "finished")

    atexit.register(on_exit)


def _finish_on_exit(current_run: Run | _Disabled, status: str) -> None:
    try:
        current_run.finish(status)
    except MantleError as error:
        _LOG.warning("Run status could not be saved: %s", error)
