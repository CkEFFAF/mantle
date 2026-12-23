"""Experiment events: deterministic error classes, fingerprints and finish summaries (m32 §4.15; R-15).

Nothing here calls a model. Classification walks the project's own patterns first, then the
built-in table; the fingerprint hashes the class, exception type, a normalised message and the two
innermost user frames. The finish summary is computed from stored metrics only.
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.experiments_protocol import ExperimentStore
from mantle.substrate.research_events_protocol import ClassRule, Event, EventStore, InvalidEvent
from mantle.substrate.research_protocol import ResearchNotFound, ResearchStore
from mantle.substrate.research_runs_protocol import RunInfoStore, RunNotFound

RETENTION = timedelta(days=180)
_BUILTIN: tuple[tuple[str, str, str], ...] = (
    ("oom", "message", r"(?i)CUDA out of memory|OutOfMemoryError|CUBLAS_STATUS_ALLOC_FAILED"),
    ("oom", "exc_type", r"OutOfMemoryError$"),
    ("nccl", "message", r"(?i)\bNCCL\b|ProcessGroupNCCL"),
    (
        "cuda_driver",
        "message",
        r"(?i)CUDA driver|CUDA error: (an illegal|unspecified launch|device-side assert)|cudaErrorLaunchFailure",
    ),
    ("disk_full", "message", r"(?i)No space left on device|Disk quota exceeded"),
    ("file_not_found", "exc_type", r"FileNotFoundError$"),
    (
        "data_error",
        "message",
        r"(?i)DataLoader worker|Caught \w+ in DataLoader|corrupt|UnicodeDecodeError",
    ),
    ("nonfinite", "message", r"(?i)\b(nan|inf)\b.*(loss|grad)|non-finite|loss is nan"),
)
_NUM = re.compile(r"\b0x[0-9a-fA-F]+\b|\d+(\.\d+)?")
_HOME = re.compile(r"(/home/|/Users/|C:\\Users\\)[^/\\\s]+")
_QUOTED = re.compile(r"'[^']{0,200}'|\"[^\"]{0,200}\"")


def normalise(message: str) -> str:
    text = _HOME.sub(r"\1~", message.splitlines()[0] if message else "")
    text = _QUOTED.sub("<s>", text)
    return _NUM.sub("<n>", text).strip()[:300]


def classify(
    *,
    exc_type: str = "",
    message: str = "",
    stderr: str = "",
    exit_code: int | None = None,
    signal: str | None = None,
    kernel_oom: bool = False,
    extra: list[ClassRule] | tuple[ClassRule, ...] = (),
) -> str:
    fields = {"exc_type": exc_type, "message": message, "stderr": stderr}
    for rule in extra:
        try:
            if re.search(rule.pattern, fields[rule.field][-20000:]):
                return rule.err_class
        except re.error:
            continue
    if kernel_oom or (exit_code == 137 and re.search(r"(?i)out of memory|oom-kill", stderr)):
        return "oom"
    for err_class, name, pattern in _BUILTIN:
        haystack = fields[name] if name != "message" else f"{message}\n{stderr[-4000:]}"
        if haystack and re.search(pattern, haystack):
            return err_class
    if signal in ("SIGTERM", "SIGKILL") or exit_code in (137, 143, -9, -15):
        return "killed"
    if exc_type:
        return "user_code"
    return "unknown"


def fingerprint(
    err_class: str, exc_type: str, message: str, frames: list[str] | tuple[str, ...] = ()
) -> str:
    """``frames`` are ``file:function`` of user code, innermost last."""
    inner = "|".join(f.split("/")[-1] for f in list(frames)[-2:])
    raw = "\x1f".join((err_class, exc_type, normalise(message), inner))
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _clip(value: Any, limit: int = 500) -> Any:
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, dict):
        return {str(k)[:60]: _clip(v, limit) for k, v in list(value.items())[:60]}
    if isinstance(value, list):
        return [_clip(v, limit) for v in value[:60]]
    return value


@dataclass(frozen=True, slots=True)
class Ingested:
    event: Event
    created: bool
    seen_before: int
    """Earlier error events in the project with the same fingerprint."""
    last_run: UUID | None


@dataclass(frozen=True, slots=True)
class Goal:
    metric: str
    direction: str = "max"
    notable: float | None = None
    """Improvement over the parent that is worth attention."""


class Events:
    def __init__(
        self,
        store: EventStore,
        runs: RunInfoStore,
        experiments: ExperimentStore,
        archive: ResearchStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
    ) -> None:
        self.store, self.runs, self.experiments, self.archive = store, runs, experiments, archive
        self._ids, self._now = ids, now

    async def ingest(self, ctx: TenantContext, event: Event) -> Ingested:
        payload: JsonObject = _clip(dict(event.payload))
        err_class, fp = event.err_class, event.fingerprint
        if event.kind == "exp.run.error":
            if err_class is None:
                err_class = classify(
                    exc_type=str(payload.get("exc_type", "")),
                    message=str(payload.get("message", "")),
                    stderr=str(payload.get("stderr_tail", "")),
                    exit_code=payload.get("exit_code")
                    if isinstance(payload.get("exit_code"), int)
                    else None,  # type: ignore[arg-type]
                    signal=str(payload["signal"]) if payload.get("signal") else None,
                    kernel_oom=payload.get("kernel_oom") is True,
                    extra=await self.store.rules(ctx, event.scope_id),
                )
            if fp is None:
                frames = payload.get("frames")
                fp = fingerprint(
                    err_class,
                    str(payload.get("exc_type", "")),
                    str(payload.get("message", "")),
                    [str(f) for f in frames] if isinstance(frames, list) else [],
                )
            payload.pop("stderr_tail", None)
        elif event.kind == "exp.run.nonfinite":
            err_class = "nonfinite"
        if event.created_at is not None and event.created_at > self._now() + timedelta(minutes=5):
            raise InvalidEvent("created_at")
        earlier: list[Event] = []
        if fp is not None and event.kind == "exp.run.error":
            earlier = [
                e
                for e in await self.store.by_fingerprint(ctx, event.scope_id, fp)
                if e.run_id != event.run_id
            ]
        stored, created = await self.store.add(
            ctx, replace(event, err_class=err_class, fingerprint=fp, payload=payload), self._now()
        )
        return Ingested(stored, created, len(earlier), earlier[0].run_id if earlier else None)

    async def summary(
        self, ctx: TenantContext, run_id: UUID, goal: Goal | None = None
    ) -> JsonObject:
        """The deterministic finish summary (§4.15.4)."""
        run = await self.experiments.get(ctx, run_id)
        if run is None:
            raise RunNotFound
        try:
            info = await self.runs.get(ctx, run_id)
        except RunNotFound:
            info = None
        keys = {k.key: k for k in await self.experiments.keys(ctx, run_id)}
        out: dict[str, Any] = {
            "run_id": str(run_id),
            "status": run.status,
            "end_reason": info.end_reason if info else None,
            "minutes": round(
                ((run.finished_at or self._now()) - run.created_at).total_seconds() / 60, 1
            ),
            "checkpoints": list(info.snapshot.get("checkpoints", []) or []) if info else [],  # type: ignore[arg-type]
            "errors": len(
                await self.store.events(ctx, run_id=run_id, kind="exp.run.error", limit=1000)
            ),
        }
        gpus = (info.snapshot.get("host") or {}) if info else {}
        count = len(gpus.get("gpus", []) or []) if isinstance(gpus, dict) else 0  # type: ignore[arg-type]
        out["gpu_hours"] = round(out["minutes"] / 60 * max(count, 1 if count else 0), 2)
        if goal is not None and goal.metric in keys:
            key = keys[goal.metric]
            best, best_step = (
                (key.max_value, key.max_step)
                if goal.direction == "max"
                else (key.min_value, key.min_step)
            )
            out.update(metric=goal.metric, final=key.last_value, best=best, best_step=best_step)
            if info is not None and info.variant_id is not None:
                parent = await self._parent_value(ctx, info.variant_id, goal, run_id)
                if parent is not None:
                    delta = (best - parent) if goal.direction == "max" else (parent - best)
                    out.update(parent_best=parent, delta=round(delta, 6))
                    out["notable"] = goal.notable is not None and delta >= goal.notable
        return out

    async def _parent_value(
        self, ctx: TenantContext, variant_id: UUID, goal: Goal, skip: UUID
    ) -> float | None:
        try:
            parent_id = (await self.archive.get_variant(ctx, variant_id)).parent_id
        except ResearchNotFound:
            return None
        if parent_id is None:
            return None
        others = [
            r.experiment_id
            for r in await self.runs.for_variant(ctx, parent_id)
            if r.experiment_id != skip and r.outcome != "invalid"
        ]
        if not others:
            return None
        stats = await self.experiments.metric_stats(ctx, others, goal.metric)
        values = [s.max_value if goal.direction == "max" else s.min_value for s in stats.values()]
        if not values:
            return None
        return max(values) if goal.direction == "max" else min(values)

    def new_id(self) -> UUID:
        return self._ids()

    def now(self) -> datetime:
        return self._now()

    async def purge(self, ctx: TenantContext) -> int:
        return await self.store.purge(ctx, self._now() - RETENTION)
