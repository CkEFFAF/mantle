"""Findings, claims, baselines and test evaluations store (0068). Fixed statements only."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .registry import tenant_query
from .research_audit import audit_change
from .research_changes import ResearchChanges
from .research_findings_protocol import (
    Baseline,
    Claim,
    Finding,
    FindingConflict,
    FindingNotFound,
    TestEval,
    check_baseline,
    check_claim,
    check_finding,
)

_F = "id,scope_id,code,kind,title,body,status,created_by,version,created_at,updated_at"
_F_LIST = (
    "SELECT " + _F + " FROM public.research_findings WHERE owner_id=$1"
    " AND ($2::text IS NULL OR scope_id=$2) ORDER BY created_at DESC, id LIMIT 1000"
)
_F_GET = "SELECT " + _F + " FROM public.research_findings WHERE owner_id=$1 AND id=$2"
_F_LOCK = _F_GET + " FOR NO KEY UPDATE"
_F_NEW = (
    "INSERT INTO public.research_findings(owner_kind,owner_id,id,scope_id,code,kind,title,body,"
    "status,created_by,created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$10)"
    " RETURNING " + _F
)
_F_SET = (
    "UPDATE public.research_findings SET kind=$3,title=$4,body=$5,status=$6,updated_at=$7,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$8 RETURNING " + _F
)
_F_VER = "SELECT version FROM public.research_findings WHERE owner_id=$1 AND id=$2"

_C = "id,scope_id,code,paper_kind,paper_id,anchor,statement,status,note,version,updated_at"
_C_LIST = (
    "SELECT " + _C + " FROM public.research_claims WHERE owner_id=$1"
    " AND ($2::text IS NULL OR scope_id=$2) ORDER BY code, id LIMIT 1000"
)
_C_GET = "SELECT " + _C + " FROM public.research_claims WHERE owner_id=$1 AND id=$2"
_LIBRARY_PAPER = """
    SELECT id FROM public.library_items
    WHERE owner_id=$1 AND scope_id=$2 AND id=$3 AND deleted_at IS NULL AND kind<>'folder'
    FOR SHARE
"""
_RECORD_PAPER = """
    SELECT id FROM public.records WHERE owner_id=$1 AND scope_id=$2 AND id=$3
    UNION ALL SELECT id FROM public.papers
    WHERE owner_id=$1 AND (scope_id IS NULL OR scope_id=$2) AND id=$3
"""
_C_LOCK = _C_GET + " FOR NO KEY UPDATE"
_C_NEW = (
    "INSERT INTO public.research_claims(owner_kind,owner_id,id,scope_id,code,paper_kind,paper_id,"
    "anchor,statement,status,note,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$11) RETURNING " + _C
)
_C_SET = (
    "UPDATE public.research_claims SET anchor=$3,statement=$4,status=$5,note=$6,updated_at=$7,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$8 RETURNING " + _C
)
_C_VER = "SELECT version FROM public.research_claims WHERE owner_id=$1 AND id=$2"

_B = (
    "id,scope_id,code,method,source,split,eval_set,checkpoint_rule,step,metrics,citation,run_id,"
    "test_eval_id,registered_by,version,updated_at"
)
_B_LIST = (
    "SELECT " + _B + " FROM public.research_baselines WHERE owner_id=$1"
    " AND ($2::text IS NULL OR scope_id=$2) ORDER BY code, id LIMIT 1000"
)
_B_GET = "SELECT " + _B + " FROM public.research_baselines WHERE owner_id=$1 AND id=$2"
_TEST_SOURCE = """
    SELECT t.id FROM public.research_test_evals t
    JOIN public.research_variants v ON v.owner_id=t.owner_id AND v.id=t.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    JOIN public.experiments e ON e.owner_id=t.owner_id AND e.id=t.run_id
    LEFT JOIN public.research_runs r ON r.owner_id=t.owner_id AND r.experiment_id=t.run_id
    WHERE t.owner_id=$1 AND t.id=$2 AND t.run_id=$3 AND i.scope_id=$4
      AND t.state='done' AND t.superseded_by IS NULL AND t.decided_at IS NOT NULL
      AND t.executed_at IS NOT NULL AND t.metrics=$5::jsonb
      AND (r.variant_id=t.variant_id OR (r.experiment_id IS NULL AND e.project=$6))
    FOR SHARE OF t
"""
_B_NEW = (
    "INSERT INTO public.research_baselines(owner_kind,owner_id,id,scope_id,code,method,source,split,"
    "eval_set,checkpoint_rule,step,metrics,citation,run_id,test_eval_id,registered_by,created_at,"
    "updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$16)"
    " RETURNING " + _B
)
_B_SET = (
    "UPDATE public.research_baselines SET method=$3,source=$4,split=$5,eval_set=$6,"
    "checkpoint_rule=$7,step=$8,metrics=$9,citation=$10,run_id=$11,test_eval_id=$12,updated_at=$13,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$14 RETURNING " + _B
)
_B_VER = "SELECT version FROM public.research_baselines WHERE owner_id=$1 AND id=$2"

_T = (
    "id,variant_id,run_id,checkpoint,state,split_hash,metrics,requested_by,decided_at,executed_by,"
    "executed_at,superseded_by,supersede_reason,version,created_at"
)
_T_LIST = (
    "SELECT " + _T + " FROM public.research_test_evals WHERE owner_id=$1"
    " AND ($2::uuid IS NULL OR variant_id=$2) ORDER BY created_at DESC, id LIMIT 500"
)
_T_GET = "SELECT " + _T + " FROM public.research_test_evals WHERE owner_id=$1 AND id=$2"
_T_LIVE = (
    "SELECT id FROM public.research_test_evals WHERE owner_id=$1 AND variant_id=$2"
    " AND superseded_by IS NULL AND state<>'rejected' FOR UPDATE"
)
_T_NEW = (
    "INSERT INTO public.research_test_evals(owner_kind,owner_id,id,variant_id,run_id,checkpoint,"
    "state,split_hash,requested_by,supersede_reason,created_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,'requested',$6,$7,$8,$9) RETURNING " + _T
)
_T_SUPERSEDE = (
    "UPDATE public.research_test_evals SET superseded_by=$3,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND superseded_by IS NULL RETURNING version"
)
_T_SET = (
    "UPDATE public.research_test_evals SET state=$3,split_hash=$4,metrics=$5,decided_at=$6,"
    "executed_by=$7,executed_at=$8,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$9"
    " RETURNING " + _T
)
_T_VER = "SELECT version FROM public.research_test_evals WHERE owner_id=$1 AND id=$2"

_F_DEL = "DELETE FROM public.research_findings WHERE owner_id=$1 AND id=$2"
_C_DEL = "DELETE FROM public.research_claims WHERE owner_id=$1 AND id=$2"
_LINKS_OF = "DELETE FROM public.research_links WHERE owner_id=$1 AND (src_id=$2 OR dst_id=$2)"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _finding(r: asyncpg.Record) -> Finding:
    return Finding(
        r["id"],
        r["scope_id"],
        r["code"],
        r["kind"],
        r["title"],
        r["body"],
        r["status"],
        _json(r["created_by"]) or {},
        r["version"],
        r["created_at"],
        r["updated_at"],
    )


def _claim(r: asyncpg.Record) -> Claim:
    return Claim(
        r["id"],
        r["scope_id"],
        r["code"],
        r["paper_kind"],
        r["paper_id"],
        r["anchor"],
        r["statement"],
        r["status"],
        r["note"],
        r["version"],
        r["updated_at"],
    )


def _baseline(r: asyncpg.Record) -> Baseline:
    return Baseline(
        r["id"],
        r["scope_id"],
        r["code"],
        r["method"],
        r["source"],
        r["split"],
        r["eval_set"],
        r["checkpoint_rule"],
        r["step"],
        _json(r["metrics"]) or {},
        r["citation"],
        r["run_id"],
        r["test_eval_id"],
        _json(r["registered_by"]) or {},
        r["version"],
        r["updated_at"],
    )


def _eval(r: asyncpg.Record) -> TestEval:
    return TestEval(
        r["id"],
        r["variant_id"],
        r["run_id"],
        _json(r["checkpoint"]) or {},
        r["state"],
        r["split_hash"],
        _json(r["metrics"]) or {},
        _json(r["requested_by"]) or {},
        r["decided_at"],
        _json(r["executed_by"]) or {},
        r["executed_at"],
        r["superseded_by"],
        r["supersede_reason"],
        r["version"],
        r["created_at"],
    )


async def _conflict(conn: Any, sql: str, owner: UUID, key: UUID) -> Exception:
    current = await conn.fetchval(sql, owner, key)
    return FindingNotFound() if current is None else FindingConflict(current)


class PostgresFindingStore(ResearchChanges):
    @tenant_query
    async def findings(self, ctx: TenantContext, scope_id: str | None = None) -> list[Finding]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_finding(r) for r in await conn.fetch(_F_LIST, ctx.user_id, scope_id)]

    @tenant_query
    async def get_finding(self, ctx: TenantContext, finding_id: UUID) -> Finding:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_F_GET, ctx.user_id, finding_id)
        if row is None:
            raise FindingNotFound
        return _finding(row)

    @tenant_query
    async def save_finding(
        self, ctx: TenantContext, f: Finding, now: datetime, *, expected: int | None = None
    ) -> Finding:
        check_finding(f)
        inverse: JsonObject | None = None
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            if expected is None:
                try:
                    row = await conn.fetchrow(
                        _F_NEW,
                        ctx.user_id,
                        f.id,
                        f.scope_id,
                        f.code,
                        f.kind,
                        f.title.strip(),
                        f.body,
                        f.status,
                        dict(f.created_by),
                        now,
                    )
                except asyncpg.UniqueViolationError:
                    raise FindingConflict(0) from None
            else:
                prior = await conn.fetchrow(_F_LOCK, ctx.user_id, f.id)
                if prior is None:
                    raise FindingNotFound
                # Editing the body may also change mention links. Never partially undo it.
                if (prior["kind"], prior["title"], prior["body"]) == (
                    f.kind,
                    f.title.strip(),
                    f.body,
                ) and prior["status"] != f.status:
                    inverse = {"status": prior["status"]}
                row = await conn.fetchrow(
                    _F_SET,
                    ctx.user_id,
                    f.id,
                    f.kind,
                    f.title.strip(),
                    f.body,
                    f.status,
                    now,
                    expected,
                )
                if row is None:
                    raise await _conflict(conn, _F_VER, ctx.user_id, f.id)
            assert row is not None
            operation = "create" if expected is None else "status" if inverse else "update"
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.finding." + operation,
                row["id"],
                row["scope_id"],
                before=expected or 0,
                after=row["version"],
                inverse=inverse,
            )
            await self._changed(ctx, unit, row["scope_id"], "research.finding.changed", row["id"])
        return _finding(row)

    async def _delete(
        self, ctx: TenantContext, kind: str, lock: str, delete: str, key: UUID, expected: int
    ) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(lock, ctx.user_id, key)
            if row is None:
                raise FindingNotFound
            if row["version"] != expected:
                raise FindingConflict(row["version"])
            await conn.execute(_LINKS_OF, ctx.user_id, key)
            await conn.execute(delete, ctx.user_id, key)
            await audit_change(
                self._db,
                conn,
                ctx,
                f"research.{kind}.delete",
                key,
                row["scope_id"],
                before=expected,
                after=0,
            )
            await self._changed(ctx, unit, row["scope_id"], f"research.{kind}.changed", key)

    @tenant_query
    async def delete_finding(self, ctx: TenantContext, finding_id: UUID, expected: int) -> None:
        await self._delete(ctx, "finding", _F_LOCK, _F_DEL, finding_id, expected)

    @tenant_query
    async def delete_claim(self, ctx: TenantContext, claim_id: UUID, expected: int) -> None:
        await self._delete(ctx, "claim", _C_LOCK, _C_DEL, claim_id, expected)

    @tenant_query
    async def claims(self, ctx: TenantContext, scope_id: str | None = None) -> list[Claim]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_claim(r) for r in await conn.fetch(_C_LIST, ctx.user_id, scope_id)]

    @tenant_query
    async def get_claim(self, ctx: TenantContext, claim_id: UUID) -> Claim:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_C_GET, ctx.user_id, claim_id)
        if row is None:
            raise FindingNotFound
        return _claim(row)

    @tenant_query
    async def save_claim(
        self, ctx: TenantContext, c: Claim, now: datetime, *, expected: int | None = None
    ) -> Claim:
        check_claim(c)
        inverse: JsonObject | None = None
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            if expected is None:
                # Old free-text citations remain opaque. UUIDs are actual project objects.
                try:
                    paper = UUID(c.paper_id.strip())
                except ValueError:
                    paper = None
                if paper is not None:
                    query = _LIBRARY_PAPER if c.paper_kind == "library" else _RECORD_PAPER
                    if await conn.fetchval(query, ctx.user_id, c.scope_id, paper) is None:
                        raise FindingNotFound
                try:
                    row = await conn.fetchrow(
                        _C_NEW,
                        ctx.user_id,
                        c.id,
                        c.scope_id,
                        c.code,
                        c.paper_kind,
                        c.paper_id,
                        c.anchor,
                        c.statement,
                        c.status,
                        c.note,
                        now,
                    )
                except asyncpg.UniqueViolationError:
                    raise FindingConflict(0) from None
            else:
                prior = await conn.fetchrow(_C_LOCK, ctx.user_id, c.id)
                if prior is None:
                    raise FindingNotFound
                if (prior["anchor"], prior["statement"]) == (c.anchor, c.statement) and (
                    prior["status"],
                    prior["note"],
                ) != (c.status, c.note):
                    inverse = {"private": {"status": prior["status"], "note": prior["note"]}}
                row = await conn.fetchrow(
                    _C_SET,
                    ctx.user_id,
                    c.id,
                    c.anchor,
                    c.statement,
                    c.status,
                    c.note,
                    now,
                    expected,
                )
                if row is None:
                    raise await _conflict(conn, _C_VER, ctx.user_id, c.id)
            assert row is not None
            operation = "create" if expected is None else "check" if inverse else "update"
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.claim." + operation,
                row["id"],
                row["scope_id"],
                before=expected or 0,
                after=row["version"],
                inverse=inverse,
            )
            await self._changed(ctx, unit, row["scope_id"], "research.claim.changed", row["id"])
        return _claim(row)

    @tenant_query
    async def baselines(self, ctx: TenantContext, scope_id: str | None = None) -> list[Baseline]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_baseline(r) for r in await conn.fetch(_B_LIST, ctx.user_id, scope_id)]

    @tenant_query
    async def get_baseline(self, ctx: TenantContext, baseline_id: UUID) -> Baseline:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_B_GET, ctx.user_id, baseline_id)
        if row is None:
            raise FindingNotFound
        return _baseline(row)

    @tenant_query
    async def save_baseline(
        self, ctx: TenantContext, b: Baseline, now: datetime, *, expected: int | None = None
    ) -> Baseline:
        check_baseline(b)
        values = (
            b.method.strip(),
            b.source,
            b.split,
            b.eval_set,
            b.checkpoint_rule,
            b.step,
            dict(b.metrics),
            b.citation,
            b.run_id,
            b.test_eval_id,
        )
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            # Recheck under the evaluation lock in case a concurrent retest superseded it.
            if (
                b.test_eval_id is not None
                and await conn.fetchval(
                    _TEST_SOURCE,
                    ctx.user_id,
                    b.test_eval_id,
                    b.run_id,
                    b.scope_id,
                    dict(b.metrics),
                    b.scope_id.rsplit("/project:", 1)[-1],
                )
                is None
            ):
                raise FindingNotFound
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _B_NEW,
                        ctx.user_id,
                        b.id,
                        b.scope_id,
                        b.code,
                        *values,
                        dict(b.registered_by),
                        now,
                    )
                else:
                    row = await conn.fetchrow(_B_SET, ctx.user_id, b.id, *values, now, expected)
                    if row is None:
                        raise await _conflict(conn, _B_VER, ctx.user_id, b.id)
            except asyncpg.UniqueViolationError:
                raise FindingConflict(0) from None
            except asyncpg.ForeignKeyViolationError:
                raise FindingNotFound from None
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.baseline.register" if expected is None else "research.baseline.update",
                row["id"],
                row["scope_id"],
                before=expected or 0,
                after=row["version"],
                inverse={"remove": True} if expected is None else None,
            )
            await self._changed(ctx, unit, row["scope_id"], "research.baseline.changed", row["id"])
        return _baseline(row)

    @tenant_query
    async def test_evals(
        self, ctx: TenantContext, variant_id: UUID | None = None
    ) -> list[TestEval]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_eval(r) for r in await conn.fetch(_T_LIST, ctx.user_id, variant_id)]

    @tenant_query
    async def get_test_eval(self, ctx: TenantContext, eval_id: UUID) -> TestEval:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_T_GET, ctx.user_id, eval_id)
        if row is None:
            raise FindingNotFound
        return _eval(row)

    @tenant_query
    async def request_test_eval(
        self, ctx: TenantContext, e: TestEval, now: datetime, *, supersede: UUID | None = None
    ) -> TestEval:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            live = await conn.fetchval(_T_LIVE, ctx.user_id, e.variant_id)
            if live is not None:
                if supersede is None or live != supersede:
                    raise FindingConflict(0, "test_eval_exists")
                revision = await conn.fetchval(_T_SUPERSEDE, ctx.user_id, live, e.id)
            try:
                row = await conn.fetchrow(
                    _T_NEW,
                    ctx.user_id,
                    e.id,
                    e.variant_id,
                    e.run_id,
                    dict(e.checkpoint),
                    e.split_hash,
                    dict(e.requested_by),
                    e.supersede_reason,
                    now,
                )
            except asyncpg.UniqueViolationError:
                raise FindingConflict(0, "test_eval_exists") from None
            except asyncpg.ForeignKeyViolationError:
                raise FindingNotFound from None
            assert row is not None
            scope = await self._variant_scope(ctx, unit, row["variant_id"])
            if live is not None:
                await audit_change(
                    self._db,
                    conn,
                    ctx,
                    "research.test_eval.supersede",
                    live,
                    scope,
                    before=revision - 1,
                    after=revision,
                )
            await audit_change(self._db, conn, ctx, "research.test_eval.request", row["id"], scope)
            await self._changed(ctx, unit, scope, "research.test_eval.requested", row["id"])
        return _eval(row)

    @tenant_query
    async def save_test_eval(self, ctx: TenantContext, e: TestEval, *, expected: int) -> TestEval:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(
                _T_SET,
                ctx.user_id,
                e.id,
                e.state,
                e.split_hash,
                dict(e.metrics),
                e.decided_at,
                dict(e.executed_by),
                e.executed_at,
                expected,
            )
            if row is None:
                raise await _conflict(conn, _T_VER, ctx.user_id, e.id)
            scope = await self._variant_scope(ctx, unit, row["variant_id"])
            operation = {"done": "complete", "approved": "approve", "rejected": "reject"}.get(
                row["state"], "update"
            )
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.test_eval." + operation,
                row["id"],
                scope,
                before=expected,
                after=row["version"],
            )
            if row["state"] == "done":
                await self._changed(ctx, unit, scope, "research.test_eval.completed", row["id"])
        return _eval(row)
