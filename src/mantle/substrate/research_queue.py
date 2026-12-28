"""Experiment queue and GPU status store (0069). Fixed statements only."""

import json
from collections.abc import Collection
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .registry import tenant_query
from .research_audit import audit_change
from .research_changes import ResearchChanges
from .research_protocol import SIDE_TAG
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

_Q = "scope_id,revision,backfill,allowed_devices,held,held_reason"
_Q_ENSURE = (
    "INSERT INTO public.research_queues(owner_kind,owner_id,scope_id) VALUES ('user',$1,$2)"
    " ON CONFLICT (owner_id,owner_kind,scope_id) DO NOTHING"
)
_Q_LOCK = (
    "SELECT " + _Q + " FROM public.research_queues WHERE owner_id=$1 AND scope_id=$2 FOR UPDATE"
)
_Q_GET = "SELECT " + _Q + " FROM public.research_queues WHERE owner_id=$1 AND scope_id=$2"
_Q_SET = (
    "UPDATE public.research_queues SET backfill=$3,allowed_devices=$4,revision=revision+1"
    " WHERE owner_id=$1 AND scope_id=$2 RETURNING " + _Q
)
_Q_HOLD = (
    "UPDATE public.research_queues SET held=$3,held_reason=$4,revision=revision+1"
    " WHERE owner_id=$1 AND scope_id=$2 RETURNING " + _Q
)
_Q_BUMP = (
    "UPDATE public.research_queues SET revision=revision+1 WHERE owner_id=$1 AND scope_id=$2"
    " RETURNING revision"
)

_I = (
    "id,scope_id,variant_id,command,workdir,rank,state,resources,env,submitted_by,submitted_at,"
    "device_id,lease_until,started_at,ended_at,run_id,note,version,course"
)
_I_LIST = (
    "SELECT " + _I + " FROM public.research_queue_items WHERE owner_id=$1"
    " AND ($2::text IS NULL OR scope_id=$2) AND state=ANY($3::text[])"
    " ORDER BY state<>'running', state<>'dispatching', rank, submitted_at DESC LIMIT 500"
)
_RECENT = f"""
    WITH ranked AS (
        SELECT q.id, row_number() OVER (
            PARTITION BY ($3::text=ANY(i.tags))
            ORDER BY COALESCE(q.ended_at,q.submitted_at) DESC,q.id DESC
        ) AS position
        FROM public.research_queue_items q
        JOIN public.research_variants v ON v.owner_id=q.owner_id AND v.id=q.variant_id
        JOIN public.research_ideas i ON i.owner_id=q.owner_id AND i.id=v.idea_id
            AND i.scope_id=q.scope_id
        WHERE q.owner_id=$1 AND q.scope_id=$2 AND q.state IN ('done','cancelled','failed_to_start')
    )
    SELECT {_I} FROM public.research_queue_items
    WHERE owner_id=$1 AND scope_id=$2 AND id IN (SELECT id FROM ranked WHERE position<=$4)
    ORDER BY COALESCE(ended_at,submitted_at) DESC,id DESC
"""
_EPOCHS = """
    SELECT q.id, q.run_id, e.config->>'epochs' AS epochs, m.step, m.value
    FROM public.research_queue_items q
    JOIN public.research_variants v ON v.owner_id=q.owner_id AND v.id=q.variant_id
    JOIN public.research_ideas i ON i.owner_id=q.owner_id AND i.id=v.idea_id
        AND i.scope_id=q.scope_id
    JOIN public.research_runs r ON r.owner_id=q.owner_id AND r.queue_item_id=q.id
        AND r.variant_id=q.variant_id AND r.experiment_id=q.run_id AND r.end_reason IS NULL
    JOIN public.experiments e ON e.owner_id=q.owner_id AND e.id=q.run_id
    CROSS JOIN LATERAL (
        SELECT step,value FROM public.experiment_metrics
        WHERE owner_id=q.owner_id AND experiment_id=q.run_id AND key='epoch_seconds'
        ORDER BY step DESC LIMIT 5
    ) AS m
    WHERE q.owner_id=$1 AND q.scope_id=$2 AND q.state='running' AND e.status='running'
      AND jsonb_typeof(e.config->'epochs')='number'
      AND e.config->>'epochs' ~ '^[1-9][0-9]{0,9}$'
    ORDER BY q.id,m.step DESC
"""
_TRAININGS = """
    SELECT q.id,q.run_id,q.variant_id,i.slug||'/'||v.slug AS ref,q.command,q.submitted_by,q.course,
        q.env->>'MANTLE_LOOK_AT' AS env,e.summary->'_look_at' AS said,
        e.summary->'_progress' AS told,e.summary->'_log_progress' AS seen,
        e.config->'epochs' AS epochs,
        (SELECT x.config->'epochs' FROM public.experiments x
         JOIN public.research_runs y ON y.owner_id=x.owner_id AND y.experiment_id=x.id
         JOIN public.research_variants w ON w.owner_id=y.owner_id AND w.id=y.variant_id
         JOIN public.research_ideas j ON j.owner_id=w.owner_id AND j.id=w.idea_id
         WHERE x.owner_id=q.owner_id AND j.scope_id=q.scope_id
           AND jsonb_typeof(x.config->'epochs')='number'
         ORDER BY x.created_at DESC,x.id LIMIT 1) AS usual
    FROM public.research_queue_items q
    JOIN public.research_variants v ON v.owner_id=q.owner_id AND v.id=q.variant_id
    JOIN public.research_ideas i ON i.owner_id=q.owner_id AND i.id=v.idea_id
        AND i.scope_id=q.scope_id
    JOIN public.research_runs r ON r.owner_id=q.owner_id AND r.queue_item_id=q.id
        AND r.variant_id=q.variant_id AND r.experiment_id=q.run_id AND r.end_reason IS NULL
    JOIN public.experiments e ON e.owner_id=q.owner_id AND e.id=q.run_id
    WHERE q.owner_id=$1 AND q.scope_id=$2 AND q.state='running' AND e.status='running'
    ORDER BY q.started_at,q.id
"""
_COURSE = """
    UPDATE public.research_queue_items SET course=$3
    WHERE owner_id=$1 AND id=$2 AND state='running' AND run_id=$4 AND course IS DISTINCT FROM $3
"""
_I_UNSEEN = (
    "SELECT EXISTS (SELECT 1 FROM public.research_queue_items WHERE owner_id=$1 AND device_id=$2"
    " AND state IN ('dispatching','running') AND id<>ALL($3::uuid[]))"
)
_I_GET = "SELECT " + _I + " FROM public.research_queue_items WHERE owner_id=$1 AND id=$2"
_I_COUNT = (
    "SELECT count(*) FROM public.research_queue_items WHERE owner_id=$1 AND scope_id=$2"
    " AND state='queued'"
)
_I_NEW = (
    "INSERT INTO public.research_queue_items(owner_kind,owner_id,id,scope_id,variant_id,rank,state,"
    "command,workdir,resources,env,submitted_by,submitted_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,'queued',$6,$7,$8,$9,$10,$11) RETURNING " + _I
)
_I_QUEUED = (
    "SELECT id,version FROM public.research_queue_items WHERE owner_id=$1 AND scope_id=$2 AND state='queued'"
    " ORDER BY rank FOR UPDATE"
)
_I_RANK = (
    "UPDATE public.research_queue_items AS q SET rank=o.ord-1, version=q.version+1"
    " FROM unnest($3::uuid[]) WITH ORDINALITY AS o(id, ord)"
    " WHERE q.owner_id=$1 AND q.scope_id=$2 AND q.id=o.id"
)
_I_SCOPE = "SELECT scope_id FROM public.research_queue_items WHERE owner_id=$1 AND id=$2"
_I_LOCK = "SELECT state,rank,version,run_id FROM public.research_queue_items WHERE owner_id=$1 AND id=$2 FOR UPDATE"
_I_MOVE = (
    "UPDATE public.research_queue_items SET state=$3,"
    " device_id=CASE WHEN $3='queued' THEN NULL ELSE coalesce($4,device_id) END, lease_until=$5,"
    " run_id=CASE WHEN $3='queued' THEN NULL ELSE coalesce($6,run_id) END,"
    " course=CASE WHEN $3='queued' THEN NULL ELSE course END,"
    " note=coalesce($7,note), resources=coalesce($8,resources), env=coalesce($11,env),"
    " started_at=CASE WHEN $3='queued' THEN NULL WHEN $3='running' AND started_at IS NULL THEN $9 ELSE started_at END,"
    " ended_at=CASE WHEN $3 IN ('done','cancelled','failed_to_start') THEN $9 ELSE NULL END,"
    " rank=CASE WHEN $3='queued' THEN $10 ELSE rank END, version=version+1"
    " WHERE owner_id=$1 AND id=$2 RETURNING " + _I
)
_I_CLOSE_GAP = (
    "UPDATE public.research_queue_items SET rank=rank-1 WHERE owner_id=$1 AND scope_id=$2"
    " AND state='queued' AND rank>$3"
)

_G = (
    "device_id,gpu_index,name,uuid,util_pct,mem_used_mb,mem_total_mb,temp_c,processes,sampled_at,"
    "idle_samples"
)
_G_LIST = (
    "SELECT " + _G + " FROM public.device_gpu_status WHERE owner_id=$1"
    " AND ($2::uuid[] IS NULL OR device_id=ANY($2::uuid[])) ORDER BY device_id, gpu_index LIMIT 512"
)
_G_LOCK = (
    "SELECT id FROM public.devices WHERE owner_id=$1 AND id=$2 AND revoked_at IS NULL"
    " FOR NO KEY UPDATE"
)
_G_RESET = (
    "UPDATE public.device_gpu_status SET idle_samples=0"
    " WHERE owner_id=$1 AND device_id=$2 AND gpu_index=ANY($3::int[])"
)
_G_PREV = (
    "SELECT gpu_index,uuid,idle_samples FROM public.device_gpu_status"
    " WHERE owner_id=$1 AND device_id=$2 AND sampled_at BETWEEN $3 AND $4"
)
_G_DROP = "DELETE FROM public.device_gpu_status WHERE owner_id=$1 AND device_id=$2"
_G_PUT = (
    "INSERT INTO public.device_gpu_status(owner_kind,owner_id,device_id,gpu_index,name,uuid,util_pct,"
    "mem_used_mb,mem_total_mb,temp_c,processes,idle_samples,sampled_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) RETURNING " + _G
)
_S_LIST = "SELECT id,spare_gpus FROM public.devices WHERE owner_id=$1 AND spare_gpus>0"
_S_SET = "UPDATE public.devices SET spare_gpus=$3 WHERE owner_id=$1 AND id=$2 RETURNING id"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _queue(r: asyncpg.Record) -> Queue:
    return Queue(
        r["scope_id"],
        r["revision"],
        r["backfill"],
        tuple(r["allowed_devices"]),
        r["held"],
        r["held_reason"],
    )


def _item(r: asyncpg.Record) -> QueueItem:
    return QueueItem(
        r["id"],
        r["scope_id"],
        r["variant_id"],
        r["command"],
        r["workdir"],
        r["rank"],
        r["state"],
        _json(r["resources"]) or {},
        _json(r["env"]) or {},
        _json(r["submitted_by"]) or {},
        r["submitted_at"],
        r["device_id"],
        r["lease_until"],
        r["started_at"],
        r["ended_at"],
        r["run_id"],
        r["note"],
        r["version"],
        _json(r["course"]),
    )


def _count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 2**31 else None


def _training(r: asyncpg.Record) -> Training:
    reports = [p for p in (_json(r["told"]), _json(r["seen"])) if isinstance(p, dict)]
    reports = [p for p in reports if p.get("unit", "epoch") == "epoch"]
    done = [n for p in reports if (n := _count(p.get("done"))) is not None]
    totals = [_count(p.get("total")) for p in reports]
    said = _json(r["said"])
    return Training(
        r["id"],
        r["run_id"],
        r["variant_id"],
        r["ref"],
        r["command"],
        max(done, default=None),
        next((n for n in (*totals, _count(_json(r["epochs"]))) if n), None),
        _count(_json(r["usual"])) or None,
        tuple(n for n in said if type(n) is int) if isinstance(said, list) else None,
        r["env"],
        _json(r["submitted_by"]) or {},
        _json(r["course"]),
    )


def _gpu(r: asyncpg.Record) -> GpuStatus:
    return GpuStatus(
        r["device_id"],
        r["gpu_index"],
        r["name"],
        r["uuid"],
        r["util_pct"],
        r["mem_used_mb"],
        r["mem_total_mb"],
        r["temp_c"],
        tuple(_json(r["processes"]) or ()),
        r["sampled_at"],
        r["idle_samples"],
    )


class PostgresQueueStore(ResearchChanges):
    @tenant_query
    async def queue(self, ctx: TenantContext, scope_id: str) -> Queue:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_Q_GET, ctx.user_id, scope_id)
        return _queue(row) if row else Queue(scope_id)

    @tenant_query
    async def set_queue(
        self, ctx: TenantContext, queue: Queue, *, expected_revision: int | None = None
    ) -> Queue:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            await conn.execute(_Q_ENSURE, ctx.user_id, queue.scope_id)
            if expected_revision is not None:
                locked = await conn.fetchrow(_Q_LOCK, ctx.user_id, queue.scope_id)
                assert locked is not None
                if locked["revision"] != expected_revision:
                    raise QueueChanged(locked["revision"])
            row = await conn.fetchrow(
                _Q_SET, ctx.user_id, queue.scope_id, queue.backfill, list(queue.allowed_devices)
            )
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.queue.configure",
                ctx.user_id,
                row["scope_id"],
                before=row["revision"] - 1,
                after=row["revision"],
                inverse=None,
            )
            await self._changed(
                ctx, unit, row["scope_id"], "research.queue.changed", revision=row["revision"]
            )
        return _queue(row)

    @tenant_query
    async def hold(self, ctx: TenantContext, scope_id: str, held: bool, reason: str = "") -> Queue:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            await conn.execute(_Q_ENSURE, ctx.user_id, scope_id)
            row = await conn.fetchrow(_Q_HOLD, ctx.user_id, scope_id, held, reason[:500])
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.queue.hold",
                ctx.user_id,
                row["scope_id"],
                before=row["revision"] - 1,
                after=row["revision"],
                inverse=None,
            )
            await self._changed(
                ctx, unit, row["scope_id"], "research.queue.changed", revision=row["revision"]
            )
        return _queue(row)

    @tenant_query
    async def items(
        self, ctx: TenantContext, scope_id: str | None, *, states: tuple[str, ...] = LIVE
    ) -> list[QueueItem]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [
                _item(r) for r in await conn.fetch(_I_LIST, ctx.user_id, scope_id, list(states))
            ]

    @tenant_query
    async def recent(self, ctx: TenantContext, scope_id: str) -> list[QueueItem]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_RECENT, ctx.user_id, scope_id, SIDE_TAG, RECENT_PER_KIND)
        return [_item(row) for row in rows]

    @tenant_query
    async def epoch_samples(self, ctx: TenantContext, scope_id: str) -> dict[UUID, EpochSamples]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_EPOCHS, ctx.user_id, scope_id)
        result: dict[UUID, EpochSamples] = {}
        for row in rows:
            prev = result.get(row["id"])
            points = prev.points if prev is not None else ()
            result[row["id"]] = EpochSamples(
                row["run_id"], int(row["epochs"]), (*points, (row["step"], row["value"]))
            )
        return result

    @tenant_query
    async def trainings(self, ctx: TenantContext, scope_id: str) -> list[Training]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_training(r) for r in await conn.fetch(_TRAININGS, ctx.user_id, scope_id)]

    @tenant_query
    async def set_course(
        self, ctx: TenantContext, item_id: UUID, run_id: UUID, course: JsonObject | None
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            await conn.execute(_COURSE, ctx.user_id, item_id, course, run_id)

    @tenant_query
    async def get_item(self, ctx: TenantContext, item_id: UUID) -> QueueItem:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_I_GET, ctx.user_id, item_id)
        if row is None:
            raise QueueNotFound
        return _item(row)

    @tenant_query
    async def submit(
        self, ctx: TenantContext, item: QueueItem, now: datetime
    ) -> tuple[QueueItem, int]:
        check_item(item)
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            await conn.execute(_Q_ENSURE, ctx.user_id, item.scope_id)
            await conn.fetchrow(_Q_LOCK, ctx.user_id, item.scope_id)
            rank = await conn.fetchval(_I_COUNT, ctx.user_id, item.scope_id)
            try:
                row = await conn.fetchrow(
                    _I_NEW,
                    ctx.user_id,
                    item.id,
                    item.scope_id,
                    item.variant_id,
                    rank,
                    item.command,
                    item.workdir,
                    dict(item.resources),
                    dict(item.env),
                    dict(item.submitted_by),
                    now,
                )
            except asyncpg.ForeignKeyViolationError:
                raise QueueNotFound from None
            revision = await conn.fetchval(_Q_BUMP, ctx.user_id, item.scope_id)
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.queue.submit",
                item.id,
                item.scope_id,
                before=revision - 1,
                after=revision,
                inverse={"version": row["version"]},
            )
            await self._changed(
                ctx, unit, item.scope_id, "research.queue.changed", revision=revision
            )
        return _item(row), int(revision)

    @tenant_query
    async def reorder(
        self, ctx: TenantContext, scope_id: str, revision: int, item_ids: list[UUID]
    ) -> int:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            await conn.execute(_Q_ENSURE, ctx.user_id, scope_id)
            locked = await conn.fetchrow(_Q_LOCK, ctx.user_id, scope_id)
            if locked is None:
                raise QueueNotFound
            queue = _queue(locked)
            queued = await conn.fetch(_I_QUEUED, ctx.user_id, scope_id)
            current = [r["id"] for r in queued]
            if (
                queue.revision != revision
                or len(item_ids) != len(current)
                or set(item_ids) != set(current)
            ):
                raise QueueChanged(queue.revision)
            await conn.execute(_I_RANK, ctx.user_id, scope_id, item_ids)
            updated = int(await conn.fetchval(_Q_BUMP, ctx.user_id, scope_id))
            if current:
                # A queued item's resource edits can change its version without
                # touching the queue revision. Protect both on reversal.
                await audit_change(
                    self._db,
                    conn,
                    ctx,
                    "research.queue.reorder",
                    current[0],
                    scope_id,
                    before=queue.revision,
                    after=updated,
                    inverse={
                        "order": [str(key) for key in current],
                        "versions": [r["version"] + 1 for r in queued],
                    },
                )
            await self._changed(ctx, unit, scope_id, "research.queue.changed", revision=updated)
            return updated

    @tenant_query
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
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            # Match reorder's lock order: immutable scope lookup, then queue, then item.
            scope = await conn.fetchval(_I_SCOPE, ctx.user_id, item_id)
            if scope is None:
                raise QueueNotFound
            locked = await conn.fetchrow(_Q_LOCK, ctx.user_id, scope)
            found = await conn.fetchrow(_I_LOCK, ctx.user_id, item_id)
            if locked is None or found is None:
                raise QueueNotFound
            queue = _queue(locked)
            if run_id is not None and found["run_id"] not in (None, run_id):
                raise QueueNotFound
            if found["state"] not in expected or (
                expected_version is not None and found["version"] != expected_version
            ):
                raise QueueChanged(queue.revision)
            if state == "dispatching":
                if await conn.fetchval(_G_LOCK, ctx.user_id, device_id) is None:
                    raise QueueNotFound
                queue.check_dispatch(device_id, expected_revision)
                # The queue of another project may have placed an item here since the cards were
                # counted. The device is locked, so what is there now stays until this commits.
                if seen is not None and await conn.fetchval(
                    _I_UNSEEN, ctx.user_id, device_id, list(seen)
                ):
                    raise QueueChanged(queue.revision)
            rank = 0
            if state == "queued" and found["state"] != "queued":
                rank = int(await conn.fetchval(_I_COUNT, ctx.user_id, scope))
            elif state == "queued":
                rank = found["rank"]
            try:
                row = await conn.fetchrow(
                    _I_MOVE,
                    ctx.user_id,
                    item_id,
                    state,
                    device_id,
                    lease_until,
                    run_id,
                    note,
                    dict(resources) if resources is not None else None,
                    now,
                    rank,
                    dict(env) if env is not None else None,
                )
            except asyncpg.ForeignKeyViolationError:
                raise QueueNotFound from None
            assert row is not None
            moved = _item(row)
            if (
                state == "running"
                and moved.device_id
                and (cards := moved.resources.get("assigned"))
            ):
                # Serialize with report_gpus. Idle samples before this start cannot prove a loss.
                await conn.fetchval(_G_LOCK, ctx.user_id, moved.device_id)
                await conn.execute(_G_RESET, ctx.user_id, moved.device_id, cards)
            if found["state"] == "queued" and state != "queued":
                await conn.execute(_I_CLOSE_GAP, ctx.user_id, scope, found["rank"])
            revision = queue.revision
            if (found["state"] == "queued") != (state == "queued"):
                revision = await conn.fetchval(_Q_BUMP, ctx.user_id, scope)
            action = {
                "queued": "research.queue.requeue",
                "dispatching": "research.queue.dispatch",
                "running": "research.queue.start",
                "done": "research.queue.finish",
                "cancelled": "research.queue.cancel",
                "failed_to_start": "research.queue.fail",
            }[state]
            await audit_change(
                self._db,
                conn,
                ctx,
                action,
                item_id,
                scope,
                before=found["version"],
                after=row["version"],
                inverse=None,
            )
            await self._changed(ctx, unit, scope, "research.queue.changed", revision=revision)
            if state == "dispatching" and found["state"] != "dispatching":
                await self._changed(ctx, unit, scope, "research.queue.dispatched", item_id)
        return moved

    @tenant_query
    async def gpus(
        self, ctx: TenantContext, device_ids: tuple[UUID, ...] | None = None
    ) -> list[GpuStatus]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _G_LIST, ctx.user_id, list(device_ids) if device_ids is not None else None
            )
        return [_gpu(r) for r in rows]

    @tenant_query
    async def report_gpus(
        self, ctx: TenantContext, device_id: UUID, statuses: list[GpuStatus], now: datetime
    ) -> list[GpuStatus]:
        if len(statuses) > 64:
            raise InvalidQueue("gpus")
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_G_LOCK, ctx.user_id, device_id) is None:
                raise QueueNotFound
            previous = {
                (r["gpu_index"], r["uuid"]): r["idle_samples"]
                for r in await conn.fetch(_G_PREV, ctx.user_id, device_id, now - SEEN, now)
            }
            await conn.execute(_G_DROP, ctx.user_id, device_id)
            saved: list[GpuStatus] = []
            for s in statuses:
                count = previous.get((s.gpu_index, s.uuid), 0) + 1 if idle(s) else 0
                try:
                    row = await conn.fetchrow(
                        _G_PUT,
                        ctx.user_id,
                        device_id,
                        s.gpu_index,
                        s.name[:120],
                        s.uuid[:120],
                        max(0, min(100, s.util_pct)),
                        max(0, s.mem_used_mb),
                        max(0, s.mem_total_mb),
                        s.temp_c,
                        [dict(p) for p in s.processes[:64]],
                        count,
                        now,
                    )
                except asyncpg.ForeignKeyViolationError:
                    raise QueueNotFound from None
                assert row is not None
                saved.append(_gpu(row))
        return saved

    @tenant_query
    async def spare_gpus(self, ctx: TenantContext) -> dict[UUID, int]:
        async with self._db.tenant_transaction(ctx) as conn:
            return {r["id"]: r["spare_gpus"] for r in await conn.fetch(_S_LIST, ctx.user_id)}

    @tenant_query
    async def set_spare_gpus(self, ctx: TenantContext, device_id: UUID, count: int) -> None:
        check_spare(count)
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_S_SET, ctx.user_id, device_id, count) is None:
                raise QueueNotFound
