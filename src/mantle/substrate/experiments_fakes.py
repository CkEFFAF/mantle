"""In-memory experiments."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .experiments_protocol import (
    DOCUMENT_TOO_LARGE,
    MAX_DOCUMENT_BYTES,
    MAX_KEYS,
    Experiment,
    ExperimentChanges,
    ExperimentDraft,
    ExperimentNotFound,
    ExperimentPage,
    ExperimentStatus,
    InvalidMetrics,
    MetricKey,
    MetricPoint,
    ProjectSummary,
    check_points,
    thin,
)

type OwnsDevice = Callable[[TenantContext, UUID], bool]


def _check_size(data: JsonObject) -> None:
    if len(json.dumps(data, ensure_ascii=False).encode()) > MAX_DOCUMENT_BYTES:
        raise InvalidMetrics(DOCUMENT_TOO_LARGE)


class InMemoryExperimentStore:
    def __init__(self, owns_device: OwnsDevice = lambda ctx, device: False) -> None:
        self._owns_device = owns_device
        self._experiments: dict[UUID, tuple[UUID, Experiment]] = {}
        self._metrics: dict[UUID, dict[str, dict[int, MetricPoint]]] = {}

    def _mine(self, ctx: TenantContext, experiment_id: UUID) -> Experiment:
        found = self._experiments.get(experiment_id)
        if found is None or found[0] != ctx.user_id:
            raise ExperimentNotFound
        return found[1]

    async def create(self, ctx: TenantContext, draft: ExperimentDraft, now: datetime) -> Experiment:
        device = draft.device_id
        if device is not None and not self._owns_device(ctx, device):
            raise ExperimentNotFound
        _check_size(draft.config)
        made = Experiment(
            draft.id,
            draft.project,
            draft.name,
            "running",
            dict(draft.config),
            {},
            draft.tags,
            draft.notes,
            draft.host,
            device,
            now,
            now,
            now,
            None,
        )
        self._experiments[draft.id] = (ctx.user_id, made)
        self._metrics[draft.id] = {}
        return made

    async def get(self, ctx: TenantContext, experiment_id: UUID) -> Experiment | None:
        try:
            return self._mine(ctx, experiment_id)
        except ExperimentNotFound:
            return None

    async def page(
        self,
        ctx: TenantContext,
        *,
        project: str | None = None,
        status: ExperimentStatus | None = None,
        limit: int = 50,
        cursor: tuple[datetime, UUID] | None = None,
    ) -> ExperimentPage:
        limit = max(1, min(limit, 200))
        found = sorted(
            (
                e
                for owner, e in self._experiments.values()
                if owner == ctx.user_id
                and (project is None or e.project == project)
                and (status is None or e.status == status)
                and (cursor is None or (e.created_at, e.id.int) < (cursor[0], cursor[1].int))
            ),
            key=lambda e: (e.created_at, e.id.int),
            reverse=True,
        )
        page = found[:limit]
        more = len(found) > limit
        return ExperimentPage(page, (page[-1].created_at, page[-1].id) if more else None)

    async def projects(self, ctx: TenantContext) -> list[ProjectSummary]:
        grouped: dict[str, list[Experiment]] = {}
        for owner, e in self._experiments.values():
            if owner == ctx.user_id:
                grouped.setdefault(e.project, []).append(e)
        return sorted(
            (
                ProjectSummary(
                    name,
                    len(items),
                    sum(e.status == "running" for e in items),
                    max(e.last_seen_at for e in items),
                )
                for name, items in grouped.items()
            ),
            key=lambda p: (p.last_at, p.project),
            reverse=True,
        )

    async def update(
        self, ctx: TenantContext, experiment_id: UUID, changes: ExperimentChanges, now: datetime
    ) -> Experiment:
        found = self._mine(ctx, experiment_id)
        status = changes.status or found.status
        finished = found.finished_at
        if status == "running":
            finished = None
        elif found.status == "running":
            finished = now
        changed = replace(
            found,
            name=changes.name if changes.name is not None else found.name,
            status=status,
            summary={**found.summary, **(changes.summary or {})},
            config={**found.config, **(changes.config or {})},
            tags=changes.tags if changes.tags is not None else found.tags,
            notes=changes.notes if changes.notes is not None else found.notes,
            updated_at=now,
            last_seen_at=now,
            finished_at=finished,
        )
        _check_size(changed.config)
        _check_size(changed.summary)
        self._experiments[experiment_id] = (ctx.user_id, changed)
        return changed

    async def log(
        self, ctx: TenantContext, experiment_id: UUID, points: list[MetricPoint], now: datetime
    ) -> int:
        check_points(points)
        found = self._mine(ctx, experiment_id)
        series = self._metrics[experiment_id]
        if len(series.keys() | {p.key for p in points}) > MAX_KEYS:
            raise InvalidMetrics(f"At most {MAX_KEYS} metric keys per experiment")
        latest: dict[str, MetricPoint] = {}
        for point in points:
            if point.key not in latest and point.key in series:
                existing = series[point.key]
                latest[point.key] = existing[max(existing)]
            if point.key not in latest or point.step >= latest[point.key].step:
                latest[point.key] = point
        summary: JsonObject = {**found.summary, **{k: v.value for k, v in latest.items()}}
        _check_size(summary)
        for point in points:
            series.setdefault(point.key, {})[point.step] = point
        self._experiments[experiment_id] = (
            ctx.user_id,
            replace(
                found,
                summary=summary,
                updated_at=now,
                last_seen_at=now,
            ),
        )
        return len(points)

    async def keys(self, ctx: TenantContext, experiment_id: UUID) -> list[MetricKey]:
        self._mine(ctx, experiment_id)
        found: list[MetricKey] = []
        for key, by_step in sorted(self._metrics[experiment_id].items()):
            last = by_step[max(by_step)]
            ordered = [by_step[step] for step in sorted(by_step)]
            low = min(ordered, key=lambda p: p.value)
            high = max(ordered, key=lambda p: p.value)
            found.append(
                MetricKey(
                    key,
                    len(by_step),
                    last.step,
                    last.value,
                    low.value,
                    low.step,
                    high.value,
                    high.step,
                )  # fmt: skip
            )
        return found

    async def metric_stats(
        self, ctx: TenantContext, ids: list[UUID], metric: str
    ) -> dict[UUID, MetricKey]:
        result = {}
        for uid in ids:
            if await self.get(ctx, uid) is not None:
                result.update(
                    {uid: item for item in await self.keys(ctx, uid) if item.key == metric}
                )
        return result

    async def series(
        self, ctx: TenantContext, experiment_id: UUID, keys: list[str], max_points: int
    ) -> dict[str, list[MetricPoint]]:
        self._mine(ctx, experiment_id)
        stored = self._metrics[experiment_id]
        return {
            key: thin([stored[key][s] for s in sorted(stored[key])], max(2, max_points))
            for key in keys
            if key in stored
        }

    async def curves(
        self, ctx: TenantContext, ids: list[UUID], max_keys: int, max_points: int
    ) -> dict[UUID, dict[str, list[MetricPoint]]]:
        found = {}
        for uid in ids:
            if await self.get(ctx, uid) is not None and self._metrics[uid]:
                keys = sorted(self._metrics[uid])[:max_keys]
                found[uid] = await self.series(ctx, uid, keys, max_points)
        return found

    async def delete(self, ctx: TenantContext, experiment_id: UUID) -> None:
        self._mine(ctx, experiment_id)
        del self._experiments[experiment_id]
        del self._metrics[experiment_id]

    async def mark_stale(self, ctx: TenantContext, before: datetime, now: datetime) -> int:
        stale = [
            e
            for owner, e in self._experiments.values()
            if owner == ctx.user_id and e.status == "running" and e.last_seen_at < before
        ]
        for e in stale:
            self._experiments[e.id] = (
                ctx.user_id,
                replace(e, status="crashed", finished_at=now, updated_at=now),
            )
        return len(stale)
