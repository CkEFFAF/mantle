"""Tenant-owned skills and ordered, transactional Bot grants."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .protocol import UnitOfWork
from .registry import tenant_query
from .skills_protocol import (
    MAX_PINNED,
    InvalidSkill,
    ResolvedSkill,
    Skill,
    SkillBinding,
    SkillConflict,
    SkillNotFound,
    check_bindings,
    check_catalog,
    check_skill,
    resolve_bindings,
)

# A trashed item or an inactive scope immediately removes the link, even for old grants.
_LIVE_ITEMS = """
    FROM public.library_items i JOIN public.scopes sc
        ON sc.owner_id=i.owner_id AND sc.owner_kind=i.owner_kind AND sc.id=i.scope_id
    WHERE i.owner_id=$1 AND i.kind='file' AND i.deleted_at IS NULL AND sc.status='active'
"""
_LOCK_FILES = (
    "SELECT i.id " + _LIVE_ITEMS + " AND i.id=ANY($2::uuid[]) ORDER BY i.id FOR SHARE OF i,sc"
)
_SELECT = (
    "SELECT s.*, ARRAY(SELECT f.item_id FROM public.skill_files f WHERE f.owner_id=$1"
    " AND f.skill_id=s.id AND EXISTS (SELECT 1 "
    + _LIVE_ITEMS
    + " AND i.id=f.item_id) ORDER BY f.position) AS files"
    " FROM public.skills s WHERE s.owner_id=$1"
)
_GET = _SELECT + " AND s.id=$2"
_LOCK = _GET + " FOR SHARE OF s"
_ALL = _SELECT + " ORDER BY s.name,s.id"
_RESOLVE = _SELECT + " AND s.id=ANY($2::uuid[])"
_BOT = "SELECT id FROM public.bots WHERE owner_id=$1 AND id=$2"
_READ_BOT = _BOT + " FOR SHARE"
_LOCK_BOT = _BOT + " FOR NO KEY UPDATE"
_BINDINGS = """
    SELECT skill_id,builtin,pinned FROM public.bot_skills
    WHERE owner_id=$1 AND bot_id=$2 ORDER BY position
"""
_INSERT = """
    INSERT INTO public.skills(owner_kind,owner_id,id,name,description,body,source,version,created_at,updated_at)
    VALUES ('user',$1,$2,$3,$4,$5,$6,1,$7,$7)
"""
_UPDATE = """
    UPDATE public.skills SET name=$3,description=$4,body=$5,version=version+1,updated_at=$6
    WHERE owner_id=$1 AND id=$2
"""
_ADD_FILES = """
    INSERT INTO public.skill_files(owner_kind,owner_id,skill_id,position,item_id)
    SELECT 'user',$1,$2,ordinal-1,item_id FROM unnest($3::uuid[]) WITH ORDINALITY f(item_id,ordinal)
"""
_ADD_BINDINGS = """
    INSERT INTO public.bot_skills(owner_kind,owner_id,bot_id,position,skill_id,builtin,pin_slot,created_at)
    SELECT 'user',$1,$2,ordinal-1,skill_id,builtin,pin_slot,$3
    FROM unnest($4::uuid[],$5::text[],$6::smallint[]) WITH ORDINALITY b(skill_id,builtin,pin_slot,ordinal)
"""
_LOCK_SKILLS = """
    SELECT id FROM public.skills WHERE owner_id=$1 AND id=ANY($2::uuid[]) ORDER BY id FOR SHARE
"""


def _skill(row: asyncpg.Record) -> Skill:
    return Skill(
        row["id"],
        row["name"],
        row["description"],
        row["body"],
        tuple(row["files"]),
        row["source"],
        row["version"],
        row["created_at"],
        row["updated_at"],
    )


async def _editable(conn: Connection, owner: UUID, skill_id: UUID, expected: int) -> asyncpg.Record:
    row = await conn.fetchrow(
        "SELECT version,source,created_at FROM public.skills WHERE owner_id=$1 AND id=$2 FOR UPDATE",
        owner,
        skill_id,
    )
    if row is None:
        raise SkillNotFound
    # A grant holds a SHARE lock until commit. Check usage after acquiring the write lock.
    if row["version"] != expected or await conn.fetchval(
        "SELECT 1 FROM public.bot_skills WHERE owner_id=$1 AND skill_id=$2 LIMIT 1", owner, skill_id
    ):
        raise SkillConflict
    return row


async def _bindings(conn: Connection, owner: UUID, bot: UUID) -> tuple[SkillBinding, ...]:
    if not await conn.fetchval(_READ_BOT, owner, bot):
        raise SkillNotFound
    rows = await conn.fetch(_BINDINGS, owner, bot)
    return tuple(SkillBinding(row["skill_id"], row["builtin"], row["pinned"]) for row in rows)


class PostgresSkillStore:
    def __init__(self, db: Database, builtins: Mapping[str, Skill] | None = None) -> None:
        self._db = db
        self._catalog = check_catalog(builtins)

    @tenant_query
    async def skills(self, ctx: TenantContext) -> list[Skill]:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            return [_skill(row) for row in await conn.fetch(_ALL, ctx.user_id)]

    @tenant_query
    async def get(
        self, ctx: TenantContext, skill_id: UUID, *, work: UnitOfWork | None = None
    ) -> Skill:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(_GET if work is None else _LOCK, ctx.user_id, skill_id)
            if row is None:
                raise SkillNotFound
            return _skill(row)

    @tenant_query
    async def save(
        self, ctx: TenantContext, skill: Skill, now: datetime, *, expected: int | None = None
    ) -> Skill:
        check_skill(skill)
        if skill.id is None:
            raise InvalidSkill
        owner = ctx.user_id
        try:
            async with self._db.unit_of_work(ctx) as unit:
                conn = unit.connection_for(self._db, ctx)
                current = (
                    None if expected is None else await _editable(conn, owner, skill.id, expected)
                )
                if skill.files and len(await conn.fetch(_LOCK_FILES, owner, skill.files)) != len(
                    skill.files
                ):
                    raise SkillNotFound
                if current is None:
                    await conn.execute(
                        _INSERT,
                        owner,
                        skill.id,
                        skill.name,
                        skill.description,
                        skill.body,
                        skill.source,
                        now,
                    )
                    saved = replace(skill, created_at=now, updated_at=now, version=1)
                else:
                    if current["source"] != skill.source:
                        raise InvalidSkill
                    await conn.execute(
                        _UPDATE, owner, skill.id, skill.name, skill.description, skill.body, now
                    )
                    await conn.execute(
                        "DELETE FROM public.skill_files WHERE owner_id=$1 AND skill_id=$2",
                        owner,
                        skill.id,
                    )
                    saved = replace(
                        skill,
                        created_at=current["created_at"],
                        updated_at=now,
                        version=current["version"] + 1,
                    )
                if skill.files:
                    await conn.execute(_ADD_FILES, owner, skill.id, skill.files)
                return saved
        except asyncpg.UniqueViolationError:
            raise SkillConflict from None

    @tenant_query
    async def delete(self, ctx: TenantContext, skill_id: UUID, expected: int) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            await _editable(conn, ctx.user_id, skill_id, expected)
            await conn.execute(
                "DELETE FROM public.skills WHERE owner_id=$1 AND id=$2", ctx.user_id, skill_id
            )

    @tenant_query
    async def bindings(
        self, ctx: TenantContext, bot_id: UUID, *, work: UnitOfWork | None = None
    ) -> tuple[SkillBinding, ...]:
        async with self._db.unit_of_work(ctx, work) as unit:
            return await _bindings(unit.connection_for(self._db, ctx), ctx.user_id, bot_id)

    @tenant_query
    async def set_bindings(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        bindings: tuple[SkillBinding, ...],
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> tuple[SkillBinding, ...]:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            owner = ctx.user_id
            if not await conn.fetchval(_LOCK_BOT, owner, bot_id):
                raise SkillNotFound
            check_bindings(bindings, self._catalog)
            ids = [item.skill_id for item in bindings if item.skill_id is not None]
            if ids and len(await conn.fetch(_LOCK_SKILLS, owner, ids)) != len(ids):
                raise SkillNotFound
            await conn.execute(
                "DELETE FROM public.bot_skills WHERE owner_id=$1 AND bot_id=$2", owner, bot_id
            )
            if bindings:
                slots = iter(range(1, MAX_PINNED + 1))
                await conn.execute(
                    _ADD_BINDINGS,
                    owner,
                    bot_id,
                    now,
                    [item.skill_id for item in bindings],
                    [item.builtin for item in bindings],
                    [next(slots) if item.pinned else None for item in bindings],
                )
            return bindings

    @tenant_query
    async def resolved(
        self, ctx: TenantContext, bot_id: UUID, *, work: UnitOfWork | None = None
    ) -> tuple[ResolvedSkill, ...]:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            bindings = await _bindings(conn, ctx.user_id, bot_id)
            ids = [item.skill_id for item in bindings if item.skill_id is not None]
            rows = await conn.fetch(_RESOLVE, ctx.user_id, ids) if ids else []
            return resolve_bindings(
                bindings, self._catalog, {row["id"]: _skill(row) for row in rows}
            )
