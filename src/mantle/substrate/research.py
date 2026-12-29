"""Research workbench core store (0065). Every statement is fixed; values are parameters."""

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
from .research_protocol import (
    ALL_LISTED,
    LISTED,
    SIDE_LISTED,
    SIDE_TAG,
    CounterKind,
    Idea,
    Link,
    Repo,
    ResearchConflict,
    ResearchInUse,
    ResearchNotFound,
    Variant,
    check_idea,
    check_link,
    check_variant,
)

_IDEA = (
    "id,scope_id,slug,title,origin,status,tags,conclusion,created_by,version,created_at,updated_at"
)
_IDEAS = (
    "SELECT " + _IDEA + " FROM public.research_ideas WHERE owner_id=$1"
    " AND ($2::text IS NULL OR scope_id=$2) ORDER BY updated_at DESC, id LIMIT 500"
)
_IDEA_GET = "SELECT " + _IDEA + " FROM public.research_ideas WHERE owner_id=$1 AND id=$2"
_IDEA_NEW = (
    "INSERT INTO public.research_ideas(owner_kind,owner_id,id,scope_id,slug,title,origin,status,"
    "tags,conclusion,created_by,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$11) RETURNING " + _IDEA
)
_IDEA_SET = (
    "UPDATE public.research_ideas SET slug=$3,title=$4,origin=$5,status=$6,tags=$7,conclusion=$8,"
    "updated_at=$9,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$10 RETURNING " + _IDEA
)
_LOCK_IDEA = _IDEA_GET + " FOR UPDATE"
_IDEA_VERSION = "SELECT version FROM public.research_ideas WHERE owner_id=$1 AND id=$2"

_VAR = (
    "id,idea_id,slug,title,parent_id,change_summary,config,code_refs,status,result_summary,"
    "key_metric,created_by,version,created_at"
)
_VARS = (
    "SELECT " + _VAR + " FROM (SELECT * FROM public.research_variants"
    " WHERE owner_id=$1 AND idea_id=$2"
    " ORDER BY status IN ('queued','running') DESC, updated_at DESC, id DESC LIMIT"
    " (SELECT CASE WHEN $3::boolean THEN $4::integer"
    " WHEN $5::text=ANY(tags) THEN $6::integer ELSE $7::integer END"
    " FROM public.research_ideas WHERE owner_id=$1 AND id=$2)) v ORDER BY created_at, id"
)
_VAR_FIND = (
    "SELECT " + _VAR + " FROM public.research_variants WHERE owner_id=$1 AND idea_id=$2 AND slug=$3"
)
_VAR_COUNT = "SELECT count(*) FROM public.research_variants WHERE owner_id=$1 AND idea_id=$2"
_VAR_GET = "SELECT " + _VAR + " FROM public.research_variants WHERE owner_id=$1 AND id=$2"
_VAR_NEW = (
    "INSERT INTO public.research_variants(owner_kind,owner_id,id,idea_id,slug,title,parent_id,"
    "change_summary,config,code_refs,status,result_summary,key_metric,created_by,created_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$14) RETURNING " + _VAR
)
_VAR_SET = (
    "UPDATE public.research_variants SET slug=$3,title=$4,parent_id=$5,change_summary=$6,config=$7,"
    "code_refs=$8,status=$9,result_summary=$10,key_metric=$11,updated_at=$12,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$13 RETURNING " + _VAR
)
_LOCK_VAR = _VAR_GET + " FOR UPDATE"
_VAR_VERSION = "SELECT version FROM public.research_variants WHERE owner_id=$1 AND id=$2"

_REPO = "id,scope_id,name,device_id,path,remote_url,version"
_REPOS = (
    "SELECT " + _REPO + " FROM public.research_repos WHERE owner_id=$1"
    " AND ($2::text IS NULL OR scope_id=$2) ORDER BY name, id LIMIT 200"
)
_REPO_NEW = (
    "INSERT INTO public.research_repos(owner_kind,owner_id,id,scope_id,name,device_id,path,"
    "remote_url,created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$8) RETURNING "
    + _REPO
)
_REPO_SET = (
    "UPDATE public.research_repos SET name=$3,device_id=$4,path=$5,remote_url=$6,updated_at=$7,"
    "version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$8 RETURNING " + _REPO
)
_REPO_VERSION = "SELECT version FROM public.research_repos WHERE owner_id=$1 AND id=$2"

_LINK = "id,src_kind,src_id,dst_kind,rel,dst_id,dst_key,origin,created_by,created_at"
_LINKS = (
    "SELECT " + _LINK + " FROM public.research_links WHERE owner_id=$1"
    " AND ($2::uuid IS NULL OR src_id=$2) AND ($3::uuid IS NULL OR dst_id=$3)"
    " AND ($4::text IS NULL OR dst_key=$4) ORDER BY created_at, id LIMIT 1000"
)
_LINK_NEW = (
    "INSERT INTO public.research_links(owner_kind,owner_id,id,src_kind,src_id,dst_kind,dst_id,"
    "dst_key,rel,origin,created_by,created_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)"
    " ON CONFLICT DO NOTHING RETURNING " + _LINK
)
_LINK_SAME = (
    "SELECT "
    + _LINK
    + " FROM public.research_links WHERE owner_id=$1 AND src_kind=$2 AND src_id=$3"
    " AND dst_kind=$4 AND coalesce(dst_id::text, dst_key)=coalesce($5::uuid::text, $6) AND rel=$7"
)
_LINK_DEL = "DELETE FROM public.research_links WHERE owner_id=$1 AND id=$2 RETURNING id"

_COUNTER = (
    "INSERT INTO public.research_counters(owner_kind,owner_id,scope_id,kind,next)"
    " VALUES ('user',$1,$2,$3,2) ON CONFLICT (owner_id,owner_kind,scope_id,kind)"
    " DO UPDATE SET next=public.research_counters.next+1 RETURNING next-1"
)

# What keeps a variant from being removed. A test evaluation is what locks the test set.
_IN_USE = """
    SELECT CASE
      WHEN EXISTS (SELECT FROM public.research_test_evals
        WHERE owner_id=$1 AND variant_id=ANY($2::uuid[])) THEN 'test_eval'
      WHEN EXISTS (SELECT FROM public.research_runs r JOIN public.experiments e
        ON e.owner_id=r.owner_id AND e.id=r.experiment_id
        WHERE r.owner_id=$1 AND r.variant_id=ANY($2::uuid[]) AND e.status='running')
        THEN 'running'
      WHEN EXISTS (SELECT FROM public.research_queue_items WHERE owner_id=$1
        AND variant_id=ANY($2::uuid[]) AND state IN ('queued','dispatching','running'))
        THEN 'queued'
      WHEN EXISTS (SELECT FROM public.research_variants
        WHERE owner_id=$1 AND id=ANY($2::uuid[]) AND status IN ('queued','running')) THEN 'running'
    END
"""
_LOCK_VARS = "SELECT id FROM public.research_variants WHERE owner_id=$1 AND idea_id=$2 FOR UPDATE"
_IDEA_DEL = "DELETE FROM public.research_ideas WHERE owner_id=$1 AND id=$2"
_VAR_DEL = "DELETE FROM public.research_variants WHERE owner_id=$1 AND id=$2"
_LINKS_OF = (
    "DELETE FROM public.research_links"
    " WHERE owner_id=$1 AND (src_id=ANY($2::uuid[]) OR dst_id=ANY($2::uuid[]))"
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _idea(r: asyncpg.Record) -> Idea:
    return Idea(
        r["id"],
        r["scope_id"],
        r["slug"],
        r["title"],
        r["origin"],
        r["status"],
        tuple(r["tags"]),
        r["conclusion"],
        _json(r["created_by"]) or {},
        r["version"],
        r["created_at"],
        r["updated_at"],
    )


def _variant(r: asyncpg.Record) -> Variant:
    return Variant(
        r["id"],
        r["idea_id"],
        r["slug"],
        r["title"],
        r["parent_id"],
        r["change_summary"],
        _json(r["config"]) or {},
        tuple(_json(r["code_refs"]) or ()),
        r["status"],
        r["result_summary"],
        _json(r["key_metric"]),
        _json(r["created_by"]) or {},
        r["version"],
        r["created_at"],
    )


def _repo(r: asyncpg.Record) -> Repo:
    return Repo(
        r["id"], r["scope_id"], r["name"], r["device_id"], r["path"], r["remote_url"], r["version"]
    )


def _link(r: asyncpg.Record) -> Link:
    return Link(
        r["id"],
        r["src_kind"],
        r["src_id"],
        r["dst_kind"],
        r["rel"],
        r["dst_id"],
        r["dst_key"],
        r["origin"],
        _json(r["created_by"]) or {},
        r["created_at"],
    )


async def _conflict(conn: Any, sql: str, owner: UUID, row_id: UUID) -> Exception:
    current = await conn.fetchval(sql, owner, row_id)
    return ResearchNotFound() if current is None else ResearchConflict(current)


class PostgresResearchStore(ResearchChanges):
    @tenant_query
    async def ideas(self, ctx: TenantContext, scope_id: str | None = None) -> list[Idea]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_idea(r) for r in await conn.fetch(_IDEAS, ctx.user_id, scope_id)]

    @tenant_query
    async def get_idea(self, ctx: TenantContext, idea_id: UUID) -> Idea:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_IDEA_GET, ctx.user_id, idea_id)
        if row is None:
            raise ResearchNotFound
        return _idea(row)

    @tenant_query
    async def save_idea(
        self, ctx: TenantContext, idea: Idea, now: datetime, *, expected: int | None = None
    ) -> Idea:
        check_idea(idea)
        values = (
            idea.slug,
            idea.title.strip(),
            idea.origin,
            idea.status,
            list(idea.tags),
            idea.conclusion,
        )
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            prev = (
                await conn.fetchrow(_LOCK_IDEA, ctx.user_id, idea.id)
                if expected is not None
                else None
            )
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _IDEA_NEW,
                        ctx.user_id,
                        idea.id,
                        idea.scope_id,
                        *values,
                        dict(idea.created_by),
                        now,
                    )
                else:
                    row = await conn.fetchrow(
                        _IDEA_SET, ctx.user_id, idea.id, *values, now, expected
                    )
                    if row is None:
                        raise await _conflict(conn, _IDEA_VERSION, ctx.user_id, idea.id)
            except asyncpg.UniqueViolationError:
                raise ResearchConflict(expected or 0) from None
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.idea.create" if prev is None else "research.idea.update",
                row["id"],
                row["scope_id"],
                before=expected or 0,
                after=row["version"],
                inverse={
                    "private": {
                        k: prev[k]
                        for k in ("slug", "title", "origin", "status", "tags", "conclusion")
                    }
                }
                if prev
                else None,
            )
            await self._changed(ctx, unit, row["scope_id"], "research.idea.changed", row["id"])
        return _idea(row)

    @tenant_query
    async def delete_idea(self, ctx: TenantContext, idea_id: UUID, expected: int) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(_LOCK_IDEA, ctx.user_id, idea_id)
            if row is None:
                raise ResearchNotFound
            if row["version"] != expected:
                raise ResearchConflict(row["version"])
            own = [r["id"] for r in await conn.fetch(_LOCK_VARS, ctx.user_id, idea_id)]
            if used := await conn.fetchval(_IN_USE, ctx.user_id, own):
                raise ResearchInUse(used)
            await conn.execute(_LINKS_OF, ctx.user_id, [idea_id, *own])
            await conn.execute(_IDEA_DEL, ctx.user_id, idea_id)
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.idea.delete",
                idea_id,
                row["scope_id"],
                before=expected,
                after=0,
            )
            await self._changed(ctx, unit, row["scope_id"], "research.idea.changed", idea_id)

    @tenant_query
    async def variants(
        self, ctx: TenantContext, idea_id: UUID, *, archived: bool = False
    ) -> list[Variant]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _VARS, ctx.user_id, idea_id, archived, ALL_LISTED, SIDE_TAG, SIDE_LISTED, LISTED
            )
        return [_variant(r) for r in rows]

    @tenant_query
    async def find_variant(self, ctx: TenantContext, idea_id: UUID, slug: str) -> Variant | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_VAR_FIND, ctx.user_id, idea_id, slug)
        return None if row is None else _variant(row)

    @tenant_query
    async def count_variants(self, ctx: TenantContext, idea_id: UUID) -> int:
        async with self._db.tenant_transaction(ctx) as conn:
            return int(await conn.fetchval(_VAR_COUNT, ctx.user_id, idea_id))

    @tenant_query
    async def get_variant(self, ctx: TenantContext, variant_id: UUID) -> Variant:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_VAR_GET, ctx.user_id, variant_id)
        if row is None:
            raise ResearchNotFound
        return _variant(row)

    @tenant_query
    async def save_variant(
        self, ctx: TenantContext, variant: Variant, now: datetime, *, expected: int | None = None
    ) -> Variant:
        check_variant(variant)
        values = (
            variant.slug,
            variant.title.strip(),
            variant.parent_id,
            variant.change_summary,
            dict(variant.config),
            [dict(r) for r in variant.code_refs],
            variant.status,
            variant.result_summary,
            dict(variant.key_metric) if variant.key_metric is not None else None,
        )
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            prev = (
                await conn.fetchrow(_LOCK_VAR, ctx.user_id, variant.id)
                if expected is not None
                else None
            )
            try:
                if expected is None:
                    row = await conn.fetchrow(
                        _VAR_NEW,
                        ctx.user_id,
                        variant.id,
                        variant.idea_id,
                        *values,
                        dict(variant.created_by),
                        now,
                    )
                else:
                    row = await conn.fetchrow(
                        _VAR_SET, ctx.user_id, variant.id, *values, now, expected
                    )
                    if row is None:
                        raise await _conflict(conn, _VAR_VERSION, ctx.user_id, variant.id)
            except asyncpg.UniqueViolationError:
                raise ResearchConflict(expected or 0) from None
            except asyncpg.ForeignKeyViolationError:
                raise ResearchNotFound from None
            assert row is not None
            scope = await self._variant_scope(ctx, unit, row["id"])
            inverse: JsonObject | None = None
            if prev is None:
                if row["parent_id"] is not None:
                    inverse = {"derived": True}
            elif (
                prev["parent_id"] == row["parent_id"]
                and prev["code_refs"] == row["code_refs"]
                and prev["status"] not in ("queued", "running")
                and row["status"] not in ("queued", "running")
            ):
                inverse = {
                    "private": {
                        k: prev[k]
                        for k in (
                            "slug",
                            "title",
                            "change_summary",
                            "config",
                            "status",
                            "result_summary",
                            "key_metric",
                        )
                    }
                }
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.variant.update" if prev else "research.variant.create",
                row["id"],
                scope,
                before=expected or 0,
                after=row["version"],
                inverse=inverse,
            )
            await self._changed(ctx, unit, scope, "research.variant.changed", row["id"])
        return _variant(row)

    @tenant_query
    async def delete_variant(self, ctx: TenantContext, variant_id: UUID, expected: int) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(_LOCK_VAR, ctx.user_id, variant_id)
            if row is None:
                raise ResearchNotFound
            if row["version"] != expected:
                raise ResearchConflict(row["version"])
            if used := await conn.fetchval(_IN_USE, ctx.user_id, [variant_id]):
                raise ResearchInUse(used)
            scope = await self._variant_scope(ctx, unit, variant_id)
            await conn.execute(_LINKS_OF, ctx.user_id, [variant_id])
            await conn.execute(_VAR_DEL, ctx.user_id, variant_id)
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.variant.delete",
                variant_id,
                scope,
                before=expected,
                after=0,
            )
            await self._changed(ctx, unit, scope, "research.variant.changed", variant_id)

    @tenant_query
    async def repos(self, ctx: TenantContext, scope_id: str | None = None) -> list[Repo]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_repo(r) for r in await conn.fetch(_REPOS, ctx.user_id, scope_id)]

    @tenant_query
    async def save_repo(
        self, ctx: TenantContext, repo: Repo, now: datetime, *, expected: int | None = None
    ) -> Repo:
        values = (repo.name, repo.device_id, repo.path, repo.remote_url)
        async with self._db.tenant_transaction(ctx) as conn:
            if expected is None:
                row = await conn.fetchrow(
                    _REPO_NEW, ctx.user_id, repo.id, repo.scope_id, *values, now
                )
            else:
                row = await conn.fetchrow(_REPO_SET, ctx.user_id, repo.id, *values, now, expected)
                if row is None:
                    raise await _conflict(conn, _REPO_VERSION, ctx.user_id, repo.id)
            assert row is not None
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.repo.write",
                row["id"],
                row["scope_id"],
                before=expected or 0,
                after=row["version"],
            )
        return _repo(row)

    @tenant_query
    async def links(
        self,
        ctx: TenantContext,
        *,
        src_id: UUID | None = None,
        dst_id: UUID | None = None,
        dst_key: str | None = None,
    ) -> list[Link]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LINKS, ctx.user_id, src_id, dst_id, dst_key)
        return [_link(r) for r in rows]

    @tenant_query
    async def add_link(self, ctx: TenantContext, link: Link, now: datetime) -> Link:
        check_link(link)
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _LINK_NEW,
                ctx.user_id,
                link.id,
                link.src_kind,
                link.src_id,
                link.dst_kind,
                link.dst_id,
                link.dst_key,
                link.rel,
                link.origin,
                dict(link.created_by),
                now,
            )
            if row is not None:
                await audit_change(
                    self._db,
                    conn,
                    ctx,
                    "research.link.add",
                    link.id,
                    f"user:{ctx.user_id}",
                    inverse={"created": now.isoformat()} if link.origin == "manual" else None,
                )
            else:
                row = await conn.fetchrow(
                    _LINK_SAME,
                    ctx.user_id,
                    link.src_kind,
                    link.src_id,
                    link.dst_kind,
                    link.dst_id,
                    link.dst_key,
                    link.rel,
                )
        assert row is not None
        return _link(row)

    @tenant_query
    async def delete_link(self, ctx: TenantContext, link_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_LINK_DEL, ctx.user_id, link_id) is None:
                raise ResearchNotFound
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.link.remove",
                link_id,
                f"user:{ctx.user_id}",
                before=1,
                after=0,
            )

    @tenant_query
    async def next_code(self, ctx: TenantContext, scope_id: str, kind: CounterKind) -> int:
        async with self._db.tenant_transaction(ctx) as conn:
            value = await conn.fetchval(_COUNTER, ctx.user_id, scope_id, kind)
        return int(value)
