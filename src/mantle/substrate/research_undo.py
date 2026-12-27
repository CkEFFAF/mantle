"""Single-use research reversals under the activity log's tenant and row lock."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext

from .actions import PostgresActionStore
from .actions_protocol import Action, ActionConflict, ActionMissing, ActionUnavailable
from .database import Database
from .events import PostgresEventLog
from .protocol import UnitOfWork
from .research_changes import ResearchChanges
from .research_doc_undo import undo_doc
from .research_finding_undo import undo_finding
from .research_job_undo import undo_job

_IDEA = """
UPDATE public.research_ideas SET slug=$5,title=$6,origin=$7,status=$8,tags=$9,
    conclusion=$10,updated_at=$11,version=version+1
WHERE owner_id=$1 AND id=$2 AND scope_id=$3 AND version=$4 RETURNING version
"""
_VARIANT = """
UPDATE public.research_variants v SET slug=$5,title=$6,change_summary=$7,config=$8,
    status=$9,result_summary=$10,key_metric=$11,updated_at=$12,version=v.version+1
FROM public.research_ideas i
WHERE v.owner_id=$1 AND v.id=$2 AND i.owner_id=v.owner_id AND i.id=v.idea_id
    AND i.scope_id=$3 AND v.version=$4 AND v.status NOT IN ('running','queued')
RETURNING v.version
"""
# Keep citations and field links valid. Reversing a derivation retires an unused child.
_RETIRE = """
UPDATE public.research_variants v SET status='abandoned',version=v.version+1,updated_at=$5
FROM public.research_ideas i
WHERE v.owner_id=$1 AND v.id=$2 AND i.owner_id=v.owner_id AND i.id=v.idea_id
    AND i.scope_id=$3 AND v.version=$4 AND v.parent_id IS NOT NULL AND v.status IN ('idea','ready')
    AND NOT EXISTS (SELECT 1 FROM public.research_variants c WHERE c.owner_id=$1 AND c.parent_id=$2)
    AND NOT EXISTS (SELECT 1 FROM public.research_runs r WHERE r.owner_id=$1 AND r.variant_id=$2)
    AND NOT EXISTS (SELECT 1 FROM public.research_queue_items q WHERE q.owner_id=$1 AND q.variant_id=$2)
RETURNING v.version
"""
_BOARD = """
UPDATE public.research_boards b SET name=$5,definition=$6,baseline_id=$7,
    version=b.version+1,revision=b.revision+1,updated_at=$8
WHERE owner_id=$1 AND id=$2 AND scope_id=$3 AND version=$4
    AND ($7::uuid IS NULL OR EXISTS (
        SELECT FROM public.research_baselines WHERE owner_id=$1 AND scope_id=$3 AND id=$7))
RETURNING b.version
"""
_RECORD = """
UPDATE public.research_records SET spec=$6,inherit_config=$7,notes=$8,updated_at=$9,version=version+1
WHERE owner_id=$1 AND subject_key=$2 AND scope_id=$3 AND version=$4 AND subject=$5
RETURNING version
"""
_UNLINK = """
DELETE FROM public.research_links WHERE owner_id=$1 AND id=$2 AND origin='manual'
    AND created_at=$3 RETURNING id
"""


async def _archive(
    db: Database,
    ctx: TenantContext,
    row: Action,
    inverse: JsonObject,
    work: UnitOfWork,
    clock: Clock,
) -> None:
    args = (ctx.user_id, row.target_id, row.scope_id, row.after_version)
    async with db.unit_of_work(ctx, work) as unit:
        conn = unit.connection_for(db, ctx)
        if row.action == "research.link.add":
            if row.scope_id != f"user:{ctx.user_id}" or not await conn.fetchval(
                _UNLINK, ctx.user_id, row.target_id, datetime.fromisoformat(str(inverse["created"]))
            ):
                raise ActionUnavailable
            return
        if row.action == "research.variant.create" and inverse.get("derived") is True:
            changed = await conn.fetchval(_RETIRE, *args, clock.now())
            event = "research.variant.changed"
        else:
            p = inverse.get("private")
            if not isinstance(p, dict):
                raise ActionUnavailable
            if row.action == "research.idea.update":
                changed = await conn.fetchval(
                    _IDEA,
                    *args,
                    p["slug"],
                    p["title"],
                    p["origin"],
                    p["status"],
                    p["tags"],
                    p["conclusion"],
                    clock.now(),
                )
                event = "research.idea.changed"
            elif row.action == "research.variant.update":
                changed = await conn.fetchval(
                    _VARIANT,
                    *args,
                    p["slug"],
                    p["title"],
                    p["change_summary"],
                    p["config"],
                    p["status"],
                    p["result_summary"],
                    p["key_metric"],
                    clock.now(),
                )
                event = "research.variant.changed"
            elif row.action == "research.board.update":
                base = p["baseline_id"]
                changed = await conn.fetchval(
                    _BOARD,
                    *args,
                    p["name"],
                    p["definition"],
                    UUID(str(base)) if base else None,
                    clock.now(),
                )
                event = "research.board.changed"
            elif row.action == "research.record.update":
                changed = await conn.fetchval(
                    _RECORD,
                    ctx.user_id,
                    str(row.target_id),
                    *args[2:],
                    p["subject"],
                    p["spec"],
                    p["inherit_config"],
                    p["notes"],
                    clock.now(),
                )
                event = f"research.{p['subject']}.changed"
            else:
                raise ActionUnavailable
        if not changed:
            raise ActionConflict(row.after_version)
        await ResearchChanges(db, PostgresEventLog(db, clock))._changed(
            ctx, unit, row.scope_id, event, row.target_id
        )


async def undo_research(
    db: Database,
    ctx: TenantContext,
    row: Action,
    inverse: JsonObject,
    work: UnitOfWork,
    clock: Clock,
) -> None:
    if row.target_owner_id != ctx.user_id or not row.action.startswith("research."):
        raise ActionMissing
    if not row.undoable or row.undone_at is not None or db.action_ids is None:
        raise ActionUnavailable
    handler = _archive
    if row.action.startswith(("research.queue.", "research.run.")):
        handler = undo_job
    elif row.action.startswith(("research.finding.", "research.claim.", "research.baseline.")):
        handler = undo_finding
    elif row.action == "research.doc.update":
        handler = undo_doc
    try:
        await handler(db, ctx, row, inverse, work, clock)
    except (asyncpg.IntegrityConstraintViolationError, ValueError, KeyError):
        raise ActionUnavailable from None
    # No recursive inverse. The action ID identifies the operation being reversed.
    reversal = Action(
        id=db.action_ids(),
        scope_id=row.scope_id,
        target_owner_id=ctx.user_id,
        action="research.undo",
        target_id=row.id,
        actor="user",
        actor_id=ctx.user_id,
        before_version=0,
        after_version=1,
        undoable=False,
        created_at=clock.now(),
    )
    await PostgresActionStore(db).add(ctx, reversal, None, work=work)
