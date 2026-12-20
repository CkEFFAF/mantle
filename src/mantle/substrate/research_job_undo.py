"""Restore a queue permutation, retract an unclaimed submission or restore an outcome."""

from uuid import UUID

from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext

from .actions_protocol import Action, ActionConflict, ActionMissing, ActionUnavailable
from .database import Connection, Database
from .events import PostgresEventLog
from .protocol import UnitOfWork
from .research_changes import ResearchChanges
from .research_queue import _I_CLOSE_GAP, _I_QUEUED, _I_RANK, _Q_BUMP, _Q_LOCK
from .research_runs import _GET, _LOCK_RUN, _QUEUE_SCOPE, _revision

_CANCEL = """
    UPDATE public.research_queue_items SET state='cancelled',ended_at=$4,version=version+1
    WHERE owner_id=$1 AND scope_id=$2 AND id=$3 AND state='queued' AND version=$5
      AND device_id IS NULL AND run_id IS NULL AND started_at IS NULL AND lease_until IS NULL
    RETURNING rank
"""
_RUN_LOCK = _GET + " FOR UPDATE"
_RESTORE = """
    UPDATE public.research_runs SET outcome=$3,outcome_note=$4,updated_at=$5
    WHERE owner_id=$1 AND experiment_id=$2 AND xmin::text::bigint=$6
    RETURNING experiment_id
"""


async def _restore_queue(
    conn: Connection, ctx: TenantContext, row: Action, inverse: JsonObject, clock: Clock
) -> int:
    key = (ctx.user_id, row.scope_id)
    queue = await conn.fetchrow(_Q_LOCK, *key)
    if queue is None:
        raise ActionUnavailable
    if queue["revision"] != row.after_version:
        raise ActionConflict(row.after_version, queue["revision"])
    if row.action == "research.queue.submit":
        version = inverse.get("version")
        if type(version) is not int or version != 1:
            raise ActionUnavailable
        rank = await conn.fetchval(_CANCEL, *key, row.target_id, clock.now(), version)
        if rank is None:
            raise ActionUnavailable
        await conn.execute(_I_CLOSE_GAP, *key, rank)
    else:
        order = inverse.get("order")
        versions = inverse.get("versions")
        if (
            not isinstance(order, list)
            or not isinstance(versions, list)
            or len(order) != len(versions)
        ):
            raise ActionUnavailable
        try:
            ids = [UUID(str(key_id)) for key_id in order]
        except ValueError:
            raise ActionUnavailable from None
        if not ids or ids[0] != row.target_id or len(set(ids)) != len(ids):
            raise ActionUnavailable
        current = {r["id"]: r["version"] for r in await conn.fetch(_I_QUEUED, *key)}
        if current != dict(zip(ids, versions, strict=True)):
            raise ActionUnavailable
        await conn.execute(_I_RANK, *key, ids)
    return int(await conn.fetchval(_Q_BUMP, *key))


async def undo_job(
    db: Database,
    ctx: TenantContext,
    row: Action,
    inverse: JsonObject,
    work: UnitOfWork,
    clock: Clock,
) -> None:
    if row.target_owner_id != ctx.user_id:
        raise ActionMissing
    if not row.undoable or row.undone_at is not None:
        raise ActionUnavailable
    changes = ResearchChanges(db, PostgresEventLog(db, clock))
    async with db.unit_of_work(ctx, work) as unit:
        conn = unit.connection_for(db, ctx)
        if row.action in ("research.queue.submit", "research.queue.reorder"):
            revision = await _restore_queue(conn, ctx, row, inverse, clock)
            await changes._changed(
                ctx, unit, row.scope_id, "research.queue.changed", revision=revision
            )
            return
        if row.action != "research.run.outcome":
            raise ActionUnavailable
        stamp = inverse.get("stamp")
        outcome = inverse.get("outcome")
        note = inverse.get("outcome_note", "")
        if (
            type(stamp) is not int
            or "outcome" not in inverse
            or outcome not in (None, "poor", "invalid")
            or not isinstance(note, str)
            or len(note) > 2000
        ):
            raise ActionUnavailable
        key = (ctx.user_id, row.target_id)
        if not await conn.fetchval(_LOCK_RUN, *key):
            raise ActionUnavailable
        run = await conn.fetchrow(_RUN_LOCK, *key)
        if run is None:
            raise ActionUnavailable
        scope = None
        if run["variant_id"] is not None:
            scope = await changes._variant_scope(ctx, unit, run["variant_id"])
        elif run["queue_item_id"] is not None:
            scope = await conn.fetchval(_QUEUE_SCOPE, ctx.user_id, run["queue_item_id"])
        if (scope or f"user:{ctx.user_id}") != row.scope_id:
            raise ActionUnavailable
        current = _revision(run["updated_at"])
        if row.after_version != current or run["stamp"] != stamp:
            raise ActionConflict(row.after_version, current)
        if not await conn.fetchval(_RESTORE, *key, outcome, note, clock.now(), stamp):
            raise ActionUnavailable
        await changes._changed(ctx, unit, row.scope_id, "research.run.changed", row.target_id)
