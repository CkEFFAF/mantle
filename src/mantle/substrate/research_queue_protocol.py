"""Experiment queue and GPU status (m32 §2.3, §4.5–4.6; R-05, R-06).

Dispatch is pull-based: a queue worker on the user's own device reports GPU status and claims the
next item; the server picks strictly by rank (or backfills when allowed) and leases the item.
Commands run only on the device, never in a server process. Reordering is a full permutation of
the queued items checked against ``revision``.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type ItemState = Literal["queued", "dispatching", "running", "done", "cancelled", "failed_to_start"]
ENV_KEY = re.compile(r"(MANTLE_[A-Z0-9_]{1,40}|HP_[A-Z0-9_]{1,40})")
LIVE = ("queued", "dispatching", "running")


class QueueNotFound(LookupError):
    pass


class QueueChanged(ValueError):
    def __init__(self, revision: int) -> None:
        super().__init__("queue_changed")
        self.revision = revision


class InvalidQueue(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class Queue:
    scope_id: str
    revision: int = 0
    backfill: bool = False
    allowed_devices: tuple[UUID, ...] = ()
    held: bool = False
    held_reason: str = ""


@dataclass(frozen=True, slots=True)
class QueueItem:
    id: UUID
    scope_id: str
    variant_id: UUID
    command: str
    workdir: str
    rank: int = 0
    state: ItemState = "queued"
    resources: JsonObject = field(default_factory=dict)
    env: JsonObject = field(default_factory=dict)
    submitted_by: JsonObject = field(default_factory=dict)
    submitted_at: datetime | None = None
    device_id: UUID | None = None
    lease_until: datetime | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    run_id: UUID | None = None
    note: str = ""
    version: int = 1
    course: JsonObject | None = None
    """Where the main validation metric is going: ``way``, ``metric``, ``best_step``,
    ``best_value``, ``after_best`` (0026 §4)."""


@dataclass(frozen=True, slots=True)
class EpochSamples:
    run_id: UUID
    epochs: int
    # Newest first. Only explicit per-epoch measurements are eligible.
    points: tuple[tuple[int, float], ...]


@dataclass(frozen=True, slots=True)
class Training:
    """How far a running item is, from whatever its run reported."""

    item_id: UUID
    run_id: UUID
    variant_id: UUID
    ref: str
    command: str = field(repr=False)
    done: int | None = None
    total: int | None = None
    """How many epochs it said it has."""
    usual: int | None = None
    """How many the project's latest run that said so has."""
    said: tuple[int, ...] | None = None
    """The epochs the script or its bot wants it looked at."""
    env: str | None = None
    """The same from the queue item."""
    submitted_by: JsonObject = field(default_factory=dict)
    course: JsonObject | None = None


@dataclass(frozen=True, slots=True)
class GpuStatus:
    device_id: UUID
    gpu_index: int
    name: str
    uuid: str
    util_pct: int
    mem_used_mb: int
    mem_total_mb: int
    temp_c: int | None = None
    processes: tuple[JsonObject, ...] = ()
    sampled_at: datetime | None = None
    idle_samples: int = 0
    """Consecutive samples that looked idle (no process or < 1 GB and < 5 %)."""


def check_item(item: QueueItem) -> None:
    if not item.command.strip() or len(item.command) > 4000 or "\x00" in item.command:
        raise InvalidQueue("command")
    if not 0 < len(item.workdir) <= 1024 or "\x00" in item.workdir:
        raise InvalidQueue("workdir")
    if len(item.env) > 32 or any(
        ENV_KEY.fullmatch(str(k)) is None or not isinstance(v, str) or len(v) > 512
        for k, v in item.env.items()
    ):
        raise InvalidQueue("env")
    gpus = item.resources.get("gpus", 1)
    mem = item.resources.get("min_mem_gb", 0)
    if (
        not isinstance(gpus, int)
        or not 0 <= gpus <= 16
        or not isinstance(mem, int | float)
        or not 0 <= mem <= 1024
    ):
        raise InvalidQueue("resources")
    estimate = item.resources.get("estimated_seconds")
    if "estimated_seconds" in item.resources and (
        type(estimate) is not int or not 1 <= estimate <= 2**31 - 1
    ):
        raise InvalidQueue("estimated_seconds")
    if set(item.resources) - {"gpus", "min_mem_gb", "device_id", "estimated_seconds", "code"}:
        raise InvalidQueue("resources")
    code = item.resources.get("code")
    if "code" in item.resources and (
        not isinstance(code, dict)
        or set(code) != {"repo", "commit"}
        or not isinstance(code["repo"], str)
        or not 1 <= len(code["repo"]) <= 120
        or not isinstance(code["commit"], str)
        or re.fullmatch(r"[0-9a-f]{40}", code["commit"]) is None
    ):
        raise InvalidQueue("code")


def idle(status: GpuStatus) -> bool:
    for process in status.processes:
        memory = process.get("mem_mb", 0)
        if not isinstance(memory, int | float) or not 0 <= memory < 1024:
            return False
    return status.mem_used_mb < 1024 and status.util_pct < 5


class QueueStore(Protocol):
    async def queue(self, ctx: TenantContext, scope_id: str) -> Queue: ...

    async def hold(
        self, ctx: TenantContext, scope_id: str, held: bool, reason: str = ""
    ) -> Queue: ...

    async def set_queue(self, ctx: TenantContext, queue: Queue) -> Queue:
        """Change backfill and allowed devices (revision + 1)."""
        ...

    async def items(
        self, ctx: TenantContext, scope_id: str | None, *, states: tuple[str, ...] = LIVE
    ) -> list[QueueItem]: ...

    async def epoch_samples(
        self, ctx: TenantContext, scope_id: str
    ) -> dict[UUID, EpochSamples]: ...

    async def trainings(self, ctx: TenantContext, scope_id: str) -> list[Training]:
        """The running items that have a run."""
        ...

    async def set_course(
        self, ctx: TenantContext, item_id: UUID, course: JsonObject | None
    ) -> None: ...

    async def get_item(self, ctx: TenantContext, item_id: UUID) -> QueueItem: ...

    async def submit(
        self, ctx: TenantContext, item: QueueItem, now: datetime
    ) -> tuple[QueueItem, int]:
        """Append at the end; returns the item and the new revision."""
        ...

    async def reorder(
        self, ctx: TenantContext, scope_id: str, revision: int, item_ids: list[UUID]
    ) -> int:
        """``item_ids`` must be exactly the queued items; raises ``QueueChanged``."""
        ...

    async def transition(
        self,
        ctx: TenantContext,
        item_id: UUID,
        expected: tuple[str, ...],
        state: ItemState,
        now: datetime,
        *,
        device_id: UUID | None = None,
        lease_until: datetime | None = None,
        run_id: UUID | None = None,
        expected_version: int | None = None,
        note: str | None = None,
        resources: JsonObject | None = None,
        env: JsonObject | None = None,
    ) -> QueueItem:
        """Move an item between states; leaving ``queued`` closes the rank gap (revision + 1).

        Raises ``QueueChanged`` when the item is not in an ``expected`` state.
        """
        ...

    async def gpus(
        self, ctx: TenantContext, device_ids: tuple[UUID, ...] | None = None
    ) -> list[GpuStatus]: ...

    async def report_gpus(
        self, ctx: TenantContext, device_id: UUID, statuses: list[GpuStatus], now: datetime
    ) -> list[GpuStatus]:
        """Overwrite the device's latest samples and count idle samples."""
        ...
