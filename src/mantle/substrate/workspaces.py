"""Personal workspace settings, ordered bot memberships and activity snapshots."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .protocol import UnitOfWork
from .registry import tenant_query
from .workspaces_protocol import (
    BUILTINS,
    MAX_CUSTOM,
    InvalidSetting,
    LimitExceeded,
    NotFound,
    VersionConflict,
    Workspace,
    WorkspaceBot,
    ordered_bots,
    utc_day,
    validate_defaults,
    validate_workspace,
    within_automation_budget,
)

# The custom limit and primary membership both span multiple workspaces.
# Take a single owner-local lock in every mutation, including initial provisioning.
_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended('workspaces:' || $1::text,0))"
_KEYS = """
    SELECT coalesce(array_agg(w.key ORDER BY b."primary" DESC,w.idx,w.key)
        FILTER (WHERE b.bot_id IS NOT NULL), '{}'::text[])
    FROM public.workspaces w LEFT JOIN public.workspace_bots b
        ON b.owner_id=w.owner_id AND b.workspace_id=w.id AND b.bot_id=$2
    WHERE w.owner_id=$1 GROUP BY w.owner_id
"""
_SETTINGS = """
    SELECT w.settings FROM public.workspaces w
    JOIN public.workspace_bots m ON m.owner_id=w.owner_id AND m.workspace_id=w.id
    JOIN public.bots b ON b.owner_id=m.owner_id AND b.id=m.bot_id
    WHERE m.owner_id=$1 AND m.bot_id=$2 AND (
        (m."primary" AND ($3::text IS NULL OR (
            $3=b.scope_id AND starts_with(b.scope_id,'user:' || b.owner_id::text || '/agent:')
        )))
        OR $3=w.scope_id OR starts_with($3,w.scope_id || '/')
    )
"""
# Trigger tasks target a bot, not the event producer's domain. Attribute each call
# once per relevant budget, even when both bot and scope match. No cross-currency
# conversion and no pricing unknown calls at zero.
_AUTOMATION = """
    SELECT w.settings, costs.total, costs.unknown
    FROM public.bots b
    LEFT JOIN public.workspace_bots m ON b.owner_id=m.owner_id AND b.id=m.bot_id
    LEFT JOIN public.workspaces w ON w.owner_id=m.owner_id AND w.id=m.workspace_id
    LEFT JOIN LATERAL (
        SELECT sum(u.cost_estimate) AS total,
               bool_or(u.cost_estimate IS NULL OR u.currency IS DISTINCT FROM 'usd') AS unknown
        FROM public.usage_records u
        WHERE w.settings ? 'budget.daily_cents'
          AND u.owner_id=$1 AND u.owner_kind='user' AND u.ts>=$3 AND u.ts<$4
          AND (u.scope_id=w.scope_id OR starts_with(u.scope_id,w.scope_id || '/')
               OR EXISTS (SELECT 1 FROM public.workspace_bots member
                  WHERE member.owner_id=$1 AND member.workspace_id=w.id AND member.bot_id=u.bot_id))
    ) costs ON true
    WHERE b.owner_id=$1 AND b.id=$2
"""
_LIST = """
    WITH activity AS (
        SELECT bot_id,count(*) FILTER (WHERE status IN ('queued','waiting')) AS pending,
               count(*) FILTER (WHERE status='running') AS running
        FROM public.tasks
        WHERE owner_id=$1 AND status IN ('queued','waiting','running')
        GROUP BY bot_id
    ), enabled AS (
        SELECT bot_id FROM public.triggers
        WHERE owner_id=$1 AND enabled AND deleted_at IS NULL
        UNION ALL
        SELECT bot_id FROM public.bot_reminders WHERE owner_id=$1 AND status='scheduled'
    ), automation AS (
        SELECT bot_id,count(*) AS total FROM enabled GROUP BY bot_id
    )
    SELECT w.id,w.key,w.scope_id,w.title,w.icon,w.idx,w.hidden,w.settings,w.version,
           b.bot_id,b."primary",b.idx AS position,
           coalesce(a.pending,0) AS pending,coalesce(a.running,0) AS running,
           coalesce(t.total,0) AS automations
    FROM public.workspaces w
    LEFT JOIN public.workspace_bots b ON b.owner_id=w.owner_id AND b.workspace_id=w.id
    LEFT JOIN activity a ON a.bot_id=b.bot_id
    LEFT JOIN automation t ON t.bot_id=b.bot_id
    WHERE w.owner_id=$1 AND ($2::uuid IS NULL OR w.id=$2)
    ORDER BY w.idx,w.key,b.idx
"""
_OWNED = "SELECT id,key,scope_id,version FROM public.workspaces WHERE owner_id=$1"
_CREATE = """
    INSERT INTO public.workspaces(owner_kind,owner_id,id,key,scope_id,title,icon,idx,hidden,
        settings,created_at,updated_at)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$10)
"""
_UPDATE = """
    UPDATE public.workspaces SET title=$3,icon=$4,idx=$5,hidden=$6,settings=$7,
        version=version+1,updated_at=$8 WHERE owner_id=$1 AND id=$2
"""
_DELETE = "DELETE FROM public.workspaces WHERE owner_id=$1 AND id=$2"
_BUMP = """
    UPDATE public.workspaces SET version=version+1,updated_at=$3
    WHERE owner_id=$1 AND id=$2
"""
_CLEAR = """
    DELETE FROM public.workspace_bots WHERE owner_id=$1 AND workspace_id=$2
    RETURNING bot_id,added_at
"""
_DEMOTE = """
    WITH demoted AS (
        UPDATE public.workspace_bots SET "primary"=false
        WHERE owner_id=$1 AND bot_id=ANY($2::uuid[]) AND "primary"
        RETURNING workspace_id
    )
    UPDATE public.workspaces SET version=version+1,updated_at=$3
    WHERE owner_id=$1 AND id IN (SELECT workspace_id FROM demoted)
"""
_INSERT_BOTS = """
    INSERT INTO public.workspace_bots(owner_kind,owner_id,workspace_id,bot_id,"primary",idx,added_at)
    SELECT 'user',$1,$2,t.id,t.main,t.idx-1,t.added
    FROM unnest($3::uuid[],$4::boolean[],$5::timestamptz[])
        WITH ORDINALITY AS t(id,main,added,idx)
"""
_APPEND = """
    WITH incoming AS (
        SELECT t.id,t.position FROM unnest($3::uuid[]) WITH ORDINALITY AS t(id,position)
        WHERE NOT EXISTS (
            SELECT 1 FROM public.workspace_bots b WHERE b.owner_id=$1 AND b.bot_id=t.id
        )
    )
    INSERT INTO public.workspace_bots(owner_kind,owner_id,workspace_id,bot_id,"primary",idx,added_at)
    SELECT 'user',$1,$2,id,true,row_number() OVER (ORDER BY position) + (
        SELECT coalesce(max(idx),-1) FROM public.workspace_bots WHERE owner_id=$1 AND workspace_id=$2
    ),$4
    FROM incoming
    RETURNING bot_id
"""


async def _read(conn: Connection, user: UUID, key: UUID | None = None) -> list[Workspace]:
    rows = await conn.fetch(_LIST, user, key)
    spaces: dict[UUID, asyncpg.Record] = {}
    members: dict[UUID, list[WorkspaceBot]] = {}
    for row in rows:
        wid = row["id"]
        spaces[wid] = row
        if row["bot_id"] is not None:
            members.setdefault(wid, []).append(
                WorkspaceBot(
                    row["bot_id"],
                    row["primary"],
                    row["position"],
                    row["pending"],
                    row["running"],
                    row["automations"],
                )
            )
    return [
        Workspace(
            wid,
            row["key"],
            row["scope_id"],
            row["title"],
            row["icon"],
            row["idx"],
            row["hidden"],
            row["settings"],
            row["version"],
            tuple(members.get(wid, [])),
        )
        for wid, row in spaces.items()
    ]


async def _locked(conn: Connection, user: UUID) -> dict[UUID, asyncpg.Record]:
    await conn.fetchval(_LOCK, str(user))
    return {row["id"]: row for row in await conn.fetch(_OWNED, user)}


async def _check(conn: Connection, user: UUID, key: UUID, expected: int) -> asyncpg.Record:
    old = (await _locked(conn, user)).get(key)
    if old is None:
        raise NotFound
    if old["version"] != expected:
        raise VersionConflict
    return old


async def _insert_bots(
    conn: Connection,
    user: UUID,
    key: UUID,
    bots: tuple[WorkspaceBot, ...],
    at: datetime,
    added: dict[UUID, datetime],
) -> None:
    if not bots:
        return
    try:
        await conn.execute(
            _INSERT_BOTS,
            user,
            key,
            [b.bot_id for b in bots],
            [b.primary for b in bots],
            [added.get(b.bot_id, at) for b in bots],
        )
    except asyncpg.ForeignKeyViolationError:
        raise NotFound from None


async def _create(conn: Connection, user: UUID, item: Workspace, at: datetime) -> None:
    validate_workspace(user, item)
    try:
        await conn.execute(
            _CREATE,
            user,
            item.id,
            item.key,
            item.scope_id,
            item.title,
            item.icon,
            item.idx,
            item.hidden,
            item.settings,
            at,
        )
    except asyncpg.ForeignKeyViolationError:
        raise NotFound from None
    except asyncpg.UniqueViolationError:
        raise VersionConflict from None
    await _insert_bots(conn, user, item.id, ordered_bots(item.bots), at, {})


class PostgresWorkspaceStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def keys_for_bot(self, ctx: TenantContext, bot_id: UUID) -> tuple[str, ...] | None:
        async with self._db.tenant_transaction(ctx) as conn:
            keys = await conn.fetchval(_KEYS, ctx.user_id, bot_id)
        return None if keys is None else tuple(keys)

    @tenant_query
    async def settings_for_bot(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        scope_id: str | None = None,
        *,
        work: UnitOfWork | None = None,
    ) -> JsonObject:
        scope = None if scope_id == f"user:{ctx.user_id}" else scope_id
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(_SETTINGS, ctx.user_id, bot_id, scope)
        settings: JsonObject = row["settings"] if row else {}
        return settings

    @tenant_query
    async def automation_allowed(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        at: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            rows = await conn.fetch(_AUTOMATION, ctx.user_id, bot_id, *utc_day(at))
        return bool(rows) and all(
            within_automation_budget(
                r["settings"] or {},
                r["total"] if r["total"] is not None else Decimal(0),
                bool(r["unknown"]),
            )
            for r in rows
        )

    @tenant_query
    async def list_workspaces(self, ctx: TenantContext) -> list[Workspace]:
        async with self._db.tenant_transaction(ctx) as conn:
            return await _read(conn, ctx.user_id)

    @tenant_query
    async def ensure(
        self, ctx: TenantContext, defaults: tuple[Workspace, ...], at: datetime
    ) -> None:
        validate_defaults(defaults)
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await _locked(conn, ctx.user_id)
            if rows:
                return
            for item in defaults:
                await _create(conn, ctx.user_id, item, at)

    @tenant_query
    async def add_new_bots(
        self, ctx: TenantContext, key: str, bot_ids: tuple[UUID, ...], at: datetime
    ) -> None:
        user = ctx.user_id
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await _locked(conn, user)
            wid = next((k for k, v in rows.items() if v["key"] == key), None)
            if wid is None:
                raise NotFound
            try:
                changed = await conn.fetch(_APPEND, user, wid, list(dict.fromkeys(bot_ids)), at)
            except asyncpg.ForeignKeyViolationError:
                raise NotFound from None
            if changed:
                await conn.execute(_BUMP, user, wid, at)

    @tenant_query
    async def create(
        self, ctx: TenantContext, item: Workspace, at: datetime, *, work: UnitOfWork | None = None
    ) -> Workspace:
        if item.key in BUILTINS or item.bots:
            raise InvalidSetting
        user = ctx.user_id
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            rows = await _locked(conn, user)
            if sum(row["key"] not in BUILTINS for row in rows.values()) >= MAX_CUSTOM:
                raise LimitExceeded
            await _create(conn, user, item, at)
            return (await _read(conn, user, item.id))[0]

    @tenant_query
    async def update(self, ctx: TenantContext, item: Workspace, at: datetime) -> Workspace:
        user = ctx.user_id
        async with self._db.tenant_transaction(ctx) as conn:
            old = await _check(conn, user, item.id, item.version)
            validate_workspace(user, item)
            if item.key != old["key"] or item.scope_id != old["scope_id"]:
                raise InvalidSetting
            await conn.execute(
                _UPDATE,
                user,
                item.id,
                item.title,
                item.icon,
                item.idx,
                item.hidden,
                item.settings,
                at,
            )
            return (await _read(conn, user, item.id))[0]

    @tenant_query
    async def replace_bots(
        self,
        ctx: TenantContext,
        workspace_id: UUID,
        if_version: int,
        bots: tuple[WorkspaceBot, ...],
        at: datetime,
    ) -> Workspace:
        user = ctx.user_id
        async with self._db.tenant_transaction(ctx) as conn:
            await _check(conn, user, workspace_id, if_version)
            members = ordered_bots(bots)
            removed = await conn.fetch(_CLEAR, user, workspace_id)
            added = {r["bot_id"]: r["added_at"] for r in removed}
            primary = [b.bot_id for b in members if b.primary]
            if primary:
                await conn.execute(_DEMOTE, user, primary, at)
            await _insert_bots(conn, user, workspace_id, members, at, added)
            await conn.execute(_BUMP, user, workspace_id, at)
            return (await _read(conn, user, workspace_id))[0]

    @tenant_query
    async def delete(self, ctx: TenantContext, workspace_id: UUID, if_version: int) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            old = await _check(conn, ctx.user_id, workspace_id, if_version)
            if old["key"] in BUILTINS:
                raise InvalidSetting
            await conn.execute(_DELETE, ctx.user_id, workspace_id)
