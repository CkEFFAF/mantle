"""Version-checked inverse operations for research evidence (m32 §5.2)."""

import asyncpg

from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext

from .actions_protocol import Action, ActionConflict, ActionUnavailable
from .database import Connection, Database
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork

_STATUS = """
    UPDATE public.research_findings SET status=$5,version=version+1,updated_at=$6
    WHERE owner_id=$1 AND id=$2 AND scope_id=$3 AND version=$4 RETURNING version
"""
_CHECK = """
    UPDATE public.research_claims SET status=$5,note=$6,version=version+1,updated_at=$7
    WHERE owner_id=$1 AND id=$2 AND scope_id=$3 AND version=$4 RETURNING version
"""
_BASE = """
    SELECT code FROM public.research_baselines
    WHERE owner_id=$1 AND id=$2 AND scope_id=$3 AND version=$4 FOR UPDATE
"""
# Project code references have no FK. Check both their symbolic and UUID forms.
_REFERENCED = """
    SELECT EXISTS (
        SELECT FROM public.research_links l WHERE l.owner_id=$1 AND (
          (l.dst_kind='baseline' AND (l.dst_id=$2 OR l.dst_key IN ($4,$3||'#'||$4)))
          OR (l.src_kind='baseline' AND l.src_id=$2 AND
              NOT (l.origin='field' AND l.rel='baseline_of' AND l.dst_kind='run')))
        UNION ALL
        SELECT FROM public.research_boards b WHERE b.owner_id=$1 AND (
            b.baseline_id=$2 OR (b.scope_id=$3 AND strpos(b.definition::text,to_jsonb($4::text)::text)>0))
        UNION ALL
        SELECT FROM public.research_snapshots s WHERE s.owner_id=$1 AND s.scope_id=$3
          AND (s.spec->'rows' @> jsonb_build_array(jsonb_build_object('kind','baseline','id',$2::uuid))
               OR s.cells @> jsonb_build_array(jsonb_build_object('source',jsonb_build_object('kind','baseline','id',$2::uuid))))
        UNION ALL
        SELECT FROM public.research_stop_rules r WHERE r.owner_id=$1 AND r.scope_id=$3
          AND strpos(r.rule::text,to_jsonb($4::text)::text)>0
        UNION ALL
        SELECT FROM public.research_auto_rules a WHERE a.owner_id=$1 AND a.scope_id=$3
          AND (strpos(a.trigger::text,to_jsonb($4::text)::text)>0 OR strpos(a.actions::text,to_jsonb($4::text)::text)>0)
        UNION ALL
        SELECT FROM public.research_reports p WHERE p.owner_id=$1 AND p.scope_id=$3
          AND p.sources @> jsonb_build_array($2::uuid)
    )
"""
_UNLINK = """
    DELETE FROM public.research_links WHERE owner_id=$1 AND src_kind='baseline' AND src_id=$2
        AND origin='field' AND rel='baseline_of' AND dst_kind='run'
"""
_REMOVE = """
    DELETE FROM public.research_baselines WHERE owner_id=$1 AND id=$2 AND scope_id=$3 AND version=$4
"""


async def _remove_baseline(conn: Connection, ctx: TenantContext, row: Action) -> None:
    args = (ctx.user_id, row.target_id, row.scope_id, row.after_version)
    code = await conn.fetchval(_BASE, *args)
    if code is None:
        raise ActionConflict(row.after_version)
    if await conn.fetchval(_REFERENCED, ctx.user_id, row.target_id, row.scope_id, code):
        raise ActionUnavailable
    try:
        await conn.execute(_UNLINK, ctx.user_id, row.target_id)
        await conn.execute(_REMOVE, *args)
    except asyncpg.ForeignKeyViolationError:
        raise ActionUnavailable from None


async def undo_finding(
    db: Database,
    ctx: TenantContext,
    row: Action,
    inverse: JsonObject,
    work: UnitOfWork,
    clock: Clock,
) -> None:
    if row.target_owner_id != ctx.user_id or row.undone_at is not None or not row.undoable:
        raise ActionUnavailable
    async with db.unit_of_work(ctx, work) as unit:
        conn = unit.connection_for(db, ctx)
        args = (ctx.user_id, row.target_id, row.scope_id, row.after_version)
        if row.action == "research.finding.status":
            status = inverse.get("status")
            if status not in ("open", "verified", "resolved", "rejected"):
                raise ActionUnavailable
            if await conn.fetchval(_STATUS, *args, status, clock.now()) is None:
                raise ActionConflict(row.after_version)
            kind = "research.finding.changed"
        elif row.action == "research.claim.check":
            details = inverse.get("private")
            if not isinstance(details, dict):
                raise ActionUnavailable
            status, note = details.get("status"), details.get("note")
            if (
                status not in ("unverified", "consistent", "partial", "inconsistent")
                or not isinstance(note, str)
                or len(note) > 4000
            ):
                raise ActionUnavailable
            if await conn.fetchval(_CHECK, *args, status, note, clock.now()) is None:
                raise ActionConflict(row.after_version)
            kind = "research.claim.changed"
        elif row.action == "research.baseline.register" and inverse.get("remove") is True:
            await _remove_baseline(conn, ctx, row)
            kind = "research.baseline.changed"
        else:
            raise ActionUnavailable
        await PostgresEventLog(db, clock).append(
            ctx,
            EventDraft(
                owner=Owner.user(ctx.user_id),
                actor=EventActor("user", ctx.user_id, "internal"),
                type=kind,
                scope_id=row.scope_id,
                payload={"id": str(row.target_id)},
            ),
            uow=work,
        )
