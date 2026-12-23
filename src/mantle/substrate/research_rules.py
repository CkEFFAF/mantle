"""Stop rules, research documents and bot reads store (0070). Fixed statements only."""

import json
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust

from .protocol import UnitOfWork
from .registry import tenant_query
from .research_audit import audit_change
from .research_changes import ResearchChanges
from .research_rules_protocol import (
    BotRead,
    InvalidRule,
    OnboardingDoc,
    ResearchDoc,
    RuleConflict,
    RuleNotFound,
    StopRule,
    check_rule,
)

_R = "id,scope_id,code,rule,applies_to,enabled,doc_id,version,updated_at"
_R_GET = "SELECT " + _R + " FROM public.research_stop_rules WHERE owner_id=$1 AND id=$2"
_R_LIST = (
    "SELECT "
    + _R
    + " FROM public.research_stop_rules WHERE owner_id=$1 AND scope_id=$2 ORDER BY code LIMIT 200"
)
_R_NEW = (
    "INSERT INTO public.research_stop_rules(owner_kind,owner_id,id,scope_id,code,rule,applies_to,enabled,doc_id,"
    "created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$9) RETURNING " + _R
)
_R_SET = (
    "UPDATE public.research_stop_rules SET rule=$3,applies_to=$4,enabled=$5,doc_id=$6,updated_at=$7,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$8 RETURNING " + _R
)
_R_VER = "SELECT version FROM public.research_stop_rules WHERE owner_id=$1 AND id=$2"
_R_DEL = (
    "DELETE FROM public.research_stop_rules WHERE owner_id=$1 AND id=$2"
    " AND ($3::integer IS NULL OR version=$3) RETURNING scope_id,version"
)

_D = "id,scope_id,entry_id,code,kind,bot_onboarding,priority,revision,summary,version,revised_at"
_D_LIST = (
    "SELECT " + _D + " FROM public.research_docs WHERE owner_id=$1 AND scope_id=$2"
    " ORDER BY bot_onboarding DESC, priority, code LIMIT 200"
)
_D_GET = "SELECT " + _D + " FROM public.research_docs WHERE owner_id=$1 AND id=$2"
_D_NEW = (
    "INSERT INTO public.research_docs(owner_kind,owner_id,id,scope_id,entry_id,code,kind,bot_onboarding,priority,"
    "summary,revised_at,created_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$10) RETURNING "
    + _D
)
_D_SET = (
    "UPDATE public.research_docs SET bot_onboarding=$3,priority=$4,summary=$5,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$6 RETURNING " + _D
)
_D_PREVIOUS = """
    SELECT bot_onboarding,priority,summary FROM public.research_docs
    WHERE owner_id=$1 AND id=$2 AND version=$3 FOR NO KEY UPDATE
"""
_D_VER = "SELECT version FROM public.research_docs WHERE owner_id=$1 AND id=$2"
_D_BUMP = (
    "UPDATE public.research_docs SET revision=revision+1, revised_at=$3"
    " WHERE owner_id=$1 AND entry_id=$2 AND revised_at<=$4 RETURNING " + _D
)

# Onboarding documents with their current extracted text; documents without readable text
# (folder, binary, encrypted) still come back so readers can use the summary.
_D_ONBOARDING = """
    SELECT d.id,d.scope_id,d.entry_id,d.code,d.kind,d.bot_onboarding,d.priority,d.revision,
        d.summary,d.version,d.revised_at,i.name AS title,i.trust,i.provenance,
        CASE WHEN b.encrypted IS FALSE AND b.refcount>0 THEN left(b.extracted_text,20000) END AS text
    FROM public.research_docs d
    JOIN public.library_items i ON i.owner_id=d.owner_id AND i.id=d.entry_id AND i.deleted_at IS NULL
    LEFT JOIN public.file_versions v
        ON v.owner_id=i.owner_id AND v.item_id=i.id AND v.id=i.current_version_id
    LEFT JOIN public.blobs b ON b.owner_id=v.owner_id AND b.sha256=v.blob_sha256
    WHERE d.owner_id=$1 AND d.scope_id=$2 AND d.bot_onboarding
    ORDER BY d.priority, d.code LIMIT 20
"""

_B = "bot_id,doc_id,revision_read,read_at,run_id"
_B_PUT = (
    "INSERT INTO public.research_bot_reads(owner_kind,owner_id,bot_id,doc_id,revision_read,read_at,run_id)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6) ON CONFLICT (owner_id,owner_kind,bot_id,doc_id)"
    " DO UPDATE SET revision_read=$4,read_at=$5,run_id=$6"
    " WHERE research_bot_reads.revision_read<$4 RETURNING " + _B
)
_B_GET = (
    "SELECT " + _B + " FROM public.research_bot_reads WHERE owner_id=$1 AND bot_id=$2 AND doc_id=$3"
)
_B_LIST = (
    "SELECT " + _B + " FROM public.research_bot_reads WHERE owner_id=$1 AND bot_id=$2 LIMIT 500"
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _rule(r: asyncpg.Record) -> StopRule:
    return StopRule(
        r["id"],
        r["scope_id"],
        r["code"],
        _json(r["rule"]) or {},
        _json(r["applies_to"]) or {},
        r["enabled"],
        r["doc_id"],
        r["version"],
        r["updated_at"],
    )


def _doc(r: asyncpg.Record) -> ResearchDoc:
    return ResearchDoc(
        r["id"],
        r["scope_id"],
        r["entry_id"],
        r["code"],
        r["kind"],
        r["bot_onboarding"],
        r["priority"],
        r["revision"],
        r["summary"],
        r["version"],
        r["revised_at"],
    )


def _onboarding(r: asyncpg.Record, reader: UUID) -> OnboardingDoc:
    provenance = r["provenance"]
    if isinstance(provenance, str):
        provenance = json.loads(provenance)
    trust = content_trust(r["trust"], provenance or {}, reader=reader)
    return OnboardingDoc(_doc(r), r["title"], r["text"], trust)


def _read(r: asyncpg.Record) -> BotRead:
    return BotRead(r["bot_id"], r["doc_id"], r["revision_read"], r["read_at"], r["run_id"])


async def _conflict(conn: Any, sql: str, owner: UUID, key: UUID) -> Exception:
    current = await conn.fetchval(sql, owner, key)
    return RuleNotFound() if current is None else RuleConflict(current)


class PostgresRuleStore(ResearchChanges):
    @tenant_query
    async def get_rule(self, ctx: TenantContext, rule_id: UUID) -> StopRule:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_R_GET, ctx.user_id, rule_id)
        if row is None:
            raise RuleNotFound
        return _rule(row)

    @tenant_query
    async def rules(self, ctx: TenantContext, scope_id: str) -> list[StopRule]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_rule(r) for r in await conn.fetch(_R_LIST, ctx.user_id, scope_id)]

    @tenant_query
    async def save_rule(
        self, ctx: TenantContext, rule: StopRule, now: datetime, *, expected: int | None = None
    ) -> StopRule:
        check_rule(rule)
        values = (dict(rule.rule), dict(rule.applies_to), rule.enabled, rule.doc_id)
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _R_NEW, ctx.user_id, rule.id, rule.scope_id, rule.code, *values, now
                    )
                else:
                    row = await conn.fetchrow(_R_SET, ctx.user_id, rule.id, *values, now, expected)
                    if row is None:
                        raise await _conflict(conn, _R_VER, ctx.user_id, rule.id)
            except asyncpg.UniqueViolationError:
                raise RuleConflict(0) from None
            except asyncpg.ForeignKeyViolationError:
                raise InvalidRule("doc_id") from None
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.stop_rule.write",
                row["id"],
                row["scope_id"],
                before=row["version"] - 1,
                after=row["version"],
            )
        return _rule(row)

    @tenant_query
    async def delete_rule(
        self, ctx: TenantContext, rule_id: UUID, *, expected: int | None = None
    ) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_R_DEL, ctx.user_id, rule_id, expected)
            if row is None:
                raise await _conflict(conn, _R_VER, ctx.user_id, rule_id)
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.stop_rule.delete",
                rule_id,
                row["scope_id"],
                before=row["version"],
                after=0,
            )

    @tenant_query
    async def docs(self, ctx: TenantContext, scope_id: str) -> list[ResearchDoc]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_doc(r) for r in await conn.fetch(_D_LIST, ctx.user_id, scope_id)]

    @tenant_query
    async def get_doc(self, ctx: TenantContext, doc_id: UUID) -> ResearchDoc:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_D_GET, ctx.user_id, doc_id)
        if row is None:
            raise RuleNotFound
        return _doc(row)

    @tenant_query
    async def save_doc(
        self, ctx: TenantContext, doc: ResearchDoc, now: datetime, *, expected: int | None = None
    ) -> ResearchDoc:
        if len(doc.summary) > 1000:
            raise InvalidRule("summary")
        inverse: JsonObject | None = None
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _D_NEW,
                        ctx.user_id,
                        doc.id,
                        doc.scope_id,
                        doc.entry_id,
                        doc.code,
                        doc.kind,
                        doc.bot_onboarding,
                        doc.priority,
                        doc.summary,
                        now,
                    )
                else:
                    previous = await conn.fetchrow(_D_PREVIOUS, ctx.user_id, doc.id, expected)
                    if previous is None:
                        raise await _conflict(conn, _D_VER, ctx.user_id, doc.id)
                    # The activity service seals private metadata or drops the inverse.
                    inverse = {"private": dict(previous)}
                    row = await conn.fetchrow(
                        _D_SET,
                        ctx.user_id,
                        doc.id,
                        doc.bot_onboarding,
                        doc.priority,
                        doc.summary,
                        expected,
                    )
                    if row is None:
                        raise await _conflict(conn, _D_VER, ctx.user_id, doc.id)
            except asyncpg.UniqueViolationError:
                raise RuleConflict(0) from None
            except asyncpg.ForeignKeyViolationError:
                raise RuleNotFound from None
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.doc.create" if expected is None else "research.doc.update",
                row["id"],
                row["scope_id"],
                before=row["version"] - 1,
                after=row["version"],
                inverse=inverse,
            )
        return _doc(row)

    @tenant_query
    async def bump_revision(
        self,
        ctx: TenantContext,
        entry_id: UUID,
        now: datetime,
        debounce_s: int = 30,
        *,
        changed_at: datetime | None = None,
        work: UnitOfWork | None = None,
    ) -> list[ResearchDoc]:
        cutoff = now - timedelta(seconds=debounce_s)
        if changed_at is not None and changed_at > cutoff:
            return []
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            rows = await conn.fetch(_D_BUMP, ctx.user_id, entry_id, now, changed_at or cutoff)
            for row in rows:
                await audit_change(
                    self._db,
                    conn,
                    ctx,
                    "research.doc.revised",
                    row["id"],
                    row["scope_id"],
                    before=row["revision"] - 1,
                    after=row["revision"],
                )
                await self._changed(ctx, unit, row["scope_id"], "research.doc.revised", row["id"])
        return [_doc(r) for r in rows]

    @tenant_query
    async def mark_read(self, ctx: TenantContext, read: BotRead) -> BotRead:
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                row = await conn.fetchrow(
                    _B_PUT,
                    ctx.user_id,
                    read.bot_id,
                    read.doc_id,
                    read.revision_read,
                    read.read_at,
                    read.run_id,
                )
            except asyncpg.ForeignKeyViolationError:
                raise RuleNotFound from None
            if row is None:
                recorded = await conn.fetchrow(_B_GET, ctx.user_id, read.bot_id, read.doc_id)
                if recorded is None:
                    raise RuleNotFound
                return _read(recorded)
            doc = await conn.fetchrow(_D_GET, ctx.user_id, row["doc_id"])
            if doc is None:
                raise RuleNotFound
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.doc.read",
                row["doc_id"],
                doc["scope_id"],
                after=row["revision_read"],
            )
        return _read(row)

    @tenant_query
    async def onboarding(self, ctx: TenantContext, scope_id: str) -> list[OnboardingDoc]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_D_ONBOARDING, ctx.user_id, scope_id)
        return [_onboarding(r, ctx.user_id) for r in rows]

    @tenant_query
    async def reads(self, ctx: TenantContext, bot_id: UUID) -> list[BotRead]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_read(r) for r in await conn.fetch(_B_LIST, ctx.user_id, bot_id)]
