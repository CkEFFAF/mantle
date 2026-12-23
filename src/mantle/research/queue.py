"""Queue submission, ordering and pull-based dispatch (m32 §4.5–4.6; R-05, R-06).

A queue worker on one of the user's own devices reports GPU samples and claims work. The head
item (lowest rank) goes first; when it does not fit and backfill is off, nothing is dispatched.
A GPU counts as free after two idle samples in a row. The claim carries a lease; an item whose
lease runs out before the worker confirms the start becomes ``failed_to_start`` and is not retried.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from inspect import isawaitable
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.research_protocol import ResearchStore, check_scope
from mantle.substrate.research_queue_protocol import (
    EpochSamples,
    GpuStatus,
    InvalidQueue,
    Queue,
    QueueChanged,
    QueueItem,
    QueueNotFound,
    QueueStore,
)
from mantle.substrate.research_runs_protocol import RunInfoStore, RunNotFound

LEASE = timedelta(minutes=10)
IDLE_SAMPLES = 2


@dataclass(frozen=True, slots=True)
class Claim:
    item: QueueItem
    gpus: tuple[int, ...]
    env: dict[str, str]


def code_repo(item: QueueItem) -> str | None:
    """The repository name an item runs from (m32 §4.18), when it pins a commit."""
    code = item.resources.get("code")
    return str(code.get("repo")) if isinstance(code, dict) and code.get("repo") else None


def fits(
    item: QueueItem,
    device_id: UUID,
    free: list[GpuStatus],
    repos: dict[str, set[UUID]] | None = None,
) -> tuple[int, ...] | None:
    """GPU indexes for the item on this device, or None.

    An item pinned to a commit of a repository runs only on devices where that repository is
    registered, when it is registered on any device at all.
    """
    wanted = item.resources.get("device_id")
    if wanted is not None and str(wanted) != str(device_id):
        return None
    name = code_repo(item)
    if name and repos and repos.get(name) and device_id not in repos[name]:
        return None
    count = item.resources.get("gpus", 1)
    need_mb = float(item.resources.get("min_mem_gb", 0) or 0) * 1024  # type: ignore[arg-type]
    usable = [g.gpu_index for g in free if g.mem_total_mb >= need_mb]
    if not isinstance(count, int) or len(usable) < count:
        return None
    return tuple(usable[:count])


def choose(
    queued: list[QueueItem],
    device_id: UUID,
    free: list[GpuStatus],
    backfill: bool,
    repos: dict[str, set[UUID]] | None = None,
) -> tuple[QueueItem, tuple[int, ...]] | None:
    for position, item in enumerate(sorted(queued, key=lambda i: i.rank)):
        picked = fits(item, device_id, free, repos)
        if picked is not None:
            return item, picked
        if not backfill and position == 0:
            return None
    return None


def remaining_seconds(samples: EpochSamples) -> int | None:
    """Estimate from the last five complete, consecutive zero-based epochs only."""
    if len(samples.points) != 5:
        return None
    last = samples.points[0][0]
    if not 4 <= last < samples.epochs or any(
        step != last - index or not math.isfinite(seconds) or seconds <= 0
        for index, (step, seconds) in enumerate(samples.points)
    ):
        return None
    estimate = sum(seconds for _, seconds in samples.points) / 5 * (samples.epochs - last - 1)
    # JSON consumers cannot represent larger integers exactly.
    return math.ceil(estimate) if 0 <= estimate < 2**53 else None


class Queues:
    def __init__(
        self,
        store: QueueStore,
        archive: ResearchStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
        *,
        runs: RunInfoStore | None = None,
        variant_changed: Callable[[TenantContext, UUID], object] | None = None,
    ) -> None:
        self.store, self.archive, self._ids, self._now = store, archive, ids, now
        self._variant_changed = variant_changed
        self._runs = runs

    async def estimates(
        self, ctx: TenantContext, queue: Queue, live: list[QueueItem]
    ) -> dict[UUID, int]:
        """Seconds left for active items, or serial work ahead of queued items."""
        check_scope(ctx, queue.scope_id)
        if any(item.scope_id != queue.scope_id for item in live):
            raise QueueNotFound
        active = [i for i in live if i.state in ("running", "dispatching")]
        progress = await self.store.epoch_samples(ctx, queue.scope_id) if active else {}
        estimates: dict[UUID, int] = {}
        for item in active:
            data = progress.get(item.id)
            if item.state == "running" and data and data.run_id == item.run_id:
                seconds = remaining_seconds(data)
                if seconds is not None:
                    estimates[item.id] = seconds
        if queue.held or queue.backfill or len(active) > 1:
            return estimates
        ahead = estimates.get(active[0].id) if active else 0
        if ahead is None:
            return estimates
        queued = sorted((i for i in live if i.state == "queued"), key=lambda i: i.rank)
        for index, item in enumerate(queued):
            if item.rank != index:
                break
            estimates[item.id] = ahead
            duration = item.resources.get("estimated_seconds")
            if type(duration) is not int or not 1 <= duration <= 2**31 - 1:
                break
            ahead += duration
        return estimates

    async def submit(
        self,
        ctx: TenantContext,
        scope_id: str,
        variant_id: UUID,
        command: str,
        workdir: str,
        *,
        resources: JsonObject | None = None,
        env: JsonObject | None = None,
        submitted_by: JsonObject | None = None,
    ) -> tuple[QueueItem, int]:
        check_scope(ctx, scope_id)
        variant = await self.archive.get_variant(ctx, variant_id)
        if (await self.archive.get_idea(ctx, variant.idea_id)).scope_id != scope_id:
            raise QueueNotFound
        return await self.store.submit(
            ctx,
            QueueItem(
                self._ids(),
                scope_id,
                variant_id,
                command,
                workdir,
                resources=dict(resources or {"gpus": 1}),
                env=dict(env or {}),
                submitted_by=submitted_by or {"kind": "user"},
            ),
            self._now(),
        )

    async def cancel(self, ctx: TenantContext, item_id: UUID) -> QueueItem:
        return await self.store.transition(ctx, item_id, ("queued",), "cancelled", self._now())

    async def requeue(
        self,
        ctx: TenantContext,
        item_id: UUID,
        overrides: JsonObject | None = None,
        note: str = "",
        *,
        halve: str | None = None,
        scope_id: str | None = None,
    ) -> QueueItem:
        """Put a finished, failed or cancelled item back at the end, with resource overrides."""
        item = await self.store.get_item(ctx, item_id)
        if scope_id is not None and item.scope_id != scope_id:
            raise QueueNotFound
        variant = await self.archive.get_variant(ctx, item.variant_id)
        if (await self.archive.get_idea(ctx, variant.idea_id)).scope_id != item.scope_id:
            raise QueueNotFound
        env = None
        if halve is not None:
            tunable = variant.config.get("tunable")
            key = f"HP_{halve.upper()}"
            raw = item.env.get(key)
            if (
                not halve.isascii()
                or not isinstance(tunable, list)
                or not all(isinstance(k, str) for k in tunable)
                or halve not in tunable
                or not isinstance(raw, str)
                or not raw.isascii()
                or not raw.isdecimal()
                or int(raw) < 2
            ):
                raise InvalidQueue("halve")
            env = dict(item.env)
            env[key] = str(int(raw) // 2)
        resources = dict(item.resources)
        resources.pop("assigned", None)
        for key, value in (overrides or {}).items():
            if key not in ("gpus", "min_mem_gb"):
                raise InvalidQueue("overrides")
            resources[key] = value
        return await self.store.transition(
            ctx,
            item_id,
            ("done", "cancelled", "failed_to_start", "running"),
            "queued",
            self._now(),
            resources=resources,
            env=env,
            note=note or None,
        )

    async def expire(self, ctx: TenantContext, scope_id: str | None = None) -> list[QueueItem]:
        now = self._now()
        gone: list[QueueItem] = []
        for item in await self.store.items(ctx, scope_id, states=("dispatching",)):
            if item.lease_until is not None and item.lease_until < now:
                try:
                    gone.append(
                        await self.store.transition(
                            ctx,
                            item.id,
                            ("dispatching",),
                            "failed_to_start",
                            now,
                            note="设备没有确认启动",
                        )
                    )
                except QueueChanged:
                    continue
        return gone

    async def report(
        self, ctx: TenantContext, device_id: UUID, statuses: list[GpuStatus]
    ) -> list[GpuStatus]:
        return await self.store.report_gpus(ctx, device_id, statuses, self._now())

    async def claim(self, ctx: TenantContext, scope_id: str, device_id: UUID) -> Claim | None:
        check_scope(ctx, scope_id)
        await self.expire(ctx, scope_id)
        queue = await self.store.queue(ctx, scope_id)
        if queue.held:
            return None
        if queue.allowed_devices and device_id not in queue.allowed_devices:
            raise QueueNotFound
        samples = await self.store.gpus(ctx, (device_id,))
        if not samples:
            raise QueueNotFound  # Only devices of this account that report samples can claim.
        busy = {
            g
            for i in await self.store.items(ctx, None, states=("dispatching", "running"))
            if i.device_id == device_id
            for g in (i.resources.get("assigned") or [])  # type: ignore[union-attr]
        }
        free = [g for g in samples if g.idle_samples >= IDLE_SAMPLES and g.gpu_index not in busy]
        queued = await self.store.items(ctx, scope_id, states=("queued",))
        repos: dict[str, set[UUID]] = {}
        paths: dict[str, str] = {}
        if any(code_repo(i) for i in queued):
            for repo in await self.archive.repos(ctx, scope_id):
                if repo.device_id is not None:
                    repos.setdefault(repo.name, set()).add(repo.device_id)
                    if repo.device_id == device_id:
                        paths[repo.name] = repo.path
        picked = choose(queued, device_id, free, queue.backfill, repos)
        if picked is None:
            return None
        item, gpus = picked
        variant = await self.archive.get_variant(ctx, item.variant_id)
        idea = await self.archive.get_idea(ctx, variant.idea_id)
        if idea.scope_id != scope_id:
            raise QueueNotFound
        try:
            claimed = await self.store.transition(
                ctx,
                item.id,
                ("queued",),
                "dispatching",
                self._now(),
                device_id=device_id,
                lease_until=self._now() + LEASE,
                resources={**item.resources, "assigned": list(gpus)},
            )
        except QueueChanged:
            return None
        env = {str(k): str(v) for k, v in claimed.env.items()}
        env.update(
            CUDA_VISIBLE_DEVICES=",".join(str(g) for g in gpus),
            MANTLE_SCOPE=scope_id,
            MANTLE_VARIANT=f"{idea.slug}/{variant.slug}",
            MANTLE_QUEUE_ITEM=str(claimed.id),
        )
        code = claimed.resources.get("code")
        if isinstance(code, dict) and isinstance(code.get("commit"), str):
            env["MANTLE_CODE_REPO"] = str(code.get("repo"))
            env["MANTLE_CODE_COMMIT"] = str(code["commit"])
            if str(code.get("repo")) in paths:
                env["MANTLE_CODE_PATH"] = paths[str(code.get("repo"))]
        return Claim(claimed, gpus, env)

    async def _report_item(
        self, ctx: TenantContext, item_id: UUID, run_id: UUID | None
    ) -> QueueItem:
        item = await self.store.get_item(ctx, item_id)
        variant = await self.archive.get_variant(ctx, item.variant_id)
        if (await self.archive.get_idea(ctx, variant.idea_id)).scope_id != item.scope_id:
            raise QueueNotFound
        if run_id is not None and item.run_id not in (None, run_id):
            raise QueueNotFound
        linked = run_id or item.run_id
        if self._runs and linked is not None:
            try:
                info = await self._runs.get(ctx, linked)
            except RunNotFound:
                raise QueueNotFound from None
            if info.queue_item_id != item.id or info.variant_id != item.variant_id:
                raise QueueNotFound
            # A requeue keeps its id but loses the association with the previous run.
            if item.run_id is None and info.end_reason is not None:
                raise QueueNotFound
        return item

    async def started(
        self, ctx: TenantContext, item_id: UUID, run_id: UUID | None = None
    ) -> QueueItem:
        current = await self._report_item(ctx, item_id, run_id)
        # A lost start response can lead to an identical confirmation. Only
        # the same bound run can acknowledge a retry without another write.
        if run_id is not None and current.state == "running" and current.run_id == run_id:
            return current
        item = await self.store.transition(
            ctx,
            item_id,
            ("dispatching",),
            "running",
            self._now(),
            run_id=run_id,
            expected_version=current.version,
        )
        await self._changed(ctx, item.variant_id)
        return item

    async def failed_to_start(self, ctx: TenantContext, item_id: UUID, note: str) -> QueueItem:
        return await self.store.transition(
            ctx, item_id, ("dispatching",), "failed_to_start", self._now(), note=note[:2000]
        )

    async def finished(
        self, ctx: TenantContext, item_id: UUID, exit_code: int, run_id: UUID | None = None
    ) -> QueueItem:
        current = await self._report_item(ctx, item_id, run_id)
        item = await self.store.transition(
            ctx,
            item_id,
            ("running", "dispatching"),
            "done",
            self._now(),
            run_id=run_id,
            expected_version=current.version,
            note=f"退出码 {exit_code}",
        )
        await self._changed(ctx, item.variant_id)
        return item

    async def _changed(self, ctx: TenantContext, variant_id: UUID) -> None:
        if self._variant_changed is not None:
            result = self._variant_changed(ctx, variant_id)
            if isawaitable(result):
                await result
