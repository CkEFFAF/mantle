"""PostgreSQL store for the level of research automation (0125)."""

from collections.abc import Collection
from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .protocol import UnitOfWork
from .registry import tenant_query
from .research_automation_protocol import (
    MAX_CHANGES,
    MAX_RUNS,
    AutoChange,
    Automation,
    AutomationConflict,
    EndedRun,
    InvalidAutomation,
    Work,
    WorkKind,
    WorkOutcome,
    check_automation,
)
from .research_protocol import SIDE_TAG

_COLUMNS = "level,analyst_id,reviewer_id,review_at,zone,look_at,since,version,weekly_day,weekly_at"
_GET = "SELECT " + _COLUMNS + " FROM public.research_automation WHERE owner_id=$1"
_ADD = (
    """
    INSERT INTO public.research_automation
        (owner_kind,owner_id,level,analyst_id,reviewer_id,review_at,zone,look_at,since,updated_at,
         weekly_day,weekly_at)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$8,$9,$10)
    ON CONFLICT (owner_id,owner_kind) DO NOTHING RETURNING """
    + _COLUMNS
)
_SET = (
    """
    UPDATE public.research_automation SET analyst_id=$3,reviewer_id=$4,review_at=$5,
        zone=$6,look_at=$7,since=CASE WHEN level=$2 THEN since ELSE $8 END,level=$2,updated_at=$8,
        version=version+1,weekly_day=$9,weekly_at=$10
    WHERE owner_id=$1 AND version=$11 RETURNING """
    + _COLUMNS
)
_ENDED = """
    SELECT e.id,v.id AS variant_id,i.slug||'/'||v.slug AS ref,r.end_reason,e.finished_at AS ended_at
    FROM public.experiments e
    JOIN public.research_runs r ON r.owner_id=e.owner_id AND r.experiment_id=e.id
    JOIN public.research_variants v ON v.owner_id=r.owner_id AND v.id=r.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE e.owner_id=$1 AND i.scope_id=$2 AND r.end_reason IS NOT NULL
      AND e.finished_at>=$3 AND e.finished_at<$4
"""
_ALL = _ENDED + " ORDER BY e.finished_at,e.id LIMIT $5"
# A command Mantle runs wakes the bot that started it, and a queued run reports to its chat.
_UNATTENDED = (
    _ENDED
    + """
      AND NOT $6=ANY(i.tags)
      AND r.end_reason<>'stopped_by_user' AND r.outcome IS DISTINCT FROM 'invalid'
      AND NOT EXISTS (SELECT 1 FROM public.background_commands c
          WHERE c.owner_id=e.owner_id AND c.run_id=e.id)
      AND NOT EXISTS (SELECT 1 FROM public.research_queue_items q
          WHERE q.owner_id=e.owner_id AND (q.run_id=e.id OR q.id=r.queue_item_id)
            AND q.submitted_by ? 'conversation_id' AND q.submitted_by ? 'bot_id')
      AND NOT EXISTS (SELECT 1 FROM public.research_automation_work w
          WHERE w.owner_id=e.owner_id AND w.scope_id=i.scope_id AND w.kind='analysis'
            AND w.key=e.id::text)
    ORDER BY e.finished_at,e.id LIMIT $5
"""
)
_CHANGES = """
    SELECT c.bot_id,c.tool,COALESCE(i.slug||'/'||v.slug,c.proposal->>'updates') AS target,
        ARRAY(SELECT k FROM jsonb_object_keys(c.proposal) k
              WHERE k NOT IN ('variant_id','version','updates','kind') ORDER BY k) AS fields,
        c.decided_at AS at
    FROM public.research_candidates c
    LEFT JOIN public.research_variants v ON c.tool='research.variant.update'
        AND v.owner_id=c.owner_id AND v.id::text=c.proposal->>'variant_id'
    LEFT JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE c.owner_id=$1 AND c.scope_id=$2 AND c.auto AND c.decided_at>=$3 AND c.decided_at<$4
      AND c.bot_id<>$5 AND COALESCE(i.slug,c.proposal->>'updates') IS NOT NULL
    ORDER BY c.decided_at,c.id LIMIT $6
"""
_CLAIM = """
    INSERT INTO public.research_automation_work
        (owner_kind,owner_id,scope_id,kind,key,outcome,task_id,at)
    SELECT 'user',$1,$2,$3,k,$5,$6,$7 FROM unnest($4::text[]) k ORDER BY k
    ON CONFLICT DO NOTHING RETURNING key
"""
_RECENT = """
    SELECT scope_id,kind,key,outcome,task_id,at FROM public.research_automation_work
    WHERE owner_id=$1 AND ($2::text IS NULL OR kind=$2) AND at>=$3
    ORDER BY at DESC,scope_id,key LIMIT 1000
"""


def _said(row: asyncpg.Record) -> Automation:
    return Automation(**{**dict(row), "look_at": tuple(row["look_at"])})


class PostgresAutomationStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def get(self, ctx: TenantContext) -> Automation:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id)
        return Automation() if row is None else _said(row)

    @tenant_query
    async def save(self, ctx: TenantContext, said: Automation, now: datetime) -> Automation:
        check_automation(said)
        values = (
            said.level,
            said.analyst_id,
            said.reviewer_id,
            said.review_at,
            said.zone,
            list(said.look_at),
            now,
            said.weekly_day,
            said.weekly_at,
        )
        try:
            async with self._db.tenant_transaction(ctx) as conn:
                row = (
                    await conn.fetchrow(_SET, ctx.user_id, *values, said.version)
                    if said.version
                    else await conn.fetchrow(_ADD, ctx.user_id, *values)
                )
        except asyncpg.ForeignKeyViolationError:
            raise InvalidAutomation("bot") from None
        if row is None:
            raise AutomationConflict
        return _said(row)

    @tenant_query
    async def unattended(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> list[EndedRun]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _UNATTENDED, ctx.user_id, scope_id, start, end, MAX_RUNS, SIDE_TAG
            )
        return [EndedRun(**dict(row)) for row in rows]

    @tenant_query
    async def ended(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> list[EndedRun]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_ALL, ctx.user_id, scope_id, start, end, MAX_CHANGES)
        return [EndedRun(**dict(row)) for row in rows]

    @tenant_query
    async def changes(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime, but: UUID
    ) -> list[AutoChange]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_CHANGES, ctx.user_id, scope_id, start, end, but, MAX_CHANGES)
        return [AutoChange(**{**dict(row), "fields": tuple(row["fields"])}) for row in rows]

    @tenant_query
    async def claim(
        self,
        ctx: TenantContext,
        scope_id: str,
        kind: WorkKind,
        keys: Collection[str],
        outcome: WorkOutcome,
        task_id: UUID | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> list[str]:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            rows = await conn.fetch(
                _CLAIM, ctx.user_id, scope_id, kind, list(keys), outcome, task_id, now
            )
        return [row["key"] for row in rows]

    @tenant_query
    async def recent(
        self, ctx: TenantContext, *, kind: WorkKind | None = None, since: datetime
    ) -> list[Work]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_RECENT, ctx.user_id, kind, since)
        return [Work(**dict(row)) for row in rows]
