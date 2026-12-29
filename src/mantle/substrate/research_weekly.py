"""PostgreSQL store of the weekly report (0127)."""

import json
from collections.abc import Collection
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .auth import PostgresAccountStore
from .database import Database
from .events import PostgresEventLog
from .protocol import UnitOfWork
from .registry import tenant_query
from .research_changes import ResearchChanges
from .research_protocol import SIDE_TAG
from .research_reports_protocol import report_scope
from .research_weekly_protocol import (
    MAX_ISSUES,
    PARTS,
    SETTLED,
    InvalidWeekly,
    Issue,
    Value,
    WeekDocument,
    WeekFinding,
    WeeklyNotFound,
    WeekMaterial,
    WeekRun,
)

_FIELDS = (
    "id,scope_id,period_start,period_end,data,parts,task_id,started_at,done_at,"
    "created_at,updated_at"
)
_LIST = (
    "SELECT " + _FIELDS + " FROM public.research_weeklies WHERE owner_id=$1 AND scope_id=$2"
    " ORDER BY period_end DESC LIMIT $3"
)
_GET = "SELECT " + _FIELDS + " FROM public.research_weeklies WHERE owner_id=$1 AND id=$2"
_SAVE = (
    """
    INSERT INTO public.research_weeklies AS w
        (owner_kind,owner_id,id,scope_id,period_start,period_end,data,task_id,started_at,
         created_at,updated_at)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$9)
    ON CONFLICT (owner_id,scope_id,period_end) DO UPDATE
        SET period_start=excluded.period_start,data=excluded.data,updated_at=excluded.updated_at,
            task_id=COALESCE(excluded.task_id,w.task_id),
            started_at=COALESCE(excluded.started_at,w.started_at),
            done_at=CASE WHEN excluded.task_id IS NULL THEN w.done_at END
    RETURNING """
    + _FIELDS
)
_WRITE = (
    """
    UPDATE public.research_weeklies
        SET parts=parts||jsonb_build_object($3::text,$4::jsonb),updated_at=$5,
            done_at=CASE WHEN $3='summary' THEN $5 ELSE done_at END
    WHERE owner_id=$1 AND id=$2 RETURNING """
    + _FIELDS
)
_RUNS = """
    SELECT e.id AS run_id,v.id AS variant_id,i.slug||'/'||v.slug AS ref,v.title,i.title AS idea,
        v.change_summary AS change,v.result_summary AS result,e.status,r.end_reason,
        e.created_at,e.finished_at AS ended_at,v.parent_id
    FROM public.experiments e
    JOIN public.research_runs r ON r.owner_id=e.owner_id AND r.experiment_id=e.id
    JOIN public.research_variants v ON v.owner_id=r.owner_id AND v.id=r.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE e.owner_id=$1 AND i.scope_id=$2 AND e.created_at<$3 AND NOT $4=ANY(i.tags)
      AND r.outcome IS DISTINCT FROM 'invalid'
    ORDER BY e.created_at DESC,e.id LIMIT 1000
"""
_QUEUED = """
    SELECT count(*) FROM public.research_queue_items q
    JOIN public.research_variants v ON v.owner_id=q.owner_id AND v.id=q.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE q.owner_id=$1 AND q.scope_id=$2 AND q.state='queued' AND NOT $3=ANY(i.tags)
"""
# A finding rests on variants, or on runs of them.
_FINDINGS = """
    SELECT f.id,f.code,f.kind,f.title,f.status,f.created_at>=$3 AS new,
        ARRAY(SELECT DISTINCT COALESCE(r.variant_id,l.dst_id) FROM public.research_links l
              LEFT JOIN public.research_runs r ON l.dst_kind='run' AND r.owner_id=l.owner_id
                AND r.experiment_id=l.dst_id
              WHERE l.owner_id=f.owner_id AND l.src_kind='finding' AND l.src_id=f.id
                AND l.dst_kind IN ('variant','run') AND l.dst_id IS NOT NULL
              LIMIT 40) AS variants
    FROM public.research_findings f
    WHERE f.owner_id=$1 AND f.scope_id=$2 AND f.created_at<$4 AND f.updated_at>=$3
    ORDER BY f.created_at DESC,f.id LIMIT 60
"""
_DOCUMENTS = """
    SELECT d.id,i.name,d.updated_at FROM public.documents d
    JOIN public.library_items i ON i.owner_id=d.owner_id AND i.id=d.library_item_id
    WHERE d.owner_id=$1 AND i.scope_id=$2 AND i.deleted_at IS NULL AND d.format='markdown'
      AND d.updated_at>=$3 AND d.updated_at<$4
    ORDER BY d.updated_at DESC,d.id LIMIT 12
"""
_VALUES = """
    WITH span AS (
        SELECT experiment_id,min(step)+$6::float8*(max(step)-min(step)) AS since
        FROM public.experiment_metrics
        WHERE owner_id=$1 AND experiment_id=ANY($2::uuid[]) AND key=$3 GROUP BY experiment_id
    ), best AS (
        SELECT DISTINCT ON (m.experiment_id) m.experiment_id,m.step
        FROM public.experiment_metrics m JOIN span s USING (experiment_id)
        WHERE m.owner_id=$1 AND m.key=$3 AND m.step>=s.since
        ORDER BY m.experiment_id,CASE WHEN $5 THEN m.value ELSE -m.value END,m.step
    )
    SELECT m.experiment_id,m.key,b.step,
        max(m.value) FILTER (WHERE m.step=b.step) AS value,avg(m.value) AS mean
    FROM public.experiment_metrics m JOIN span s USING (experiment_id) JOIN best b USING (experiment_id)
    WHERE m.owner_id=$1 AND m.key=ANY($4::text[]) AND m.step>=s.since
    GROUP BY m.experiment_id,m.key,b.step
    HAVING bool_or(m.step=b.step) ORDER BY m.experiment_id,m.key
"""


def _object(raw: Any) -> JsonObject:
    found = json.loads(raw) if isinstance(raw, str) else raw
    assert isinstance(found, dict)
    return found


def _issue(row: asyncpg.Record) -> Issue:
    return Issue(**{**dict(row), "data": _object(row["data"]), "parts": _object(row["parts"])})


class PostgresWeeklyStore(ResearchChanges):
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        super().__init__(database, events)
        self._accounts = PostgresAccountStore(database, events)

    @tenant_query
    async def timezone(self, ctx: TenantContext) -> str:
        profile = await self._accounts.profile(ctx.user_id)
        return (profile.time_zone if profile else None) or "UTC"

    @tenant_query
    async def issues(self, ctx: TenantContext, scope_id: str) -> list[Issue]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_issue(r) for r in await conn.fetch(_LIST, ctx.user_id, scope_id, MAX_ISSUES)]

    @tenant_query
    async def get(self, ctx: TenantContext, issue_id: UUID) -> Issue:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, issue_id)
        if row is None:
            raise WeeklyNotFound
        return _issue(row)

    @tenant_query
    async def save(
        self, ctx: TenantContext, issue: Issue, now: datetime, *, work: UnitOfWork | None = None
    ) -> Issue:
        report_scope(ctx, issue.scope_id)
        async with self._db.unit_of_work(ctx, work) as unit:
            try:
                row = await unit.connection_for(self._db, ctx).fetchrow(
                    _SAVE,
                    ctx.user_id,
                    issue.id,
                    issue.scope_id,
                    issue.period_start,
                    issue.period_end,
                    issue.data,
                    issue.task_id,
                    issue.started_at,
                    now,
                )
            except asyncpg.CheckViolationError:
                raise InvalidWeekly("data") from None
            except asyncpg.ForeignKeyViolationError:
                raise WeeklyNotFound from None
            assert row is not None
            saved = _issue(row)
            await self._changed(ctx, unit, saved.scope_id, "research.report.ready", saved.id)
            return saved

    @tenant_query
    async def write(
        self,
        ctx: TenantContext,
        issue_id: UUID,
        part: str,
        content: JsonObject,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Issue:
        if part not in PARTS:
            raise InvalidWeekly("part")
        async with self._db.unit_of_work(ctx, work) as unit:
            try:
                row = await unit.connection_for(self._db, ctx).fetchrow(
                    _WRITE, ctx.user_id, issue_id, part, content, now
                )
            except asyncpg.CheckViolationError:
                raise InvalidWeekly("content") from None
            if row is None:
                raise WeeklyNotFound
            saved = _issue(row)
            await self._changed(ctx, unit, saved.scope_id, "research.report.ready", saved.id)
            return saved

    @tenant_query
    async def material(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> WeekMaterial:
        async with self._db.tenant_transaction(ctx) as conn:
            runs = await conn.fetch(_RUNS, ctx.user_id, scope_id, end, SIDE_TAG)
            findings = await conn.fetch(_FINDINGS, ctx.user_id, scope_id, start, end)
            documents = await conn.fetch(_DOCUMENTS, ctx.user_id, scope_id, start, end)
            queued = await conn.fetchval(_QUEUED, ctx.user_id, scope_id, SIDE_TAG)
        return WeekMaterial(
            tuple(WeekRun(**dict(r)) for r in runs),
            tuple(WeekFinding(**{**dict(r), "variants": tuple(r["variants"])}) for r in findings),
            tuple(WeekDocument(**dict(r)) for r in documents),
            sum(r["status"] == "running" for r in runs),
            queued,
        )

    @tenant_query
    async def values(
        self,
        ctx: TenantContext,
        runs: Collection[UUID],
        primary: str,
        keys: Collection[str],
        *,
        lower: bool = False,
    ) -> dict[UUID, list[Value]]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _VALUES, ctx.user_id, list(runs), primary, list(keys), lower, SETTLED
            )
        found: dict[UUID, list[Value]] = {}
        for r in rows:
            found.setdefault(r["experiment_id"], []).append(
                Value(r["key"], r["step"], r["value"], r["mean"])
            )
        return found
