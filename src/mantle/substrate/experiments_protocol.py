"""Experiments and their metric series (focus F-03).

A training script creates an experiment through the Python SDK, logs scalar metrics
(``key``, ``step``, ``value``) as it runs and finishes it with a status. The summary holds
the latest value of every key, plus anything the script sets itself.
"""

import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type ExperimentStatus = Literal["running", "finished", "failed", "crashed"]
STATUSES: tuple[ExperimentStatus, ...] = ("running", "finished", "failed", "crashed")
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
METRIC_KEY = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,127}")
MAX_POINTS_PER_BATCH = 2000
MAX_KEYS = 500
"""Distinct metric keys one experiment may have."""
MAX_DOCUMENT_BYTES = 65536
"""Per merged summary or config, in the database's JSONB text representation (0034)."""
DOCUMENT_TOO_LARGE = (
    f"Experiment summary and config must each fit in {MAX_DOCUMENT_BYTES} bytes after merging. "
    "Reduce the fields or send the final status separately."
)


class ExperimentNotFound(LookupError):
    pass


class InvalidMetrics(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Experiment:
    id: UUID
    project: str
    name: str
    status: ExperimentStatus
    config: JsonObject
    summary: JsonObject
    tags: tuple[str, ...]
    notes: str
    host: str | None
    device_id: UUID | None
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class ExperimentDraft:
    id: UUID
    project: str
    name: str
    config: JsonObject = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    notes: str = ""
    host: str | None = None
    device_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ExperimentChanges:
    name: str | None = None
    status: ExperimentStatus | None = None
    summary: JsonObject | None = None
    """Merged into the stored summary."""
    tags: tuple[str, ...] | None = None
    notes: str | None = None
    config: JsonObject | None = None
    """Merged into the stored config."""


@dataclass(frozen=True, slots=True)
class MetricPoint:
    key: str
    step: int
    value: float
    at: datetime


@dataclass(frozen=True, slots=True)
class MetricKey:
    key: str
    points: int
    last_step: int
    last_value: float
    min_value: float
    min_step: int
    """The first step at which the smallest value was logged."""
    max_value: float
    max_step: int
    """The first step at which the largest value was logged."""


@dataclass(frozen=True, slots=True)
class ExperimentPage:
    items: list[Experiment]
    next_cursor: tuple[datetime, UUID] | None


@dataclass(frozen=True, slots=True)
class ProjectSummary:
    project: str
    experiments: int
    running: int
    last_at: datetime


def check_points(points: list[MetricPoint]) -> None:
    if len(points) > MAX_POINTS_PER_BATCH:
        raise InvalidMetrics(f"At most {MAX_POINTS_PER_BATCH} points per batch")
    for point in points:
        if not METRIC_KEY.fullmatch(point.key):
            raise InvalidMetrics(f"Invalid metric key: {point.key[:40]!r}")
        if point.step < 0 or point.step > 2**62:
            raise InvalidMetrics("Steps must be between 0 and 2^62")
        if not math.isfinite(point.value):
            raise InvalidMetrics("Metric values must be finite")


def latest(points: list[MetricPoint]) -> JsonObject:
    """The value at the highest step of every key in a batch."""
    best: dict[str, MetricPoint] = {}
    for point in points:
        found = best.get(point.key)
        if found is None or point.step >= found.step:
            best[point.key] = point
    return {key: point.value for key, point in best.items()}


def thin(points: list[MetricPoint], max_points: int) -> list[MetricPoint]:
    """Every k-th point of one key's series (and its last), so at most about ``max_points``."""
    if len(points) <= max_points:
        return points
    stride = math.ceil(len(points) / max_points)
    kept = points[::stride]
    if kept[-1] is not points[-1]:
        kept.append(points[-1])
    return kept


class ExperimentStore(Protocol):
    async def create(self, ctx: TenantContext, draft: ExperimentDraft, now: datetime) -> Experiment:
        raise NotImplementedError

    async def get(self, ctx: TenantContext, experiment_id: UUID) -> Experiment | None:
        raise NotImplementedError

    async def page(
        self,
        ctx: TenantContext,
        *,
        project: str | None = None,
        status: ExperimentStatus | None = None,
        limit: int = 50,
        cursor: tuple[datetime, UUID] | None = None,
    ) -> ExperimentPage:
        raise NotImplementedError

    async def projects(self, ctx: TenantContext) -> list[ProjectSummary]:
        raise NotImplementedError

    async def update(
        self, ctx: TenantContext, experiment_id: UUID, changes: ExperimentChanges, now: datetime
    ) -> Experiment:
        """Leaving ``running`` sets ``finished_at``; going back to it clears it."""
        raise NotImplementedError

    async def log(
        self, ctx: TenantContext, experiment_id: UUID, points: list[MetricPoint], now: datetime
    ) -> int:
        """Store points (a repeated step overwrites), update the summary and last-seen time."""
        raise NotImplementedError

    async def keys(self, ctx: TenantContext, experiment_id: UUID) -> list[MetricKey]:
        raise NotImplementedError

    async def metric_stats(
        self, ctx: TenantContext, ids: list[UUID], metric: str
    ) -> dict[UUID, MetricKey]:
        """One metric for each visible experiment that recorded it."""
        raise NotImplementedError

    async def series(
        self, ctx: TenantContext, experiment_id: UUID, keys: list[str], max_points: int
    ) -> dict[str, list[MetricPoint]]:
        """Each key's points by step, thinned to about ``max_points``."""
        raise NotImplementedError

    async def curves(
        self, ctx: TenantContext, ids: list[UUID], max_keys: int, max_points: int
    ) -> dict[UUID, dict[str, list[MetricPoint]]]:
        """Every curve of several experiments at once: the first ``max_keys`` names of each.

        Experiments without metrics, or of somebody else, are left out.
        """
        raise NotImplementedError

    async def delete(self, ctx: TenantContext, experiment_id: UUID) -> None:
        raise NotImplementedError

    async def mark_stale(self, ctx: TenantContext, before: datetime, now: datetime) -> int:
        """Running experiments not seen since ``before`` become ``crashed``."""
        raise NotImplementedError
