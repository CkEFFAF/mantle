"""Job receipts under the current device registration and dispatch lease."""

from datetime import datetime
from typing import Literal, cast
from uuid import UUID

from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .protocol import Owner
from .registry import tenant_query
from .sync_protocol import Decision, Dispatch, LateResult, Report
from .tasks import PostgresTaskStore
from .tasks_protocol import run_event

# A device may have discarded its acknowledged report before the supervisor
# checkpointed. Once the run loses authority, expose such a result as evidence.
_REVIEWABLE = """
    (r.result='fenced' OR (
        r.result='applied'
        AND coalesce(j.checkpoint->'next_step','0'::jsonb) <= to_jsonb(e.step)
        AND j.error_code IS DISTINCT FROM 'device_step_failed'
        AND (j.status <> 'running' OR j.lease_epoch <> e.epoch
            OR j.device_id IS DISTINCT FROM e.holder_device
            OR j.lease_expires_at IS NULL OR j.lease_expires_at <= $2
            OR d.revoked_at IS NOT NULL)
    ))
"""


_LATE = f"""
SELECT r.*,e.epoch,e.step FROM public.device_outbox_receipts r
JOIN public.sync_epochs e ON e.owner_id=r.owner_id AND e.holder_device=r.device_id AND e.dispatch_id=r.dispatch_id
JOIN public.runs j ON j.id=e.run_id AND j.owner_id=e.owner_id
JOIN public.devices d ON d.id=e.holder_device AND d.owner_id=e.owner_id
WHERE e.run_id=$1 AND r.kind='run.result' AND {_REVIEWABLE}
ORDER BY r.received_at DESC,r.seq DESC LIMIT 100
"""

_ADOPT = f"""
UPDATE public.device_outbox_receipts r SET adopted_at=$2 FROM public.sync_epochs e
JOIN public.runs j ON j.id=e.run_id AND j.owner_id=e.owner_id
JOIN public.devices d ON d.id=e.holder_device AND d.owner_id=e.owner_id
 WHERE e.owner_id=r.owner_id AND e.holder_device=r.device_id AND e.dispatch_id=r.dispatch_id
  AND e.run_id=$1 AND e.dispatch_id=$3 AND r.kind='run.result' AND {_REVIEWABLE}
  AND r.adopted_at IS NULL RETURNING e.epoch,e.step,r.device_id
"""

_LIVE = """
    SELECT r.id FROM public.runs r JOIN public.devices d ON d.owner_id=r.owner_id AND d.id=r.device_id
     WHERE r.id=$1 AND r.device_id=$2 AND r.status='running' AND r.lease_epoch=$3
       AND r.lease_expires_at>$4 AND d.revoked_at IS NULL
       AND r.checkpoint->'in_flight'='true'::jsonb AND r.checkpoint->>'next_step'=$5
       FOR SHARE OF r,d
"""


async def _live(conn: Connection, item: Dispatch, now: datetime) -> bool:
    return bool(
        await conn.fetchval(_LIVE, item.run_id, item.device, item.epoch, now, str(item.step))
    )


def _event(ctx: TenantContext, item: Dispatch, adopted: bool) -> EventDraft:
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("user", ctx.user_id, "session")
        if adopted
        else EventActor("system", None, "internal"),
        "outbox.adopted" if adopted else "outbox.fenced",
        {
            "user_id": str(ctx.user_id),
            "device_id": str(item.device),
            "run_id": str(item.run_id),
            "lease_epoch": item.epoch,
        },
    )


async def _classify(
    conn: Connection, ctx: TenantContext, device: UUID, batch: list[Report]
) -> list[Dispatch | Literal["rejected", "duplicate"]]:
    """The caller holds the device advisory lock through persistence of the whole batch."""
    steps: dict[UUID, Dispatch] = {}
    latest: dict[UUID, Report] = {}
    for row in await conn.fetch(
        """
        SELECT e.dispatch_id,e.run_id,e.epoch,e.step,r.seq,r.kind,r.payload
        FROM public.sync_epochs e
        LEFT JOIN LATERAL (
            SELECT seq,kind,payload FROM public.device_outbox_receipts
            WHERE owner_id=e.owner_id AND device_id=e.holder_device AND dispatch_id=e.dispatch_id
            ORDER BY seq DESC LIMIT 1
        ) r ON true
        WHERE e.owner_id=$1 AND e.holder_device=$2 AND e.dispatch_id=ANY($3::uuid[])
        """,
        ctx.user_id,
        device,
        [item.dispatch_id for item in batch],
    ):
        key = row["dispatch_id"]
        steps[key] = Dispatch(key, row["run_id"], device, row["epoch"], row["step"])
        if row["seq"] is not None:
            latest[key] = Report(
                row["seq"], key, row["run_id"], row["epoch"], row["kind"], row["payload"]
            )
    prior = {
        row["seq"]: (row["dispatch_id"], row["kind"], row["payload"])
        for row in await conn.fetch(
            """
            SELECT seq,dispatch_id,kind,payload FROM public.device_outbox_receipts
            WHERE owner_id=$1 AND device_id=$2 AND seq=ANY($3::bigint[])
            """,
            ctx.user_id,
            device,
            [item.seq for item in batch],
        )
    }
    # Include accepted rows in both indexes immediately. Later entries in the same
    # transaction must see a terminal receipt, a higher percent or a used sequence.
    actions: list[Dispatch | Literal["rejected", "duplicate"]] = []
    for report in batch:
        item = steps.get(report.dispatch_id)
        identity = report.dispatch_id, report.kind, report.payload
        last = latest.get(report.dispatch_id)
        if not item or item.run_id != report.run_id or item.epoch != report.epoch:
            actions.append("rejected")
        elif report.seq in prior:
            actions.append("duplicate" if prior[report.seq] == identity else "rejected")
        elif last and (
            last.kind == "run.result"
            or last.seq >= report.seq
            or (
                report.kind == "run.progress"
                and cast(int, last.payload["percent"]) >= cast(int, report.payload["percent"])
            )
        ):
            actions.append("rejected")
        else:
            actions.append(item)
            prior[report.seq] = identity
            latest[item.id] = report
    return actions


class PostgresDeviceSync:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._events = PostgresEventLog(db, clock)
        self._clock = clock
        self._tasks = PostgresTaskStore(db, self._events)

    @tenant_query
    async def arm(self, ctx: TenantContext, item: Dispatch, now: datetime) -> bool:
        async with self._db.tenant_transaction(ctx) as conn:
            if not await _live(conn, item, now):
                return False
            return bool(
                await conn.fetchval(
                    """
                INSERT INTO public.sync_epochs(owner_kind,owner_id,resource,dispatch_id,run_id,epoch,step,holder_device,updated_at)
                VALUES('user',$1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT DO NOTHING RETURNING dispatch_id
            """,
                    ctx.user_id,
                    f"run:{item.run_id}:{item.epoch}:{item.step}",
                    item.id,
                    item.run_id,
                    item.epoch,
                    item.step,
                    item.device,
                    now,
                )
            )

    @tenant_query
    async def receive(
        self, ctx: TenantContext, device: UUID, batch: list[Report], now: datetime
    ) -> list[Decision]:
        decisions: list[Decision] = []
        fenced: list[Dispatch] = []
        updates: dict[UUID, EventDraft] = {}
        async with self._db.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._db, ctx)
            if not await conn.fetchval(
                "SELECT id FROM public.devices WHERE id=$1 AND revoked_at IS NULL FOR SHARE", device
            ):
                return ["rejected" for _ in batch]
            await conn.execute(
                "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended($1,50))",
                str(device),
            )
            actions = await _classify(conn, ctx, device, batch)
            run_ids = {item.run_id for item in actions if isinstance(item, Dispatch)}
            if not run_ids:
                return [item for item in actions if not isinstance(item, Dispatch)]
            runs = await self._tasks._locked_runs(conn, run_ids)
            progress: dict[UUID, int] = {}
            receipts = []
            for report, action in zip(batch, actions, strict=True):
                if not isinstance(action, Dispatch):
                    decisions.append(action)
                    continue
                run = runs.get(action.run_id)
                # Check the lease after acquiring the locks, even if the batch waited.
                status: Decision = (
                    "applied"
                    if run and await _live(conn, action, max(now, self._clock.now()))
                    else "fenced"
                )
                if status == "applied" and report.kind == "run.progress" and run:
                    progress[run.task_id] = cast(int, report.payload["percent"])
                    updates[run.id] = run_event(ctx, run, "run.progress")
                receipts.append(
                    (
                        ctx.user_id,
                        device,
                        report.seq,
                        action.id,
                        now,
                        report.kind,
                        report.payload,
                        status,
                    )
                )
                if status == "fenced" and report.kind == "run.result":
                    fenced.append(action)
                decisions.append(status)
            if progress:
                await conn.executemany(
                    """
                    UPDATE public.tasks SET progress = progress || jsonb_build_object('step_percent',LEAST($2::int,99))
                    WHERE id=$1
                    """,
                    list(progress.items()),
                )
            await conn.executemany(
                """
                INSERT INTO public.device_outbox_receipts(owner_kind,owner_id,device_id,seq,dispatch_id,received_at,kind,payload,result)
                VALUES('user',$1,$2,$3,$4,$5,$6,$7,$8)
                """,
                receipts,
            )
            for event in updates.values():
                await self._events.append(ctx, event, uow=unit)
            for item in fenced:
                await self._events.append(ctx, _event(ctx, item, False), uow=unit)
        return decisions

    @tenant_query
    async def outcome(self, ctx: TenantContext, item: Dispatch, now: datetime) -> JsonObject | None:
        async with self._db.tenant_transaction(ctx) as conn:
            if not await _live(conn, item, now):
                return None
            row = await conn.fetchrow(
                """
                SELECT r.payload FROM public.device_outbox_receipts r JOIN public.sync_epochs e
                 ON e.owner_id=r.owner_id AND e.holder_device=r.device_id AND e.dispatch_id=r.dispatch_id
                WHERE r.device_id=$1 AND r.dispatch_id=$2 AND e.run_id=$3 AND e.epoch=$4 AND e.step=$5
                  AND r.kind='run.result' AND r.result='applied'
            """,
                item.device,
                item.id,
                item.run_id,
                item.epoch,
                item.step,
            )
            return dict(row["payload"]) if row else None

    @tenant_query
    async def late(self, ctx: TenantContext, run: UUID) -> list[LateResult]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _LATE,
                run,
                self._clock.now(),
            )
            return [
                LateResult(
                    Dispatch(r["dispatch_id"], run, r["device_id"], r["epoch"], r["step"]),
                    r["payload"],
                    r["received_at"],
                    r["adopted_at"],
                )
                for r in rows
            ]

    @tenant_query
    async def adopt(self, ctx: TenantContext, run: UUID, key: UUID, now: datetime) -> bool:
        async with self._db.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(
                _ADOPT,
                run,
                now,
                key,
            )
            if row is None:
                return False
            item = Dispatch(key, run, row["device_id"], row["epoch"], row["step"])
            await self._events.append(ctx, _event(ctx, item, True), uow=unit)
            return True
