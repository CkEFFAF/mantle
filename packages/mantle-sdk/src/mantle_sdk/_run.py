"""The run object, its background sender and the module-level helpers."""

from __future__ import annotations

import atexit
import json
import logging
import math
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from functools import lru_cache
from http import HTTPStatus
from types import TracebackType
from typing import Any, Callable  # Python 3.8 cannot subscript the one in collections.abc

_LOG = logging.getLogger("mantle_sdk")

Transport = Callable[[str, str, "dict[str, Any] | None"], "tuple[int, Any]"]
"""(method, path, body) -> (status, decoded JSON); raises OSError when unreachable."""

FLUSH_EVERY_S = 2.0
HEARTBEAT_EVERY_S = 60.0
BATCH = 1000
BUFFER_LIMIT = 200_000
_TERMINAL = ("finished", "failed", "crashed")
_OPS: dict[str, Callable[[float, float], bool]] = {
    ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b,
    "<=": lambda a, b: a <= b,
    "<": lambda a, b: a < b,
    "==": lambda a, b: abs(a - b) <= 1e-9,
}


class MantleError(RuntimeError):
    pass


def http_transport(url: str, token: str, timeout_s: float = 15.0) -> Transport:
    from . import __version__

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
                "User-Agent": f"mantle-sdk/{__version__}",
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


_NOT_IN_KEYS = re.compile(r"[^A-Za-z0-9_./-]")
_RANKS = ("RANK", "SLURM_PROCID", "OMPI_COMM_WORLD_RANK", "PMI_RANK", "LOCAL_RANK")
_EPOCHS = ("epochs", "num_epochs", "max_epochs", "n_epochs", "total_epochs", "max_epoch")


def metric_key(name: str) -> str:
    """``name`` as Mantle stores it: ``mR@50`` becomes ``mR_50``."""
    key = _NOT_IN_KEYS.sub("_", name.strip())[:128]
    return key if key and key[0] not in "./-" else ("_" + key)[:128]


def _epochs(config: Mapping[str, Any] | None) -> int | None:
    """How many epochs a configuration asks for, also one level down (``train.epochs``)."""
    if not isinstance(config, Mapping):
        return None
    for part in (config, *(v for v in config.values() if isinstance(v, Mapping))):
        for key, value in part.items():
            if str(key).lower() in _EPOCHS and type(value) is int and value > 0:
                return value
    return None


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
        existing: str | None = None,
        keep: bool = False,
    ) -> None:
        """``keep``: only add to the ``existing`` run; its name, config and notes stay."""
        from ._research import redact

        self._send = transport
        body = {
            "name": name,
            "config": redact(dict(config or {})),
            "tags": list(tags or []),
            "notes": notes,
        }
        if existing:
            # The queue worker already created this run (MANTLE_RUN_ID): attach to it instead of
            # creating a second experiment, so the supervisor's events and the script's metrics meet.
            from uuid import UUID

            try:
                existing = str(UUID(existing))
            except ValueError:
                raise MantleError("Invalid run id") from None
            status, reply = self._call(
                "GET" if keep else "PATCH",
                f"/v1/experiments/{existing}",
                None if keep else body,
                attempts=3,
            )
            if status != 200:
                raise MantleError(f"Could not attach to the run ({status}): {_message(status)}")
        else:
            status, reply = self._call(
                "POST",
                "/v1/experiments",
                {"project": project, **body, "host": socket.gethostname()[:255]},
            )
            if status != 201:
                hint = "Check experiments.write permission" if status == 403 else _message(status)
                raise MantleError(f"Could not create the experiment ({status}): {hint}")
        self.id: str = existing or reply["id"]
        self.project = reply["project"] if keep else project
        self.name = reply["name"] if keep else name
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
        self.events: Any = None
        self.variant_id: str | None = None
        self._expects: list[dict[str, Any]] = []
        self._nonfinite: set[str] = set()
        self._rules: Any = None
        self._best: dict[str, dict[str, Any]] = {}
        self._epochs = _epochs(config)
        self._at: tuple[int, int | None] | None = None
        self._due: dict[str, Any] | None = None
        self._cooperative = False
        self._stop_seen = 0.0
        self._asked_to_stop: str | None = None
        self._end_reason = "finished"
        self._end_note = ""
        self._stop_rule_id: str | None = None
        """Research events (``mantle_sdk._research.Events``) when ``init`` got a scope."""
        self.goal: dict[str, Any] | None = None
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
            except OSError:
                if attempt == attempts - 1:
                    raise MantleError("Mantle is unreachable") from None
            else:
                if status < 500 and status != 429:
                    return status, reply
                if attempt == attempts - 1:
                    return status, reply
            time.sleep(delay)
            delay = min(delay * 2, 10.0)
        raise AssertionError("unreachable")

    def log(
        self,
        values: Mapping[str, Any],
        step: int | None = None,
        *,
        at: Mapping[str, float] | None = None,
    ) -> None:
        """Record scalar values at a step (by default one more than the last step).

        ``at`` adds positions on other axes (``{"epoch": 3}``); they are recorded as values at the
        same step, so boards can use them as an x-axis or pick a point by them.
        """
        if self.status != "running":
            raise MantleError("The run has finished")
        self._stop_if_asked()
        if at:
            values = {**{k: v for k, v in at.items() if k != "step"}, **values}
            if step is None and isinstance(at.get("step"), int):
                step = int(at["step"])
        if step is None:
            step = self._step
        if step < 0:
            raise ValueError("step must be >= 0")
        self._step = max(self._step, step + 1)
        stamp = _now()
        points = []
        flat = {metric_key(key): value for key, value in _flatten(values).items()}
        for key, value in flat.items():
            if not math.isfinite(value):
                self._skipped += 1
                continue
            points.append({"key": key, "step": step, "value": value, "at": stamp})
        with self._lock:
            self._pending.extend(points)
            while len(self._pending) > BUFFER_LIMIT:
                self._pending.popleft()
                self._dropped += 1
            full = len(self._pending) >= BATCH
        if full:
            self._wake.set()
        if "epoch" in flat and flat["epoch"] >= 0 and math.isfinite(flat["epoch"]):
            self.progress(int(flat["epoch"]))
        self._after_log(step, flat)

    def log_result(
        self,
        key: str,
        kind: str,
        payload: Mapping[str, Any],
        at: Mapping[str, float] | None = None,
    ) -> None:
        """Send one labelled array or table (m32 §4.19). Needs a run linked to a project."""
        item = {"key": key, "kind": kind, "at": dict(at or {}), "payload": dict(payload)}
        status, _ = self._call(
            "POST", f"/v1/research/runs/{self.id}/results", {"items": [item]}, attempts=3
        )
        if status != 201:
            _LOG.warning("Mantle refused a result (%s): %s", status, _message(status))

    def log_parts(
        self,
        metric: str,
        parts: Mapping[Any, Any],
        step: int | None = None,
        *,
        total: int | None = None,
    ) -> None:
        """What a metric is the mean of: ``{part: (value, samples)}``, in the unit of the metric.

        With it Mantle knows which parts rest on too few samples and what each one weighs.
        ``total`` is how many parts the mean is over, when not all of them are given.
        """
        key = "parts/" + metric_key(metric.replace("@", "_"))
        rows: list[list[Any]] = []
        for name, given in parts.items():
            value, count = given
            value, count = float(value), int(count)
            if count < 0 or not math.isfinite(value):
                raise ValueError("Give (value, samples) for each part")
            rows.append([str(name)[:120], value, count])
        whole = len(rows) if total is None else int(total)
        if not rows or whole < len(rows) or len(rows) > 2000:
            raise ValueError("Give between 1 and 2000 parts, and no fewer in total")
        at = {"step": max(self._step - 1, 0) if step is None else int(step)}
        payload = {"columns": ["part", "value", "n"], "rows": rows, "meta": {"total": whole}}
        self.log_result(key, "table", payload, at)

    def capture(
        self, key: str, value: Any, *, at: Mapping[str, float] | None = None, labels: Any = None
    ) -> None:
        """Record ``value`` with its type inferred: number, labelled array, table, or a dict of them."""
        from ._capture import RunSink, emit

        axes = None
        if labels is not None:
            axes = [labels] * 4 if labels and isinstance(labels[0], str) else list(labels)
        emit(RunSink(self), key, value, at, axes)

    def log_array(
        self,
        key: str,
        values: Any,
        *,
        axes: list[Mapping[str, Any]] | None = None,
        at: Mapping[str, float] | None = None,
    ) -> None:
        """A labelled N-D array: ``axes=[{"name": "true", "labels": [...]}, {"name": "pred"}]``."""
        from ._capture import infer

        kind, payload = infer(values, [a.get("labels") for a in axes] if axes else None)
        if kind != "array":
            raise ValueError("values must be a numeric (nested) sequence")
        if axes:
            payload["axes"] = [
                {**p, **{k: v for k, v in a.items() if k in ("name", "labels")}}
                for p, a in zip(payload["axes"], axes)
            ]
        self.log_result(key, "array", payload, at)

    def log_table(
        self,
        key: str,
        rows: Any,
        *,
        columns: list[str] | None = None,
        at: Mapping[str, float] | None = None,
    ) -> None:
        """A table from a list of dicts, a DataFrame, or ``rows`` with ``columns``."""
        from ._capture import _cell, infer

        if columns is not None:
            payload = {"columns": list(columns), "rows": [[_cell(c) for c in r] for r in rows]}
        else:
            kind, payload = infer(rows)
            if kind != "table":
                raise ValueError("rows must be a list of dicts or a mixed DataFrame")
        self.log_result(key, "table", payload, at)

    def summary(self, values: Mapping[str, Any]) -> None:
        """Set summary values shown with the run (merged into the latest metric values)."""
        body = json.loads(json.dumps(dict(values), default=str))
        status, _ = self._call("PATCH", self._path, {"summary": body}, attempts=3)
        if status != 200:
            raise MantleError(f"Could not set the summary ({status}): {_message(status)}")

    def flush(self, *, strict: bool = False) -> bool:
        """Send every buffered point now; False if some could not be sent."""
        due, self._due = self._due, None
        if due is not None:
            with suppress(MantleError):
                self._call("PATCH", self._path, {"summary": {"_progress": due}})
        while True:
            with self._lock:
                batch = [self._pending.popleft() for _ in range(min(BATCH, len(self._pending)))]
            if not batch:
                return True
            try:
                status, _ = self._call(
                    "POST", f"{self._path}/metrics", {"points": batch}, attempts=3
                )
            except MantleError:
                status = 0
            if status == 200:
                self._last_sent = time.monotonic()
                continue
            if status in (0, 429) or status >= 500:
                with self._lock:  # Keep them for the next try.
                    self._pending.extendleft(reversed(batch))
                return False
            if strict:
                raise MantleError(f"Mantle refused {len(batch)} points ({status})")
            with self._lock:
                self._dropped += len(batch)
            _LOG.warning("Mantle refused %d points (%s): %s", len(batch), status, _message(status))

    def attach(
        self,
        *,
        scope: str,
        variant: str | None = None,
        config: Mapping[str, Any] | None = None,
        seed: int | None = None,
        data: Mapping[str, Any] | None = None,
        goal: Mapping[str, Any] | None = None,
        split: Mapping[str, Any] | None = None,
        snapshot: bool = True,
    ) -> None:
        """Link this run to a research variant and send the snapshot (m32 §7.1)."""
        from . import _research

        queue_item = os.environ.get("MANTLE_QUEUE_ITEM") or None
        variant_id = None
        if variant:
            variant_id = _research.resolve(self._send, variant, scope)["variant_id"]
        self.variant_id = variant_id
        body = {
            "variant_id": variant_id,
            "queue_item_id": queue_item,
            "snapshot": _research.snapshot(
                config, seed=seed, data=data, split=split, full=snapshot
            ),
            "launched_by": {"kind": "user", "via": "queue" if queue_item else "sdk"},
        }
        status, _ = self._call("PUT", f"/v1/research/runs/{self.id}", body, attempts=3)
        if status != 200:
            raise MantleError(f"Could not register the run ({status}): {_message(status)}")
        self.goal = dict(goal) if goal else None
        if goal and isinstance(goal.get("metric"), str):
            self.goal = {**goal, "metric": metric_key(goal["metric"])}
            self.track(goal["metric"], "min" if goal.get("direction") == "min" else "max")
        self.events = _research.Events(self._send, scope, self.id, queue_item=queue_item)
        self.events.replay()
        self.events.emit("exp.run.started", {"variant": variant})

    # What happens in a training ----------------------------------------------------------------
    # All of it is an event on the run's timeline in Mantle. The project's rules decide what
    # follows from one: a notice, a retry, a stop, a bot that looks.
    def _emit(self, kind: str, payload: Mapping[str, Any], **extra: Any) -> None:
        """Telling Mantle must never end a training."""
        if self.events is not None:
            try:
                self.events.emit(kind, {k: v for k, v in payload.items() if v is not None}, **extra)
            except (MantleError, OSError, ValueError):
                _LOG.warning("Event %s not sent", kind)

    def progress(self, done: int, total: int | None = None, unit: str = "epoch") -> None:
        """How far the training is. ``log`` does this itself for a value called ``epoch``."""
        total = total or (self._epochs if unit == "epoch" else None)
        if self._at == (done, total):
            return
        self._at = (done, total)
        self._due = {"done": int(done), "total": total, "unit": unit[:20], "at": _now()}

    def track(
        self, metric: str, direction: str = "max", *, patience: int = 0, then: str = "event"
    ) -> None:
        """Say ``exp.run.best`` whenever ``metric`` gets better. The goal metric is tracked.

        With ``patience`` it is told once when that many values in a row were no better, and again
        after the next best one: as ``exp.run.plateau``, and with ``then="ask"`` or ``"alert"`` to
        the bot or the owner too. The training goes on.
        """
        if direction not in ("max", "min"):
            raise ValueError("direction must be max or min")
        if patience < 0 or then not in ("event", "ask", "alert"):
            raise ValueError("patience must be >= 0 and then event, ask or alert")
        self._best[metric_key(metric)] = {
            "direction": direction,
            "value": None,
            "step": None,
            "patience": patience,
            "then": then,
            "waited": 0,
        }

    def _plateau(self, metric: str, best: Mapping[str, Any], step: int) -> None:
        waited, value, at = best["waited"], best["value"], best["step"]
        self._emit(
            "exp.run.plateau",
            {"metric": metric, "waited": waited, "value": value, "best_step": at, "step": step},
        )
        if best["then"] != "event":
            say = self.ask if best["then"] == "ask" else self.alert
            say(f"{metric} 连续 {waited} 次没有变好，最好 {value:.4g}（第 {at} 步）", step=step)

    def best(self, metric: str) -> tuple[float, int] | None:
        """The best value of a tracked metric so far, and its step."""
        found = self._best.get(metric_key(metric))
        return None if not found or found["value"] is None else (found["value"], found["step"])

    def evaluated(
        self, name: str, metrics: Mapping[str, Any], step: int | None = None, **details: Any
    ) -> None:
        """The result of an evaluation: metrics under ``name/`` and one event with all of them."""
        flat = _flatten(metrics)
        step = max(self._step - 1, 0) if step is None else step
        self.log({f"{name}/{key}": value for key, value in flat.items()}, step=step)
        shown = {metric_key(k): v for k, v in list(flat.items())[:40] if math.isfinite(v)}
        self._emit(
            "exp.run.evaluated", {**details, "name": name[:60], "step": step, "metrics": shown}
        )

    def artifact(self, path: str, name: str = "", kind: str = "file", note: str = "") -> None:
        """A file this run made. It stays where it is; Mantle keeps the path."""
        try:
            size = os.path.getsize(path)
        except OSError:
            size = None
        self._emit(
            "exp.run.artifact",
            {
                "path": os.path.abspath(path)[:500],
                "name": (name or os.path.basename(path))[:120],
                "artifact": kind[:40],
                "note": note[:300] or None,
                "bytes": size,
            },
        )

    @contextmanager
    def phase(self, name: str, step: int | None = None) -> Iterator[None]:
        """Time a part of the training: ``with run.phase("eval"): ...``"""
        begun, ok = time.monotonic(), False
        try:
            yield
            ok = True
        finally:
            seconds = round(time.monotonic() - begun, 3)
            self._emit(
                "exp.run.phase", {"name": name[:60], "step": step, "seconds": seconds, "ok": ok}
            )

    def resumed(self, step: int, checkpoint: str = "") -> None:
        """The training goes on from ``checkpoint``."""
        self._step = max(self._step, step)
        self._emit("exp.run.resumed", {"step": step, "checkpoint": checkpoint[:500] or None})

    def note(self, text: str, step: int | None = None) -> None:
        """A remark on the timeline."""
        self._emit("exp.run.note", {"text": text[:500], "step": step})

    def alert(self, text: str, level: str = "warn", step: int | None = None) -> None:
        """Tell the owner. ``level`` is info, warn or error."""
        if level not in ("info", "warn", "error"):
            raise ValueError("level must be info, warn or error")
        self._emit("exp.run.alert", {"text": text[:500], "level": level, "step": step})

    def ask(self, text: str, step: int | None = None) -> None:
        """Something needs judgement: the bot that started this run is woken with ``text``.

        The training goes on meanwhile. For what a rule can decide, use ``expect`` or stop rules.
        """
        self._emit("exp.run.attention", {"text": text[:500], "step": step})

    def look_at(self, *epochs: int) -> None:
        """Wake the bot at these epochs, to judge whether going on is worth the GPU.

        ``run.look_at(40, 55, 70)``: around where this kind of training usually converges. Mantle
        keeps them and does the waking, so the script only has to report its epoch. They replace
        what the owner set for every training; without any, this one is never looked at so.
        """
        if any(type(n) is not int or n <= 0 for n in epochs) or len(set(epochs)) > 12:
            raise ValueError("look_at takes up to 12 epochs, each a positive integer")
        try:
            self.summary({"_look_at": sorted(set(epochs))})
        except MantleError:
            _LOG.warning("look_at not sent")

    def should_stop(self) -> str | None:
        """Why the owner, a rule or a bot asked this run to stop, or ``None``.

        A script that asks here stops by itself; otherwise the next ``log`` raises
        ``StopRequested``.
        """
        self._cooperative = True
        return self._stop_reason()

    def _stop_reason(self) -> str | None:
        from ._local import FileTransport

        if (
            self._asked_to_stop is None
            and isinstance(self._send, FileTransport)
            and time.monotonic() - self._stop_seen >= 1
        ):
            self._stop_seen = time.monotonic()
            self._asked_to_stop = self._send.stop()
        return self._asked_to_stop

    def _stop_if_asked(self) -> None:
        if self._cooperative or (reason := self._stop_reason()) is None:
            return
        from ._client import StopRequested

        try:
            self.finish(status="stopped", reason="stopped_by_user", note=reason)
        except MantleError:
            _LOG.warning("Run end not recorded")
        raise StopRequested({"name": reason, "asked": True})

    def stage(
        self, name: str, step: int | None = None, metrics: Mapping[str, Any] | None = None
    ) -> None:
        """Mark a stage (``warmup_done``, ``epoch_10``) with a metric snapshot."""
        self._emit(
            "exp.run.stage", {"stage": name[:60], "step": step, "metrics": _flatten(metrics or {})}
        )

    def expect(
        self,
        metric: str,
        actual: float | None = None,
        *,
        at_step: int | None = None,
        op: str = ">=",
        value: float | None = None,
        ref: str | None = None,
        margin: float = 0.0,
        name: str | None = None,
        at_least: float | None = None,
        at_most: float | None = None,
    ) -> bool:
        """Stage checks (m32 §7.5).

        Declarative: ``expect("val/mR@50", at_step=15, op=">=", ref="parent", margin=-0.5)`` is
        checked when ``log`` reaches the step; ``ref`` is ``parent`` or ``baseline:B-02``, otherwise
        ``value`` is the fixed target. Immediate: ``expect("loss", 1.7, at_most=2.0)``.
        Sends ``exp.run.check`` and returns whether it passed (True while pending).
        """
        if op not in _OPS:
            raise ValueError(f"op must be one of {sorted(_OPS)}")
        metric = metric_key(metric)
        if at_step is not None and actual is None:
            self._expects.append(
                {
                    "metric": metric,
                    "step": at_step,
                    "op": op,
                    "value": value,
                    "ref": ref,
                    "margin": margin,
                    "name": name or metric,
                }
            )
            return True
        if actual is None:
            raise ValueError("Give actual= or at_step=")
        if at_least is None and at_most is None and value is None and ref is None:
            raise ValueError("Give a bound, value= or ref=")
        if at_least is not None or at_most is not None:
            ok = (at_least is None or actual >= at_least) and (at_most is None or actual <= at_most)
            self._send_check(name or metric, ok, actual, {"at_least": at_least, "at_most": at_most})
            return ok
        return self._check(
            {
                "metric": metric,
                "step": None,
                "op": op,
                "value": value,
                "ref": ref,
                "margin": margin,
                "name": name or metric,
            },
            actual,
        )

    def _reference(self, ref: str | None, metric: str, step: int | None) -> float | None:
        from ._client import Client

        client = Client(self._send, self.events.scope if self.events is not None else None)
        try:
            if ref == "parent":
                if not self.variant_id or step is None:
                    return None
                return client.reference(self.variant_id, metric, step)
            if ref and ref.startswith("baseline:"):
                code = ref.split(":", 1)[1]
                for baseline in client.baselines():
                    if baseline.get("code") == code:
                        found = baseline.get("metrics", {}).get(metric)
                        return float(found) if isinstance(found, (int, float)) else None
        except MantleError:
            return None
        return None

    def _check(self, spec: dict[str, Any], actual: float) -> bool:
        target = (
            spec["value"]
            if spec["ref"] is None
            else self._reference(spec["ref"], spec["metric"], spec["step"])
        )
        if target is None:
            self._send_check(
                spec["name"], None, actual, {"ref": spec["ref"], "reason": "no reference value"}
            )
            return True
        goal = float(target) + float(spec["margin"] or 0)
        ok = _OPS[spec["op"]](actual, goal)
        self._send_check(
            spec["name"],
            ok,
            actual,
            {
                "op": spec["op"],
                "target": goal,
                "ref": spec["ref"] or "value",
                "delta": actual - float(target),
                "step": spec["step"],
            },
        )
        return ok

    def _send_check(
        self, name: str, ok: bool | None, actual: float, extra: Mapping[str, Any]
    ) -> None:
        result = "skip" if ok is None else ("pass" if ok else "fail")
        self._emit(
            "exp.run.check",
            {"rule": name[:60], "result": result, "actual": actual, **dict(extra)},
        )

    def _after_log(self, step: int, flat: Mapping[str, float]) -> None:
        if self.events is None:
            return
        for key, value in flat.items():
            if not math.isfinite(value) and key not in self._nonfinite:
                self._nonfinite.add(key)
                self._emit("exp.run.nonfinite", {"metric": key[:128], "step": step})
        for key, best in self._best.items():
            value = flat.get(key, math.nan)
            before, up = best["value"], best["direction"] == "max"
            if math.isfinite(value) and (
                before is None or (value > before if up else value < before)
            ):
                best.update(value=value, step=step, waited=0)
                self._emit(
                    "exp.run.best",
                    {"metric": key, "value": value, "step": step, "previous": before},
                )
            elif key in flat and before is not None:
                best["waited"] += 1
                if best["waited"] == best["patience"]:
                    self._plateau(key, best, step)
        due = [e for e in self._expects if e["step"] == step and e["metric"] in flat]
        for spec in due:
            self._expects.remove(spec)
            value = flat[spec["metric"]]
            if math.isfinite(value):
                self._check(spec, value)
        if self._rules is not None:
            self._rules.check(self, step, flat)

    def event(self, name: str, payload: Mapping[str, Any] | None = None) -> None:
        """Anything else, by a name of your own. Rules can match it by ``name``."""
        self._emit("exp.run.custom", {**dict(payload or {}), "name": name[:60]})

    def checkpoint(
        self, path: str, step: int, kind: str = "periodic", sha256: str | None = None
    ) -> None:
        body: dict[str, Any] = {"path": path[:500], "step": step, "kind": kind}
        if sha256:
            body["sha256"] = sha256
        status, _ = self._call("POST", f"/v1/research/runs/{self.id}/checkpoints", body, attempts=3)
        if status != 200:
            _LOG.warning("Checkpoint not recorded (%s): %s", status, _message(status))
            return
        self._emit("exp.run.checkpoint", {"path": path[:500], "step": step, "checkpoint": kind})

    def report_error(self, payload: Mapping[str, Any]) -> None:
        self._emit("exp.run.error", payload)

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

    def finish(
        self,
        status: str = "finished",
        timeout_s: float = 30.0,
        *,
        reason: str | None = None,
        note: str = "",
        stop_rule_id: str | None = None,
    ) -> None:
        """Send what is left and close the run.

        ``status="stopped"`` with ``reason="stopped_by_user"`` (and a ``note``) records that the
        script stopped on purpose; the experiment itself is stored as ``finished``.
        """
        if self.status != "running":
            return
        if status == "stopped":
            reason = reason or "stopped_by_user"
            status = "finished"
        if status not in _TERMINAL:
            raise ValueError(f"status must be one of {_TERMINAL} or 'stopped'")
        self._end_reason = reason or status
        self._end_note = note[:2000]
        self._stop_rule_id = stop_rule_id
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
        if self.events is not None:
            # PATCH also closes legacy research runs. Persist a precise stop
            # reason first so that its generic status cannot win the race.
            try:
                end: dict[str, Any] = {"reason": self._end_reason, "note": self._end_note}
                if self._stop_rule_id:
                    end["stop_rule_id"] = self._stop_rule_id
                self._call("POST", f"/v1/research/runs/{self.id}/end", end, attempts=3)
            except (MantleError, OSError):
                _LOG.warning("Run end not recorded")
        code, _ = self._call("PATCH", self._path, body, attempts=3)
        if code == 422 and "summary" in body:
            # Optional SDK counters may no longer fit in the merged summary.
            _LOG.warning("SDK counters rejected, sending the final status separately")
            code, _ = self._call("PATCH", self._path, {"status": status}, attempts=3)
        if code != 200:
            raise MantleError(f"Could not finish the run ({code}): {_message(code)}")
        self.status = status
        if self.events is not None:
            try:
                if self._end_reason.startswith("stopped"):
                    self.events.emit(
                        "exp.run.stopped",
                        {
                            "end_reason": self._end_reason,
                            "rule_id": self._stop_rule_id,
                            "note": self._end_note[:300],
                        },
                    )
                self.events.emit(
                    "exp.run.finished",
                    {"status": status, "end_reason": self._end_reason},
                    goal=self.goal,
                )
            except (MantleError, OSError):
                _LOG.warning("Run end not recorded")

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
    """Takes every call and does nothing."""

    id = None
    status = "running"
    events: Any = None
    """Set in the other processes of a distributed training: only their errors are told."""

    def log(self, values: Mapping[str, Any], step: int | None = None, **kwargs: object) -> None:
        return None

    def summary(self, values: Mapping[str, Any]) -> None:
        return None

    def log_result(self, *args: object, **kwargs: object) -> None:
        return None

    def log_parts(self, *args: object, **kwargs: object) -> None:
        return None

    def capture(self, *args: object, **kwargs: object) -> None:
        return None

    def log_array(self, *args: object, **kwargs: object) -> None:
        return None

    def log_table(self, *args: object, **kwargs: object) -> None:
        return None

    def flush(self) -> bool:
        return True

    def finish(self, status: str = "finished", timeout_s: float = 30.0) -> None:
        self.status = status

    def stage(self, *args: object, **kwargs: object) -> None:
        return None

    progress = track = evaluated = artifact = resumed = note = alert = ask = look_at = stage

    def best(self, metric: str) -> None:
        return None

    def should_stop(self) -> None:
        return None

    @contextmanager
    def phase(self, name: str, step: int | None = None) -> Iterator[None]:
        yield

    def report_error(self, payload: Mapping[str, Any]) -> None:
        if self.events is not None:
            try:
                self.events.emit("exp.run.error", payload)
            except (MantleError, OSError, ValueError):
                _LOG.warning("Error event not sent")

    def expect(self, *args: object, **kwargs: object) -> bool:
        return True

    def event(self, *args: object, **kwargs: object) -> None:
        return None

    def checkpoint(self, *args: object, **kwargs: object) -> None:
        return None

    def __enter__(self) -> "_Disabled":
        return self

    def __exit__(self, *args: object) -> None:
        self.finish()


def _message(status: int) -> str:
    # Never echo backend response text or transport exceptions into CLI output or logs.
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Request failed"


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
    scope: str | None = None,
    variant: str | None = None,
    seed: int | None = None,
    data: Mapping[str, Any] | None = None,
    goal: Mapping[str, Any] | None = None,
    split: Mapping[str, Any] | None = None,
    snapshot: bool = True,
    stop_rules: Any = "auto",
    required: bool = True,
) -> "Run | _Disabled":
    """Start an experiment and make it the current run for ``log`` and ``finish``.

    With a research scope (``scope=`` or ``MANTLE_SCOPE``) the run is linked to ``variant``
    (or ``MANTLE_VARIANT``), the snapshot is sent, stop rules are fetched (``"auto"``), and stage
    checks, checkpoints and events become available.

    In a command Mantle started (0023 §5) nothing has to be configured: the run it recorded goes
    on, and no address or token is needed. ``required=False`` lets the same script run elsewhere
    without Mantle. Of a distributed training only the first process logs.
    """
    global run
    if run is not None and run.status == "running":
        run.finish()
    if os.environ.get("MANTLE_MODE", "").lower() == "disabled":
        run = _Disabled()
        return run
    from . import _local

    here = _local.path() if transport is None and not (url or token) else None
    rank = next((os.environ[k] for k in _RANKS if os.environ.get(k)), "0")
    quiet = here is not None and rank.isdigit() and int(rank) > 0
    if here is not None:
        transport = _local.FileTransport(here)
        scope = scope or os.environ.get("MANTLE_SCOPE")
        variant = os.environ.get("MANTLE_VARIANT") or variant
    if quiet:
        from ._research import Events

        run = _Disabled()
        if scope:
            run.events = Events(transport, scope, os.environ.get("MANTLE_RUN_ID"))  # type: ignore[arg-type]
        _install_hooks()
        return run
    if transport is None:
        url = url or os.environ.get("MANTLE_URL")
        token = token or os.environ.get("MANTLE_TOKEN")
        if (not url or not token) and not required:
            _LOG.warning("Mantle is not set up here: this run is not recorded")
            run = _Disabled()
            return run
        if not url or not token:
            raise MantleError("Set MANTLE_URL and MANTLE_TOKEN, or pass url= and token=")
        transport = http_transport(url, token)
    name = name or f"{project}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    run = Run(
        transport,
        project=project,
        name=name,
        config=config,
        tags=tags,
        notes=notes,
        existing=os.environ.get("MANTLE_RUN_ID") or None,
    )
    scope = scope or os.environ.get("MANTLE_SCOPE")
    variant = variant or os.environ.get("MANTLE_VARIANT") or None
    if scope:
        run.attach(
            scope=scope,
            variant=variant,
            config=config,
            seed=seed,
            data=data,
            goal=goal,
            split=split,
            snapshot=snapshot,
        )
        if stop_rules != "off":
            from ._rules import StopRules

            run._rules = StopRules.load(run, stop_rules)
        elif run.events is not None:
            run.events.emit("exp.run.custom", {"name": "stop_rules_off"})
        from ._core import send

        send(run)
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


def stage(name: str, step: int | None = None, metrics: Mapping[str, Any] | None = None) -> None:
    current().stage(name, step, metrics)


def progress(done: int, total: int | None = None, unit: str = "epoch") -> None:
    current().progress(done, total, unit)


def track(metric: str, direction: str = "max", *, patience: int = 0, then: str = "event") -> None:
    current().track(metric, direction, patience=patience, then=then)


def expect(metric: str, actual: float | None = None, **bounds: Any) -> bool:
    return current().expect(metric, actual, **bounds)


def evaluated(
    name: str, metrics: Mapping[str, Any], step: int | None = None, **details: Any
) -> None:
    current().evaluated(name, metrics, step, **details)


def parts(
    metric: str,
    values: Mapping[Any, Any],
    step: int | None = None,
    *,
    total: int | None = None,
) -> None:
    """What ``metric`` is the mean of: ``{part: (value, samples)}``."""
    current().log_parts(metric, values, step, total=total)


def checkpoint(path: str, step: int, kind: str = "periodic", sha256: str | None = None) -> None:
    current().checkpoint(path, step, kind, sha256)


def artifact(path: str, name: str = "", kind: str = "file", note: str = "") -> None:
    current().artifact(path, name, kind, note)


def phase(name: str, step: int | None = None) -> Any:
    return current().phase(name, step)


def resumed(step: int, checkpoint: str = "") -> None:
    current().resumed(step, checkpoint)


def note(text: str, step: int | None = None) -> None:
    current().note(text, step)


def alert(text: str, level: str = "warn", step: int | None = None) -> None:
    current().alert(text, level, step)


def ask(text: str, step: int | None = None) -> None:
    current().ask(text, step)


def look_at(*epochs: int) -> None:
    current().look_at(*epochs)


def event(name: str, payload: Mapping[str, Any] | None = None) -> None:
    current().event(name, payload)


def should_stop() -> str | None:
    return current().should_stop()


def finish(status: str = "finished") -> None:
    if run is not None:
        run.finish(status)


@lru_cache(maxsize=None)
def _install_hooks() -> None:
    previous = sys.excepthook

    def on_error(
        kind: type[BaseException], error: BaseException, trace: TracebackType | None
    ) -> None:
        if run is not None and run.status == "running" and not _asked(error):
            from ._research import error_payload

            run.report_error(error_payload(kind, error, trace))
        if run is not None and run.status == "running":
            _finish_on_exit(run, "failed")
        previous(kind, error, trace)

    sys.excepthook = on_error

    def _asked(error: BaseException) -> bool:
        from ._client import StopRequested

        return isinstance(error, StopRequested)

    def on_exit() -> None:
        if run is not None and run.status == "running":
            _finish_on_exit(run, "finished")

    atexit.register(on_exit)


def _finish_on_exit(current_run: Run | _Disabled, status: str) -> None:
    try:
        current_run.finish(status)
    except MantleError as error:
        _LOG.warning("Run status could not be saved: %s", error)
