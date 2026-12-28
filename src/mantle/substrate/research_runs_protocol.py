"""Run extensions (m32 §2.2; R-02): variant, launcher, snapshot, end reason, outcome.

Kept in a side table keyed by the experiment instead of new ``experiments`` columns, so old SDKs
and the experiments store stay untouched (a deliberate, more conservative deviation from m32 §2.2).
A run linked to a variant may not be hard-deleted; it can only be marked ``invalid``.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type EndReason = Literal[
    "finished", "failed", "crashed", "stopped_by_user", "stopped_by_rule", "stopped_by_bot"
]
type Outcome = Literal["poor", "invalid"]
END_REASONS = (
    "finished",
    "failed",
    "crashed",
    "stopped_by_user",
    "stopped_by_rule",
    "stopped_by_bot",
)
SECRET_KEY = re.compile(r"(?i)(token|secret|password|passwd|api[_-]?key|credential)")
SNAPSHOT_KEYS = frozenset(
    {
        *("config", "seed", "data", "env", "host", "git", "checkpoints", "command"),
        *("resumed_from", "note", "gpus", "gpu_name"),
    }
)
CHECKPOINT_KINDS = ("best_val", "last", "periodic", "resume_from")
MAX_SNAPSHOT = 256 * 1024
MAX_CONFIG = 128 * 1024


class RunNotFound(LookupError):
    """No such run extension, or it belongs to someone else."""


class InvalidRun(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class RunInfo:
    experiment_id: UUID
    variant_id: UUID | None = None
    queue_item_id: UUID | None = None
    launched_by: JsonObject = field(default_factory=dict)
    snapshot: JsonObject = field(default_factory=dict)
    end_reason: EndReason | None = None
    end_note: str = ""
    outcome: Outcome | None = None
    outcome_note: str = ""
    stop_rule_id: UUID | None = None
    updated_at: datetime | None = None


def check_run_change(old: RunInfo | None, new: RunInfo) -> None:
    """A late checkpoint, re-registration or stale end may not move or reopen a run."""
    if old is None:
        return
    if (old.variant_id is not None and new.variant_id != old.variant_id) or (
        old.queue_item_id is not None and new.queue_item_id != old.queue_item_id
    ):
        raise RunNotFound
    if old.end_reason is not None and (new.end_reason, new.end_note, new.stop_rule_id) != (
        old.end_reason,
        old.end_note,
        old.stop_rule_id,
    ):
        raise InvalidRun("end_reason")


def redact(value: Any) -> Any:
    """Replace values whose key looks secret, at any depth."""
    if isinstance(value, dict):
        return {
            k: "[redacted]" if SECRET_KEY.search(str(k)) else redact(v) for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def check_snapshot(snapshot: JsonObject) -> JsonObject:
    """Validate and redact a snapshot from the SDK; returns the stored form."""
    if set(snapshot) - SNAPSHOT_KEYS:
        raise InvalidRun("snapshot")
    clean: dict[str, Any] = redact(dict(snapshot))
    if len(json.dumps(clean.get("config", {}))) > MAX_CONFIG:
        raise InvalidRun("config")
    if "env" in clean and isinstance(clean["env"], dict):
        clean["env"] = {
            k: v
            for k, v in clean["env"].items()
            if k in ("python", "torch", "cuda", "cudnn", "driver", "packages_hash")
        }
    if isinstance(clean.get("command"), str):
        clean["command"] = clean["command"][:2000]
    checkpoints = clean.get("checkpoints", [])
    if not isinstance(checkpoints, list) or len(checkpoints) > 200:
        raise InvalidRun("checkpoints")
    for point in checkpoints:
        check_checkpoint(point)
    if len(json.dumps(clean)) > MAX_SNAPSHOT:
        raise InvalidRun("snapshot")
    return clean


def check_checkpoint(point: Any) -> None:
    if (
        not isinstance(point, dict)
        or not isinstance(point.get("path"), str)
        or not 0 < len(point["path"]) <= 500
        or point.get("kind") not in CHECKPOINT_KINDS
        or not isinstance(point.get("step"), int)
    ):
        raise InvalidRun("checkpoint")


class RunInfoStore(Protocol):
    async def get(self, ctx: TenantContext, experiment_id: UUID) -> RunInfo: ...

    async def for_variant(self, ctx: TenantContext, variant_id: UUID) -> list[RunInfo]: ...

    async def for_variants(
        self, ctx: TenantContext, variant_ids: list[UUID], each: int
    ) -> list[RunInfo]:
        """The ``each`` newest runs of every variant, newest first within a variant."""
        ...

    async def open_runs(self, ctx: TenantContext) -> list[RunInfo]:
        """Runs without an end reason yet (oldest first, at most 500): input for reconciliation."""
        ...

    async def save(self, ctx: TenantContext, info: RunInfo, now: datetime) -> RunInfo:
        """Insert or replace the extension of an existing experiment of the owner."""
        ...
