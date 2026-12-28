"""Queue submission, ordering and pull-based dispatch (m32 §4.5–4.6; R-05, R-06).

A queue worker on one of the user's own devices reports GPU samples and claims work. The head
item (lowest rank) goes first; when it does not fit and backfill is off, nothing is dispatched.
A GPU counts as free after two idle samples in a row; items that share a card are placed by what is
left on it (``placement``). The claim carries a lease; an item whose
lease runs out before the worker confirms the start becomes ``failed_to_start`` and is not retried.
"""

import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from inspect import isawaitable
from typing import Literal
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.research_protocol import ResearchStore, check_scope
from mantle.substrate.research_queue_protocol import (
    SEEN,
    EpochSamples,
    GpuStatus,
    InvalidQueue,
    Queue,
    QueueChanged,
    QueueItem,
    QueueNotFound,
    QueueStore,
    check_item,
    homes,
    mode_of,
    workdir_on,
)
from mantle.substrate.research_runs_protocol import RunInfoStore, RunNotFound

from .placement import IDLE_SAMPLES, Host, Room, assigned, code_repo, placeable, room, waiting_all
from .placement import Waiting as Waiting
from .placement import choose as choose
from .placement import fits as fits
from .placement import waiting as waiting

LEASE = timedelta(minutes=10)
GONE_SAMPLES = 6
"""Idle samples on every card of an item that its worker no longer knows, before it counts as lost."""
IDLE_LONG = 10
"""Idle samples before somebody is told. They come at least once a minute."""
USED = timedelta(hours=24)
"""A project without waiting runs hears of idle cards this long after its last run there."""
_EXIT = re.compile(r"退出码 (-?\d{1,10})")
LOST = "设备上已经没有这个进程"

type Hosts = Callable[[TenantContext, set[UUID]], Awaitable[dict[UUID, Host]]]
type Outcome = Literal["ok", "failed", "stopped", "lost"]


@dataclass(frozen=True, slots=True)
class Claim:
    item: QueueItem
    gpus: tuple[int, ...]
    env: dict[str, str]


@dataclass(frozen=True, slots=True)
class Place:
    """One device whose worker reports to the queue."""

    device_id: UUID
    online: bool
    gpus: int
    free: int
    spare: int = 0
    others: int = 0
    """Cards other people work on."""


@dataclass(frozen=True, slots=True)
class Idle:
    """Cards that stay empty although the queue may use them."""

    device_id: UUID
    cards: tuple[int, ...]
    waiting: tuple[UUID, ...]
    """Items that wait, but cannot run there."""


@dataclass(frozen=True, slots=True)
class Spare:
    device_id: UUID
    cards: list[GpuStatus]
    room: Room


def outcome(item: QueueItem) -> tuple[Outcome, int | None] | None:
    """How a finished item ended. A stop arrives at the process as SIGTERM."""
    if item.state != "done":
        return None
    if item.note == LOST:
        return "lost", None
    found = _EXIT.fullmatch(item.note)
    if found is None:
        return None
    code = int(found.group(1))
    return ("ok" if code == 0 else "stopped" if code in (-15, 143) else "failed"), code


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


def _free(cards: list[GpuStatus], active: list[QueueItem]) -> list[GpuStatus]:
    """Idle cards that no item has been given."""
    taken = {g for i in active for g in assigned(i)}
    return [g for g in cards if g.idle_samples >= IDLE_SAMPLES and g.gpu_index not in taken]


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
        hosts: Hosts | None = None,
    ) -> None:
        self.store, self.archive, self._ids, self._now = store, archive, ids, now
        self._variant_changed = variant_changed
        self._runs = runs
        self._hosts = hosts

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
        # Items that share or need no card do not wait for one another.
        side_by_side = any(
            i.resources.get("gpu_mem_gb") or i.resources.get("mode") == "cpu" for i in live
        )
        if queue.held or queue.backfill or len(active) > 1 or side_by_side:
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

    async def configure(
        self,
        ctx: TenantContext,
        scope_id: str,
        *,
        backfill: bool | None,
        allowed_devices: tuple[UUID, ...] | None,
        revision: int | None,
    ) -> Queue:
        """Merge a partial edit only against the settings it was based on."""
        check_scope(ctx, scope_id)
        current = await self.store.queue(ctx, scope_id)
        return await self.store.set_queue(
            ctx,
            replace(
                current,
                backfill=current.backfill if backfill is None else backfill,
                allowed_devices=current.allowed_devices
                if allowed_devices is None
                else allowed_devices,
            ),
            expected_revision=current.revision if revision is None else revision,
        )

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

    async def edit(self, ctx: TenantContext, item_id: UUID, changes: JsonObject) -> QueueItem:
        """Change what a waiting item needs; ``None`` takes a value away. It keeps its place."""
        item = await self.store.get_item(ctx, item_id)
        if item.state != "queued":
            raise QueueChanged((await self.store.queue(ctx, item.scope_id)).revision)
        resources = dict(item.resources)
        if "workdirs" not in resources and "code" not in resources and "device_id" in resources:
            resources["workdirs"] = {str(resources["device_id"]): item.workdir}
        changes = dict(changes)
        ready = changes.pop("workdirs", None)
        if isinstance(ready, dict):
            known = resources.get("workdirs")
            merged = {**(known if isinstance(known, dict) else {}), **ready}
            resources["workdirs"] = {d: path for d, path in merged.items() if path is not None}
        mode = changes.get("mode")
        if mode is not None and mode != mode_of(item):
            # What only makes sense for the mode it leaves goes with it.
            for key in ("gpu_mem_gb", "max_per_card"):
                resources.pop(key, None)
            if mode == "cpu":
                resources.pop("min_mem_gb", None)
                resources["gpus"] = 0
            elif resources.get("gpus") == 0:
                resources["gpus"] = 1
        for key, value in changes.items():
            if value is None:
                resources.pop(key, None)
            else:
                resources[key] = value
        check_item(replace(item, resources=resources))
        return await self.store.transition(
            ctx,
            item_id,
            ("queued",),
            "queued",
            self._now(),
            expected_version=item.version,
            resources=resources,
        )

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

    async def _active(self, ctx: TenantContext) -> dict[UUID, list[QueueItem]]:
        """Dispatched and running items of any project of this user, by device."""
        found: dict[UUID, list[QueueItem]] = {}
        for item in await self.store.items(ctx, None, states=("dispatching", "running")):
            if item.device_id is not None:
                found.setdefault(item.device_id, []).append(item)
        return found

    async def _machines(
        self, ctx: TenantContext, queued: list[QueueItem], devices: set[UUID]
    ) -> dict[UUID, Host]:
        """Asked only when an item states a need for CPU or memory."""
        if not any(i.resources.get("cpus") or i.resources.get("ram_gb") for i in queued):
            return {}
        return await self._sizes(ctx, devices)

    async def _sizes(self, ctx: TenantContext, devices: set[UUID]) -> dict[UUID, Host]:
        if self._hosts is None:
            return {}
        return await self._hosts(ctx, devices)

    async def _repos(
        self, ctx: TenantContext, scope_id: str, queued: list[QueueItem]
    ) -> tuple[dict[str, set[UUID]], dict[tuple[str, UUID], str]]:
        repos: dict[str, set[UUID]] = {}
        paths: dict[tuple[str, UUID], str] = {}
        if any(code_repo(i) for i in queued):
            for repo in await self.archive.repos(ctx, scope_id):
                if repo.device_id is not None:
                    repos.setdefault(repo.name, set()).add(repo.device_id)
                    paths[repo.name, repo.device_id] = repo.path
        return repos, paths

    async def overview(
        self, ctx: TenantContext, queue: Queue, queued: list[QueueItem]
    ) -> tuple[list[Place], dict[UUID, Waiting]]:
        """The devices behind the queue, and why each queued item waits."""
        check_scope(ctx, queue.scope_id)
        now, active = self._now(), await self._active(ctx)
        found: dict[UUID, list[GpuStatus]] = {}
        for card in await self.store.gpus(ctx, queue.allowed_devices or None):
            found.setdefault(card.device_id, []).append(card)
        cards = {
            device: rows
            for device, rows in found.items()
            if any(g.sampled_at is not None and now - g.sampled_at <= SEEN for g in rows)
        }
        free = {device: _free(rows, active.get(device, [])) for device, rows in cards.items()}
        hosts = await self._machines(ctx, queued, set(cards))
        spare = await self.store.spare_gpus(ctx)
        left = {
            device: room(rows, active.get(device, []), hosts.get(device), now, spare.get(device, 0))
            for device, rows in cards.items()
        }
        repos, _ = await self._repos(ctx, queue.scope_id, queued)
        return (
            [
                Place(
                    d,
                    d in cards,
                    len(rows),
                    len(free.get(d, ())),
                    spare.get(d, 0),
                    sum(1 for s in left[d].seats if s.others) if d in left else 0,
                )
                for d, rows in found.items()
            ],
            waiting_all(queued, queue, cards, free, repos, left),
        )

    async def left(self, ctx: TenantContext, scope_id: str) -> list[Spare]:
        """What each device that takes work has left, and what is on it: for planning."""
        check_scope(ctx, scope_id)
        now, active = self._now(), await self._active(ctx)
        queue = await self.store.queue(ctx, scope_id)
        found: dict[UUID, list[GpuStatus]] = {}
        for card in await self.store.gpus(ctx, queue.allowed_devices or None):
            if card.sampled_at is not None and now - card.sampled_at <= SEEN:
                found.setdefault(card.device_id, []).append(card)
        hosts = await self._sizes(ctx, set(found))
        spare = await self.store.spare_gpus(ctx)
        return [
            Spare(d, rows, room(rows, active.get(d, []), hosts.get(d), now, spare.get(d, 0)))
            for d, rows in found.items()
        ]

    async def _empty(
        self, ctx: TenantContext, queue: Queue, device_id: UUID, queued: list[QueueItem]
    ) -> list[tuple[UUID, list[GpuStatus], Room]]:
        """Other devices with an empty card, seen as if only their empty cards were there."""
        if all((h := homes(i)) is not None and len(h) == 1 for i in queued):
            return []
        now, active, found = self._now(), await self._active(ctx), dict[UUID, list[GpuStatus]]()
        for card in await self.store.gpus(ctx, queue.allowed_devices or None):
            if card.device_id != device_id and card.sampled_at and now - card.sampled_at <= SEEN:
                found.setdefault(card.device_id, []).append(card)
        free = {d: rows for d in found if (rows := _free(found[d], active.get(d, [])))}
        if not free:
            return []
        hosts = await self._machines(ctx, queued, set(free))
        spare = await self.store.spare_gpus(ctx)
        there = []
        for d, rows in free.items():
            all_ = room(found[d], active.get(d, []), hosts.get(d), now, spare.get(d, 0))
            open_ = {c.gpu_index for c in rows}
            seats = tuple(s if s.index in open_ else replace(s, closed=True) for s in all_.seats)
            there.append((d, rows, replace(all_, seats=seats)))
        return there

    async def idle(self, ctx: TenantContext, scope_id: str) -> list[Idle]:
        """Devices with a card that has been empty for a while and that no waiting item can take."""
        check_scope(ctx, scope_id)
        queue, now = await self.store.queue(ctx, scope_id), self._now()
        if queue.held:
            return []
        queued = await self.store.items(ctx, scope_id, states=("queued",))
        items = await self.store.items(ctx, scope_id, states=("done",))
        training = [i for i in queued if i.resources.get("gpus", 1)]
        # One tied to a device is meant to wait for it.
        waits = [i for i in training if i.resources.get("device_id") is None]
        repos, _ = await self._repos(ctx, scope_id, queued)
        active, spare = await self._active(ctx), await self.store.spare_gpus(ctx)
        found: dict[UUID, list[GpuStatus]] = {}
        for card in await self.store.gpus(ctx, queue.allowed_devices or None):
            if card.sampled_at is not None and now - card.sampled_at <= SEEN:
                found.setdefault(card.device_id, []).append(card)
        idle = []
        for d, rows in found.items():
            left = room(rows, active.get(d, []), None, now, spare.get(d, 0))
            others = {s.index for s in left.seats if s.others}
            long = [
                c.gpu_index
                for c in _free(rows, active.get(d, []))
                if c.idle_samples >= IDLE_LONG and c.gpu_index not in others
            ]
            cards = left.within(long)
            used = any(
                i.device_id == d
                and i.resources.get("gpus", 1)
                and i.ended_at is not None
                and now - i.ended_at <= USED
                for i in items
            )
            if not cards or not (waits or used):
                continue
            if any(placeable(i, d, rows, repos, None, spare.get(d, 0)) for i in training):
                continue  # Its worker takes it in a moment, or it waits for memory or threads.
            idle.append(Idle(d, tuple(cards), tuple(i.id for i in waits)))
        return idle

    async def lost(
        self, ctx: TenantContext, scope_id: str, device_id: UUID, known: set[UUID]
    ) -> list[QueueItem]:
        """Close items this device ran whose process is gone, such as after a reboot.

        The worker no longer knows them, and all their cards have stayed empty. A process that
        outlived its worker still holds memory, so it is left alone. Items without a card give no
        such proof and are left alone too.
        """
        check_scope(ctx, scope_id)
        running = await self.store.items(ctx, scope_id, states=("running",))
        now = self._now()
        idle = {
            g.gpu_index
            for g in await self.store.gpus(ctx, (device_id,))
            if g.idle_samples >= GONE_SAMPLES and g.sampled_at and now - SEEN <= g.sampled_at <= now
        }
        gone: list[QueueItem] = []
        for item in running:
            cards = item.resources.get("assigned")
            if (
                item.device_id != device_id
                or item.id in known
                or not isinstance(cards, list)
                or not cards
                or not idle.issuperset(cards)
            ):
                continue
            try:
                closed = await self.store.transition(
                    ctx,
                    item.id,
                    ("running",),
                    "done",
                    self._now(),
                    expected_version=item.version,
                    note=LOST,
                )
            except QueueChanged:
                continue
            await self._changed(ctx, closed.variant_id)
            gone.append(closed)
        return gone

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
        now = self._now()
        if any(g.sampled_at is None or not now - SEEN <= g.sampled_at <= now for g in samples):
            return None
        active = (await self._active(ctx)).get(device_id, [])
        free = _free(samples, active)
        queued = await self.store.items(ctx, scope_id, states=("queued",))
        repos, paths = await self._repos(ctx, scope_id, queued)
        hosts = await self._machines(ctx, queued, {device_id})
        spare = (await self.store.spare_gpus(ctx)).get(device_id, 0)
        left = room(samples, active, hosts.get(device_id), self._now(), spare)
        empty = await self._empty(ctx, queue, device_id, queued)
        picked = choose(
            queued,
            device_id,
            free,
            queue.backfill,
            repos,
            samples,
            left,
            lambda i: any(fits(i, d, cards, repos, there) for d, cards, there in empty),
        )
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
                expected_version=item.version,  # Its needs may have been changed just now.
                expected_revision=queue.revision,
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
            if (path := paths.get((str(code.get("repo")), device_id))) is not None:
                env["MANTLE_CODE_PATH"] = path
        return Claim(replace(claimed, workdir=workdir_on(claimed, device_id)), gpus, env)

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
