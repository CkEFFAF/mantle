"""Tenant-isolated weekly reports, deterministic input projection and draft references."""

import json
from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext

from .auth import PostgresAccountStore
from .database import Database
from .events import PostgresEventLog
from .registry import tenant_query
from .research_audit import audit_change
from .research_changes import ResearchChanges
from .research_reports_protocol import (
    DraftRef,
    InvalidReport,
    Report,
    ReportMaterial,
    ReportNotFound,
    check_report,
    report_scope,
)

_PROJECTS = "SELECT owner_id,scope_id,zone FROM admin.research_report_projects($1,$2,$3)"
_FIELDS = "id,scope_id,period_start,period_end,template_version,body,sources,created_at"
_LIST = (
    "SELECT " + _FIELDS + " FROM public.research_reports WHERE owner_id=$1 AND scope_id=$2"
    " AND ($3::timestamptz IS NULL OR period_start=$3)"
    " ORDER BY period_start DESC,template_version DESC LIMIT 100"
)
_GET = (
    "SELECT " + _FIELDS + " FROM public.research_reports WHERE owner_id=$1 AND scope_id=$2"
    " AND period_start=$3 AND template_version=$4"
)
_CREATE = (
    "INSERT INTO public.research_reports(owner_kind,owner_id," + _FIELDS + ")"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9)"
    " ON CONFLICT (owner_id,scope_id,period_start,template_version) DO NOTHING RETURNING " + _FIELDS
)
_REPLACE = (
    "UPDATE public.research_reports SET period_end=$5,body=$6,sources=$7,created_at=$8"
    " WHERE owner_id=$1 AND scope_id=$2 AND period_start=$3 AND template_version=$4"
    " AND created_at<$8 RETURNING " + _FIELDS
)

# One statement gives all eight sections the same database snapshot. Do not
# project commands, arbitrary event payloads, environment values or run logs.
_MATERIAL = """
WITH runs AS (
    SELECT e.id,v.id AS variant_id,i.slug||'/'||v.slug AS variant,e.status,r.end_reason,
           e.finished_at,e.created_at
    FROM public.experiments e
    JOIN public.research_runs r ON r.owner_id=e.owner_id AND r.experiment_id=e.id
    JOIN public.research_variants v ON v.owner_id=r.owner_id AND v.id=r.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE e.owner_id=$1 AND i.scope_id=$2 AND e.created_at<$4
      AND (e.status='running' OR (e.finished_at>=$3 AND e.finished_at<$4))
), ended AS (
    SELECT id,variant_id,variant,status,end_reason,finished_at AS ended_at,
        (SELECT max(m.step) FROM public.experiment_metrics m
         WHERE m.owner_id=$1 AND m.experiment_id=r.id AND m.at<$4) AS step,
        ARRAY(SELECT DISTINCT f.code FROM public.research_links l
              JOIN public.research_findings f ON f.owner_id=l.owner_id AND f.id=l.src_id
              WHERE l.owner_id=$1 AND l.src_kind='finding' AND l.dst_kind='run'
                AND l.dst_id=r.id AND l.rel='evidence' AND f.scope_id=$2 AND f.created_at<$4
              ORDER BY f.code) AS findings
    FROM runs r WHERE finished_at IS NOT NULL ORDER BY finished_at DESC,id LIMIT 1000
), running AS (
    SELECT id,variant_id,variant,status,
        (SELECT max(m.step) FROM public.experiment_metrics m
         WHERE m.owner_id=$1 AND m.experiment_id=r.id AND m.at<$4) AS step
    FROM runs r WHERE status='running' ORDER BY created_at DESC,id LIMIT 1000
), events AS (
    SELECT id,kind,run_id FROM public.research_events
    WHERE owner_id=$1 AND scope_id=$2 AND created_at>=$3 AND created_at<$4
    ORDER BY created_at DESC,id LIMIT 1000
), findings AS (
    SELECT id,code,kind,title,status FROM public.research_findings
    WHERE owner_id=$1 AND scope_id=$2 AND created_at>=$3 AND created_at<$4
    ORDER BY created_at DESC,id LIMIT 1000
), open_findings AS (
    SELECT id,code,kind,title,status FROM public.research_findings
    WHERE owner_id=$1 AND scope_id=$2 AND status='open' AND created_at<$4
    ORDER BY created_at DESC,id LIMIT 1000
), claims AS (
    SELECT id,code,status,statement FROM public.research_claims
    WHERE owner_id=$1 AND scope_id=$2 AND updated_at>=$3 AND updated_at<$4
    ORDER BY updated_at DESC,id LIMIT 1000
), baselines AS (
    SELECT id,code,method,eval_set,source FROM public.research_baselines
    WHERE owner_id=$1 AND scope_id=$2 AND updated_at>=$3 AND updated_at<$4
    ORDER BY updated_at DESC,id LIMIT 1000
), queued AS (
    SELECT q.id,q.rank,q.variant_id,i.slug||'/'||v.slug AS variant
    FROM public.research_queue_items q
    JOIN public.research_variants v ON q.owner_id=v.owner_id AND q.variant_id=v.id
    JOIN public.research_ideas i ON v.owner_id=i.owner_id AND v.idea_id=i.id
    WHERE q.owner_id=$1 AND q.scope_id=$2 AND i.scope_id=$2 AND q.state='queued'
      AND q.submitted_at<$4 ORDER BY q.rank,q.id LIMIT 1000
)
SELECT (SELECT jsonb_agg(events) FROM events) AS events,
       (SELECT jsonb_agg(ended) FROM ended) AS ended,
       (SELECT jsonb_agg(running) FROM running) AS running,
       (SELECT jsonb_agg(findings) FROM findings) AS findings,
       (SELECT jsonb_agg(open_findings) FROM open_findings) AS open_findings,
       (SELECT jsonb_agg(claims) FROM claims) AS claims,
       (SELECT jsonb_agg(baselines) FROM baselines) AS baselines,
       (SELECT jsonb_agg(queued) FROM queued) AS queued
"""

_DOCUMENT = """
    SELECT d.id FROM public.documents d JOIN public.library_items i
      ON (i.owner_id,i.id)=(d.owner_id,d.library_item_id)
    WHERE i.owner_id=$1 AND i.scope_id=$2 AND i.deleted_at IS NULL
"""
_TARGETS = """
    SELECT 'snapshot' AS kind,id,kind AS selector,code,version_no
    FROM public.research_snapshots WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'finding',id,'finding',code,1
    FROM public.research_findings WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'claim',id,'claim',code,1
    FROM public.research_claims WHERE owner_id=$1 AND scope_id=$2
    UNION ALL SELECT 'variant',v.id,'variant',i.slug||'/'||v.slug,1
    FROM public.research_variants v JOIN public.research_ideas i
      ON i.owner_id=v.owner_id AND i.id=v.idea_id WHERE i.owner_id=$1 AND i.scope_id=$2
"""
_RESOLVE = (
    "SELECT kind,id FROM (" + _TARGETS + ") t WHERE selector=$3 AND code=$4"
    " ORDER BY version_no DESC,id LIMIT 1"
)
_INVALID = (
    "SELECT EXISTS(SELECT FROM unnest($3::text[],$4::uuid[]) AS r(kind,id)"
    " LEFT JOIN (" + _TARGETS + ") t USING(kind,id) WHERE t.id IS NULL)"
)
_REFS = (
    "SELECT t.kind,t.id FROM public.research_links l JOIN (" + _TARGETS + ") t"
    " ON t.kind=l.dst_kind AND t.id=l.dst_id WHERE l.owner_id=$1 AND l.src_kind='doc'"
    " AND l.src_id=$3 AND l.rel='embeds' ORDER BY t.kind,t.id"
)
_CLEAR = (
    "DELETE FROM public.research_links WHERE owner_id=$1 AND src_kind='doc'"
    " AND src_id=$2 AND rel='embeds'"
)
_ADD = """
    INSERT INTO public.research_links
        (owner_kind,owner_id,id,src_kind,src_id,dst_kind,dst_id,rel,origin,created_at)
    VALUES ('user',$1,$2,'doc',$3,$4,$5,'embeds','field',$6)
"""
_EMBEDDED = (
    "SELECT DISTINCT s.id FROM public.research_snapshots s"
    " JOIN public.research_links l ON l.owner_id=s.owner_id AND l.dst_id=s.id"
    " JOIN (" + _DOCUMENT + ") d ON d.id=l.src_id"
    " WHERE s.owner_id=$1 AND s.scope_id=$2 AND l.src_kind='doc' AND l.rel='embeds'"
    " AND l.dst_kind='snapshot' AND NOT EXISTS (SELECT FROM public.research_stale_snapshots a"
    " WHERE a.owner_id=s.owner_id AND a.snapshot_id=s.id)"
)
_DOC_READ = _DOCUMENT + " AND d.id=$3 FOR SHARE OF i,d"
_DOC_WRITE = _DOCUMENT + " AND d.id=$3 FOR UPDATE OF i,d"
_ACTIVE_EMBEDS = _EMBEDDED + " ORDER BY s.id"
_MARK = (
    "INSERT INTO public.research_stale_snapshots(owner_kind,owner_id,snapshot_id,detected_at)"
    " SELECT 'user',$1,t.id,$4 FROM (" + _EMBEDDED + ") t WHERE t.id=$3"
    " ON CONFLICT DO NOTHING RETURNING snapshot_id"
)


def _report(row: asyncpg.Record) -> Report:
    fields = dict(row)
    sources = fields.pop("sources")
    if isinstance(sources, str):
        sources = json.loads(sources)
    return Report(**fields, sources=tuple(UUID(i) for i in sources))


class PostgresReportWork:
    """Unscoped worker discovery, limited to active research project keys."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def projects(
        self, after: tuple[UUID, str] | None = None, limit: int = 100
    ) -> list[tuple[UUID, str, str]]:
        owner, scope = after or (None, None)
        async with self._db.unscoped_transaction() as conn:
            rows = await conn.fetch(_PROJECTS, owner, scope, limit)
        return [(r["owner_id"], r["scope_id"], r["zone"]) for r in rows]


class PostgresReportStore(ResearchChanges):
    def __init__(self, database: Database, events: PostgresEventLog, ids: IdSource) -> None:
        super().__init__(database, events)
        self._accounts = PostgresAccountStore(database, events)
        self._ids = ids

    @tenant_query
    async def timezone(self, ctx: TenantContext) -> str:
        profile = await self._accounts.profile(ctx.user_id)
        if profile is None:
            raise ReportNotFound
        return profile.time_zone or "UTC"

    @tenant_query
    async def reports(
        self, ctx: TenantContext, scope_id: str, period_start: datetime | None = None
    ) -> list[Report]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [
                _report(row) for row in await conn.fetch(_LIST, ctx.user_id, scope_id, period_start)
            ]

    @tenant_query
    async def save_report(
        self, ctx: TenantContext, report: Report, *, replace_existing: bool = False
    ) -> Report:
        check_report(ctx, report)
        key = (ctx.user_id, report.scope_id, report.period_start, report.template_version)
        sources = [str(source) for source in report.sources]
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            try:
                row = await conn.fetchrow(
                    _CREATE,
                    ctx.user_id,
                    report.id,
                    report.scope_id,
                    report.period_start,
                    report.period_end,
                    report.template_version,
                    report.body,
                    sources,
                    report.created_at,
                )
            except asyncpg.UniqueViolationError:
                raise InvalidReport("id") from None
            created = row is not None
            if row is None and replace_existing:
                row = await conn.fetchrow(
                    _REPLACE, *key, report.period_end, report.body, sources, report.created_at
                )
            if row is None:
                row = await conn.fetchrow(_GET, *key)
                assert row is not None
                return _report(row)
            saved = _report(row)
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.report.create" if created else "research.report.replace",
                saved.id,
                saved.scope_id,
                before=0 if created else saved.template_version,
                after=saved.template_version,
            )
            await self._changed(ctx, unit, saved.scope_id, "research.report.ready", saved.id)
            return saved

    @tenant_query
    async def material(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> ReportMaterial:
        if end <= start:
            raise InvalidReport("period")
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_MATERIAL, ctx.user_id, scope_id, start, end)
        assert row is not None
        return ReportMaterial(
            **{
                key: tuple(json.loads(data) if isinstance(data, str) else data or ())
                for key, data in row.items()
            }
        )

    @tenant_query
    async def resolve_ref(
        self, ctx: TenantContext, scope_id: str, kind: str, code: str
    ) -> DraftRef | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_RESOLVE, ctx.user_id, scope_id, kind, code)
            return DraftRef(row["kind"], row["id"]) if row else None

    @tenant_query
    async def draft_refs(
        self, ctx: TenantContext, scope_id: str, doc_id: UUID
    ) -> tuple[DraftRef, ...]:
        async with self._db.tenant_transaction(ctx) as conn:
            if not await conn.fetchval(_DOC_READ, ctx.user_id, scope_id, doc_id):
                raise ReportNotFound
            rows = await conn.fetch(_REFS, ctx.user_id, scope_id, doc_id)
            return tuple(DraftRef(row["kind"], row["id"]) for row in rows)

    @tenant_query
    async def set_refs(
        self,
        ctx: TenantContext,
        scope_id: str,
        doc_id: UUID,
        refs: tuple[DraftRef, ...],
        now: datetime,
    ) -> None:
        report_scope(ctx, scope_id)
        async with self._db.tenant_transaction(ctx) as conn:
            if not await conn.fetchval(_DOC_WRITE, ctx.user_id, scope_id, doc_id):
                raise ReportNotFound
            unique = tuple(dict.fromkeys(refs))
            if await conn.fetchval(
                _INVALID, ctx.user_id, scope_id, [r.kind for r in unique], [r.id for r in unique]
            ):
                raise ReportNotFound
            await conn.execute(_CLEAR, ctx.user_id, doc_id)
            await conn.executemany(
                _ADD, [(ctx.user_id, self._ids(), doc_id, r.kind, r.id, now) for r in unique]
            )
            await audit_change(self._db, conn, ctx, "research.draft.refs", doc_id, scope_id)

    @tenant_query
    async def embedded_snapshots(self, ctx: TenantContext, scope_id: str) -> list[UUID]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_ACTIVE_EMBEDS, ctx.user_id, scope_id)
            return [row["id"] for row in rows]

    @tenant_query
    async def mark_stale(
        self, ctx: TenantContext, scope_id: str, snapshot_id: UUID, now: datetime
    ) -> bool:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            if not await conn.fetchval(_MARK, ctx.user_id, scope_id, snapshot_id, now):
                return False
            await audit_change(
                self._db, conn, ctx, "research.snapshot.stale", snapshot_id, scope_id
            )
            await self._changed(ctx, unit, scope_id, "research.snapshot.stale", snapshot_id)
            return True
