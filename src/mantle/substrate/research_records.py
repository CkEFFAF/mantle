"""Experiment-record store (0078, project/subject binding in 0079)."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database
from .registry import tenant_query
from .research_audit import audit_change
from .research_records_protocol import (
    ExpRecord,
    ExpRecordConflict,
    ExpRecordNotFound,
    Scoring,
    Subject,
    check_notes,
    check_scoring,
    check_spec,
    subject_key,
)

# Distinguish a valid target with no template from an absent or foreign target.
# The idea of a variant is resolved here, never supplied by the caller.
_BOUND = """
    SELECT i.id AS idea_id, v.id AS variant_id, r.scope_id, r.subject, r.subject_key,
           r.spec, r.inherit_config, r.version, r.updated_at, r.notes
    FROM public.scopes s
    LEFT JOIN public.research_variants v
      ON $3::text='variant' AND v.owner_id=s.owner_id AND v.owner_kind=s.owner_kind
      AND v.id=$4::uuid
    LEFT JOIN public.research_ideas i
      ON i.owner_id=s.owner_id AND i.owner_kind=s.owner_kind AND i.scope_id=s.id
      AND i.id=CASE WHEN $3='idea' THEN $4 ELSE v.idea_id END
    LEFT JOIN public.research_records r
      ON r.owner_id=s.owner_id AND r.owner_kind=s.owner_kind AND r.scope_id=s.id
      AND r.subject=$3 AND r.subject_key=COALESCE($4::uuid::text,'project')
    WHERE s.owner_id=$1 AND s.owner_kind='user' AND s.id=$2
      AND s.kind='project' AND s.status='active' AND ($3='project' OR i.id IS NOT NULL)
"""
_MANY = """
    SELECT r.scope_id,r.subject,r.subject_key,r.spec,r.inherit_config,r.version,r.updated_at,r.notes
    FROM public.research_records r JOIN public.scopes s
      ON s.id=r.scope_id AND s.owner_id=r.owner_id AND s.owner_kind=r.owner_kind
    WHERE r.owner_id=$1 AND r.scope_id=$2 AND s.status='active' AND r.subject IN ('idea','variant')
      AND r.subject_key=ANY($3::text[])
    ORDER BY r.subject,r.subject_key LIMIT 1000
"""
_NEW = """
    INSERT INTO public.research_records
        (owner_kind,owner_id,scope_id,subject,subject_key,spec,inherit_config,updated_at,notes,idea_id,variant_id)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
    ON CONFLICT (owner_id,owner_kind,scope_id,subject,subject_key) DO NOTHING
    RETURNING scope_id,subject,subject_key,spec,inherit_config,version,updated_at,notes
"""
_SET = """
    UPDATE public.research_records
    SET spec=$5,inherit_config=$6,updated_at=$7,notes=$8,version=version+1
    WHERE owner_id=$1 AND scope_id=$2 AND subject=$3 AND subject_key=$4 AND version=$9
    RETURNING scope_id,subject,subject_key,spec,inherit_config,version,updated_at,notes
"""
_VER = """
    SELECT version FROM public.research_records
    WHERE owner_id=$1 AND scope_id=$2 AND subject=$3 AND subject_key=$4
"""
_SCORING = "SELECT score,version FROM public.research_scoring WHERE owner_id=$1"
_NAMES = """
    SELECT DISTINCT m.key COLLATE "C" AS key
    FROM (
      SELECT e.id FROM public.experiments e
      WHERE e.owner_id=$1 AND EXISTS (
        SELECT 1 FROM public.experiment_metrics x WHERE x.experiment_id=e.id
      )
      ORDER BY e.last_seen_at DESC NULLS LAST, e.id LIMIT 40
    ) AS latest JOIN public.experiment_metrics m ON m.experiment_id=latest.id
    ORDER BY key LIMIT 1000
"""
_SCORING_NEW = """
    INSERT INTO public.research_scoring(owner_kind,owner_id,score,updated_at)
    VALUES ('user',$1,$2,$3)
    ON CONFLICT (owner_id,owner_kind) DO NOTHING
    RETURNING score,version
"""
_SCORING_SET = """
    UPDATE public.research_scoring SET score=$2,updated_at=$3,version=version+1
    WHERE owner_id=$1 AND version=$4
    RETURNING score,version
"""


def _record(r: asyncpg.Record) -> ExpRecord:
    key = r["subject_key"]
    return ExpRecord(
        r["scope_id"],
        r["subject"],
        None if key == "project" else UUID(key),
        r["spec"],
        r["inherit_config"],
        version=r["version"],
        updated_at=r["updated_at"],
        notes=r["notes"],
    )


class PostgresExpRecordStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def get(
        self, ctx: TenantContext, scope_id: str, subject: Subject, subject_id: UUID | None
    ) -> ExpRecord | None:
        subject_key(ctx, scope_id, subject, subject_id)
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_BOUND, ctx.user_id, scope_id, subject, subject_id)
        if row is None:
            raise ExpRecordNotFound
        return _record(row) if row["version"] is not None else None

    @tenant_query
    async def save(
        self, ctx: TenantContext, record: ExpRecord, now: datetime, *, expected: int | None = None
    ) -> ExpRecord:
        key = subject_key(ctx, record.scope_id, record.subject, record.subject_id)
        async with self._db.tenant_transaction(ctx) as conn:
            target = await conn.fetchrow(
                _BOUND, ctx.user_id, record.scope_id, record.subject, record.subject_id
            )
            if target is None:
                raise ExpRecordNotFound
            check_spec(record.spec)
            check_notes(record.notes)
            values = (
                ctx.user_id,
                record.scope_id,
                record.subject,
                key,
                dict(record.spec),
                record.inherit_config,
                now,
                dict(record.notes),
            )
            if expected is None:
                try:
                    row = await conn.fetchrow(
                        _NEW, *values, target["idea_id"], target["variant_id"]
                    )
                except asyncpg.ForeignKeyViolationError:
                    raise ExpRecordNotFound from None
            else:
                row = await conn.fetchrow(_SET, *values, expected)
            if row is None:
                current = await conn.fetchval(
                    _VER, ctx.user_id, record.scope_id, record.subject, key
                )
                raise ExpRecordConflict(int(current or 0))
            if record.subject_id is not None:
                before = target["version"] or 0
                await audit_change(
                    self._db,
                    conn,
                    ctx,
                    "research.record.update",
                    record.subject_id,
                    record.scope_id,
                    before=before,
                    after=row["version"],
                    inverse={
                        "private": {
                            "subject": record.subject,
                            "spec": target["spec"] or {},
                            "inherit_config": bool(target["inherit_config"]),
                            "notes": target["notes"] or {},
                        }
                    },
                )
        return _record(row)

    @tenant_query
    async def many(
        self, ctx: TenantContext, scope_id: str, subject_ids: list[UUID]
    ) -> list[ExpRecord]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_MANY, ctx.user_id, scope_id, [str(i) for i in subject_ids])
        return [_record(r) for r in rows]

    @tenant_query
    async def scoring(self, ctx: TenantContext) -> Scoring | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_SCORING, ctx.user_id)
        return Scoring(row["score"], row["version"]) if row else None

    @tenant_query
    async def metric_names(self, ctx: TenantContext) -> list[str]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [r["key"] for r in await conn.fetch(_NAMES, ctx.user_id)]

    @tenant_query
    async def save_scoring(
        self, ctx: TenantContext, score: JsonObject, now: datetime, *, expected: int | None = None
    ) -> Scoring:
        check_scoring(score)
        async with self._db.tenant_transaction(ctx) as conn:
            if expected is None:
                row = await conn.fetchrow(_SCORING_NEW, ctx.user_id, dict(score), now)
            else:
                row = await conn.fetchrow(_SCORING_SET, ctx.user_id, dict(score), now, expected)
            if row is None:
                current = await conn.fetchrow(_SCORING, ctx.user_id)
                raise ExpRecordConflict(current["version"] if current else 0)
        return Scoring(row["score"], row["version"])
