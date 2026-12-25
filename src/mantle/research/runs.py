"""Run registration, checkpoints, end reasons and outcomes (m32 §4.1–4.2; R-02).

The SDK registers a run against a variant (resolved through ``/resolve``) with a snapshot; the
service redacts secret-looking config keys. Ending records the reason; the variant status follows:
any open run → ``running``, otherwise any finished run → ``done`` (``abandoned`` and user-set
``idea``/``ready`` are kept when nothing ran).
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.experiments_protocol import ExperimentStore
from mantle.substrate.research_protocol import ResearchStore, VariantStatus
from mantle.substrate.research_runs_protocol import (
    EndReason,
    InvalidRun,
    Outcome,
    RunInfo,
    RunInfoStore,
    RunNotFound,
    check_checkpoint,
    check_snapshot,
)

STALE_AFTER = timedelta(minutes=10)


class Runs:
    def __init__(
        self, store: RunInfoStore, archive: ResearchStore, now: Callable[[], datetime]
    ) -> None:
        self.store, self.archive, self._now = store, archive, now

    async def register(
        self,
        ctx: TenantContext,
        experiment_id: UUID,
        *,
        variant_id: UUID | None,
        snapshot: JsonObject,
        launched_by: JsonObject,
        queue_item_id: UUID | None = None,
    ) -> RunInfo:
        if variant_id is not None:
            await self.archive.get_variant(ctx, variant_id)
        kind = launched_by.get("kind", "user")
        via = launched_by.get("via", "sdk")
        if kind not in ("user", "bot") or via not in ("sdk", "queue", "import", "background"):
            raise InvalidRun("launched_by")
        try:
            previous = await self.store.get(ctx, experiment_id)
        except RunNotFound:
            previous = RunInfo(experiment_id)
        if previous.end_reason is not None:
            raise InvalidRun("end_reason")
        info = await self.store.save(
            ctx,
            RunInfo(
                experiment_id,
                variant_id,
                queue_item_id,
                {k: launched_by[k] for k in ("kind", "id", "via") if k in launched_by},
                check_snapshot(snapshot),
                outcome=previous.outcome,
                outcome_note=previous.outcome_note,
            ),
            self._now(),
        )
        if variant_id is not None:
            await self.refresh_variant(ctx, variant_id)
        return info

    async def checkpoint(
        self, ctx: TenantContext, experiment_id: UUID, point: JsonObject
    ) -> RunInfo:
        check_checkpoint(point)
        info = await self.store.get(ctx, experiment_id)
        points = info.snapshot.get("checkpoints", [])
        if not isinstance(points, list) or len(points) >= 200:
            raise InvalidRun("checkpoints")
        keep: JsonObject = {k: point[k] for k in ("path", "step", "kind", "sha256") if k in point}
        snapshot: JsonObject = {**info.snapshot, "checkpoints": [*points, keep]}
        return await self.store.save(ctx, replace(info, snapshot=snapshot), self._now())

    async def end(
        self,
        ctx: TenantContext,
        experiment_id: UUID,
        reason: EndReason,
        note: str = "",
        *,
        stop_rule_id: UUID | None = None,
    ) -> RunInfo:
        if len(note) > 2000:
            raise InvalidRun("end_note")
        if (reason == "stopped_by_rule") != (stop_rule_id is not None):
            raise InvalidRun("stop_rule_id")
        try:
            info = await self.store.get(ctx, experiment_id)
        except RunNotFound:
            info = RunInfo(experiment_id)
        if info.end_reason is not None:
            return info
        saved = await self.store.save(
            ctx,
            replace(info, end_reason=reason, end_note=note, stop_rule_id=stop_rule_id),
            self._now(),
        )
        if saved.variant_id is not None:
            await self.refresh_variant(ctx, saved.variant_id)
        return saved

    async def mark(
        self, ctx: TenantContext, experiment_id: UUID, outcome: Outcome | None, note: str = ""
    ) -> RunInfo:
        if len(note) > 2000:
            raise InvalidRun("outcome_note")
        try:
            info = await self.store.get(ctx, experiment_id)
        except RunNotFound:
            info = RunInfo(experiment_id)
        return await self.store.save(
            ctx, replace(info, outcome=outcome, outcome_note=note), self._now()
        )

    async def refresh_variant(
        self, ctx: TenantContext, variant_id: UUID, *, queued: bool = False
    ) -> None:
        variant = await self.archive.get_variant(ctx, variant_id)
        runs = await self.store.for_variant(ctx, variant_id)
        status: VariantStatus = variant.status
        if any(r.end_reason is None for r in runs):
            status = "running"
        elif queued:
            status = "queued"
        elif any(r.end_reason == "finished" for r in runs):
            status = "done"
        elif variant.status in ("running", "queued"):
            status = "ready"
        if variant.status == "abandoned" or status == variant.status:
            return
        await self.archive.save_variant(
            ctx, replace(variant, status=status), self._now(), expected=variant.version
        )

    async def close_from_experiment(
        self, ctx: TenantContext, experiment_id: UUID, status: str, note: str = ""
    ) -> RunInfo | None:
        """An experiment left ``running`` outside the research path (old SDK, import, heartbeat
        timeout): record the same end reason so the run and its variant stop showing as running."""
        if status not in ("finished", "failed", "crashed"):
            return None
        try:
            info = await self.store.get(ctx, experiment_id)
        except RunNotFound:
            return None
        if info.end_reason is not None:
            return info
        return await self.end(ctx, experiment_id, status, note or "按实验状态补记")  # type: ignore[arg-type]

    async def reconcile(
        self, ctx: TenantContext, experiments: ExperimentStore, stale_after: timedelta = STALE_AFTER
    ) -> list[RunInfo]:
        """Bring open runs in line with their experiments: silent ones become ``crashed`` (same rule
        as the experiments list), ended ones get their end reason; variants are refreshed."""
        now = self._now()
        await experiments.mark_stale(ctx, now - stale_after, now)
        closed: list[RunInfo] = []
        for info in await self.store.open_runs(ctx):
            run = await experiments.get(ctx, info.experiment_id)
            if run is None or run.status == "running":
                continue
            note = "心跳中断超过 10 分钟，判定崩溃" if run.status == "crashed" else "按实验状态补记"
            done = await self.close_from_experiment(ctx, info.experiment_id, run.status, note)
            if done is not None:
                closed.append(done)
        return closed
