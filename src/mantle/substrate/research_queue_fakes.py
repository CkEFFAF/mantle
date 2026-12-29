"""In-memory queue and GPU status store with the Postgres behaviour."""

from collections.abc import Collection
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .research_protocol import SIDE_TAG, ResearchStore
from .research_queue_protocol import (
    LIVE,
    RECENT_PER_KIND,
    SEEN,
    EpochSamples,
    GpuStatus,
    InvalidQueue,
    ItemState,
    Queue,
    QueueChanged,
    QueueItem,
    QueueNotFound,
    Training,
    check_item,
    check_spare,
    idle,
)


class InMemoryQueueStore:
    def __init__(self, archive: ResearchStore | None = None) -> None:
        self._archive = archive
        self._queues: dict[tuple[UUID, str], Queue] = {}
        self._items: dict[tuple[UUID, UUID], QueueItem] = {}
        self._gpus: dict[tuple[UUID, UUID], list[GpuStatus]] = {}
        self._spare: dict[tuple[UUID, UUID], int] = {}
        self.variants: set[tuple[UUID, UUID]] = set()
        self.devices: set[tuple[UUID, UUID]] = set()
        self.progress: dict[UUID, Training] = {}
        """What runs reported; it belongs to the experiments."""
        self.samples: dict[tuple[UUID, str, UUID, UUID], EpochSamples] = {}
        self.experiments: set[tuple[UUID, UUID]] = set()

    def _q(self, ctx: TenantContext, scope_id: str) -> Queue:
        return self._queues.setdefault((ctx.user_id, scope_id), Queue(scope_id))

    def _bump(self, ctx: TenantContext, scope_id: str) -> int:
        q = self._q(ctx, scope_id)
        self._queues[(ctx.user_id, scope_id)] = replace(q, revision=q.revision + 1)
        return q.revision + 1

    def _queued(self, ctx: TenantContext, scope_id: str) -> list[QueueItem]:
        rows = [
            i
            for (o, _), i in self._items.items()
            if o == ctx.user_id and i.scope_id == scope_id and i.state == "queued"
        ]
        return sorted(rows, key=lambda i: i.rank)

    async def queue(self, ctx: TenantContext, scope_id: str) -> Queue:
        return self._queues.get((ctx.user_id, scope_id), Queue(scope_id))

    async def set_queue(
        self, ctx: TenantContext, queue: Queue, *, expected_revision: int | None = None
    ) -> Queue:
        old = self._q(ctx, queue.scope_id)
        if expected_revision is not None and old.revision != expected_revision:
            raise QueueChanged(old.revision)
        saved = replace(
            queue, revision=old.revision + 1, held=old.held, held_reason=old.held_reason
        )
        self._queues[(ctx.user_id, queue.scope_id)] = saved
        return saved

    async def hold(self, ctx: TenantContext, scope_id: str, held: bool, reason: str = "") -> Queue:
        q = self._q(ctx, scope_id)
        saved = replace(q, held=held, held_reason=reason[:500], revision=q.revision + 1)
        self._queues[(ctx.user_id, scope_id)] = saved
        return saved

    async def items(
        self, ctx: TenantContext, scope_id: str | None, *, states: tuple[str, ...] = LIVE
    ) -> list[QueueItem]:
        rows = [
            i
            for (o, _), i in self._items.items()
            if o == ctx.user_id
            and (scope_id is None or i.scope_id == scope_id)
            and i.state in states
        ]
        return sorted(rows, key=lambda i: (i.state != "running", i.state != "dispatching", i.rank))

    async def recent(self, ctx: TenantContext, scope_id: str) -> list[QueueItem]:
        side: set[UUID] = set()
        if self._archive is not None:
            for idea in await self._archive.ideas(ctx, scope_id):
                if SIDE_TAG in idea.tags:
                    side.update(
                        v.id for v in await self._archive.variants(ctx, idea.id, archived=True)
                    )
        rows = await self.items(ctx, scope_id, states=("done", "cancelled", "failed_to_start"))
        rows.sort(key=lambda i: (i.ended_at or i.submitted_at or datetime.min, i.id), reverse=True)
        remaining = {True: RECENT_PER_KIND, False: RECENT_PER_KIND}
        result = []
        for row in rows:
            category = row.variant_id in side
            if remaining[category]:
                result.append(row)
                remaining[category] -= 1
        return result

    async def epoch_samples(self, ctx: TenantContext, scope_id: str) -> dict[UUID, EpochSamples]:
        result: dict[UUID, EpochSamples] = {}
        for item in await self.items(ctx, scope_id, states=("running",)):
            data = self.samples.get((ctx.user_id, scope_id, item.id, item.variant_id))
            if data and data.run_id == item.run_id:
                result[item.id] = replace(data, points=tuple(sorted(data.points, reverse=True)[:5]))
        return result

    async def trainings(self, ctx: TenantContext, scope_id: str) -> list[Training]:
        return [
            replace(self.progress[item.id], course=item.course, submitted_by=item.submitted_by)
            for item in await self.items(ctx, scope_id, states=("running",))
            if item.id in self.progress
        ]

    async def set_course(
        self, ctx: TenantContext, item_id: UUID, run_id: UUID, course: JsonObject | None
    ) -> None:
        key = (ctx.user_id, item_id)
        item = self._items.get(key)
        if item and item.state == "running" and item.run_id == run_id:
            self._items[key] = replace(item, course=course)

    async def get_item(self, ctx: TenantContext, item_id: UUID) -> QueueItem:
        try:
            return self._items[(ctx.user_id, item_id)]
        except KeyError:
            raise QueueNotFound from None

    async def submit(
        self, ctx: TenantContext, item: QueueItem, now: datetime
    ) -> tuple[QueueItem, int]:
        check_item(item)
        if (ctx.user_id, item.variant_id) not in self.variants:
            raise QueueNotFound
        saved = replace(
            item,
            rank=len(self._queued(ctx, item.scope_id)),
            state="queued",
            submitted_at=now,
            version=1,
        )
        self._items[(ctx.user_id, item.id)] = saved
        return saved, self._bump(ctx, item.scope_id)

    async def reorder(
        self, ctx: TenantContext, scope_id: str, revision: int, item_ids: list[UUID]
    ) -> int:
        q = self._q(ctx, scope_id)
        current = [i.id for i in self._queued(ctx, scope_id)]
        if q.revision != revision or len(item_ids) != len(current) or set(item_ids) != set(current):
            raise QueueChanged(q.revision)
        for rank, item_id in enumerate(item_ids):
            old = self._items[(ctx.user_id, item_id)]
            self._items[(ctx.user_id, item_id)] = replace(old, rank=rank, version=old.version + 1)
        return self._bump(ctx, scope_id)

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
        expected_revision: int | None = None,
        seen: Collection[UUID] | None = None,
        note: str | None = None,
        resources: JsonObject | None = None,
        env: JsonObject | None = None,
    ) -> QueueItem:
        if note is not None and len(note) > 2000:
            raise InvalidQueue("note")
        old = await self.get_item(ctx, item_id)
        if run_id is not None and old.run_id not in (None, run_id):
            raise QueueNotFound
        if old.state not in expected or (
            expected_version is not None and old.version != expected_version
        ):
            raise QueueChanged(self._q(ctx, old.scope_id).revision)
        if device_id is not None and (ctx.user_id, device_id) not in self.devices:
            raise QueueNotFound
        if state == "dispatching":
            if device_id is None:
                raise QueueNotFound
            self._q(ctx, old.scope_id).check_dispatch(device_id, expected_revision)
            if seen is not None and any(
                owner == ctx.user_id
                and i.device_id == device_id
                and i.state in ("dispatching", "running")
                and i.id not in seen
                for (owner, _), i in self._items.items()
            ):
                raise QueueChanged(self._q(ctx, old.scope_id).revision)
        if run_id is not None and (ctx.user_id, run_id) not in self.experiments:
            raise QueueNotFound
        rank = old.rank
        if state == "queued" and old.state != "queued":
            rank = len(self._queued(ctx, old.scope_id))
        saved = replace(
            old,
            state=state,
            rank=rank,
            device_id=None if state == "queued" else device_id or old.device_id,
            lease_until=lease_until,
            run_id=None if state == "queued" else run_id or old.run_id,
            course=None if state == "queued" else old.course,
            note=note if note is not None else old.note,
            resources=resources if resources is not None else old.resources,
            env=env if env is not None else old.env,
            started_at=None
            if state == "queued"
            else old.started_at or (now if state == "running" else None),
            ended_at=now if state in ("done", "cancelled", "failed_to_start") else None,
            version=old.version + 1,
        )
        self._items[(ctx.user_id, item_id)] = saved
        cards = saved.resources.get("assigned")
        if state == "running" and saved.device_id and isinstance(cards, list) and cards:
            key = (ctx.user_id, saved.device_id)
            self._gpus[key] = [
                replace(g, idle_samples=0) if g.gpu_index in cards else g
                for g in self._gpus.get(key, [])
            ]
        if old.state == "queued" and state != "queued":
            for other in self._queued(ctx, old.scope_id):
                if other.rank > old.rank:
                    self._items[(ctx.user_id, other.id)] = replace(other, rank=other.rank - 1)
        if (old.state == "queued") != (state == "queued"):
            self._bump(ctx, old.scope_id)
        return saved

    async def gpus(
        self, ctx: TenantContext, device_ids: tuple[UUID, ...] | None = None
    ) -> list[GpuStatus]:
        return [
            g
            for (o, d), rows in sorted(self._gpus.items(), key=lambda kv: str(kv[0][1]))
            if o == ctx.user_id and (device_ids is None or d in device_ids)
            for g in rows
        ]

    async def report_gpus(
        self, ctx: TenantContext, device_id: UUID, statuses: list[GpuStatus], now: datetime
    ) -> list[GpuStatus]:
        if len(statuses) > 64:
            raise InvalidQueue("gpus")
        if (ctx.user_id, device_id) not in self.devices:
            raise QueueNotFound
        previous = {
            (g.gpu_index, g.uuid): g.idle_samples
            for g in self._gpus.get((ctx.user_id, device_id), [])
            if g.sampled_at is not None and now - SEEN <= g.sampled_at <= now
        }
        saved = [
            replace(
                s,
                device_id=device_id,
                sampled_at=now,
                idle_samples=previous.get((s.gpu_index, s.uuid), 0) + 1 if idle(s) else 0,
            )
            for s in statuses
        ]
        self._gpus[(ctx.user_id, device_id)] = saved
        return saved

    async def spare_gpus(self, ctx: TenantContext) -> dict[UUID, int]:
        return {d: n for (o, d), n in self._spare.items() if o == ctx.user_id and n}

    async def set_spare_gpus(self, ctx: TenantContext, device_id: UUID, count: int) -> None:
        check_spare(count)
        if (ctx.user_id, device_id) not in self.devices:
            raise QueueNotFound
        self._spare[(ctx.user_id, device_id)] = count
