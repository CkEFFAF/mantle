"""Restore only versioned research document metadata, never document contents."""

from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext

from .actions_protocol import Action, ActionConflict, ActionMissing, ActionUnavailable
from .database import Database
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork

_RESTORE = """
    UPDATE public.research_docs
    SET bot_onboarding=$5,priority=$6,summary=$7,version=version+1
    WHERE owner_id=$1 AND id=$2 AND scope_id=$3 AND version=$4
    RETURNING version
"""
_VERSION = """
    SELECT version FROM public.research_docs WHERE owner_id=$1 AND id=$2 AND scope_id=$3
"""


async def undo_doc(
    db: Database,
    ctx: TenantContext,
    row: Action,
    inverse: JsonObject,
    work: UnitOfWork,
    clock: Clock,
) -> None:
    if row.target_owner_id != ctx.user_id:
        raise ActionMissing
    previous = inverse.get("private")
    if row.action != "research.doc.update" or not isinstance(previous, dict):
        raise ActionUnavailable
    onboarding = previous.get("bot_onboarding")
    priority = previous.get("priority")
    summary = previous.get("summary")
    if (
        not isinstance(onboarding, bool)
        or type(priority) is not int
        or not isinstance(summary, str)
        or len(summary) > 1000
    ):
        raise ActionUnavailable
    async with db.unit_of_work(ctx, work) as unit:
        conn = unit.connection_for(db, ctx)
        target = (ctx.user_id, row.target_id, row.scope_id)
        restored = await conn.fetchval(
            _RESTORE,
            *target,
            row.after_version,
            onboarding,
            priority,
            summary,
        )
        if restored is None:
            current = await conn.fetchval(_VERSION, *target)
            if current is None:
                raise ActionMissing
            raise ActionConflict(row.after_version, current)
        await PostgresEventLog(db, clock).append(
            ctx,
            EventDraft(
                owner=Owner.user(ctx.user_id),
                actor=EventActor("user", ctx.user_id, "session"),
                type="research.doc.revised",
                scope_id=row.scope_id,
                payload={"id": str(row.target_id)},
            ),
            uow=unit,
        )
