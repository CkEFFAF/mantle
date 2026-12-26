"""PostgreSQL role templates (admin functions) and personal bots."""

import json
from collections.abc import Callable
from dataclasses import fields, replace
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg
from pydantic import TypeAdapter

from mantle.core.executor import to_executor, to_runtime
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .actions import record_action
from .bots_protocol import (
    Bot,
    BotChanges,
    BotConflict,
    BotDraft,
    BotNotFound,
    RoleTemplate,
    TemplateNotFound,
    admin_mode,
    apply_changes,
    bot_event,
    bot_scope,
    trust_mode,
)
from .database import Connection, Database
from .events import PostgresEventLog
from .protocol import UnitOfWork
from .registry import tenant_query
from .skills import PostgresSkillStore
from .skills_protocol import InvalidSkill, SkillBinding, SkillConflict

_TEMPLATES = "SELECT * FROM admin.list_role_templates()"
_TEMPLATE = "SELECT * FROM admin.role_template($1, $2)"
_ROOT = """
    INSERT INTO public.scopes (id, owner_kind, owner_id, kind, created_at, updated_at)
    VALUES ($1, 'user', $2, 'user', $3, $3)
    ON CONFLICT (id) DO NOTHING
"""
_SCOPE = """
    INSERT INTO public.scopes
      (id, owner_kind, owner_id, kind, parent_id, title, created_at, updated_at)
    VALUES ($1, 'user', $2, 'agent', $3, $4, $5, $5)
    ON CONFLICT (id) DO NOTHING
"""
_COLUMNS = """id, slug, name, avatar_color, role, instructions, scope_id, projects, publishes,
      sidebar, permission_mode, notify, model_profiles, tools, max_concurrent_runs,
      night_policy, status, version, created_at, updated_at, home_device, allowed_devices,
      executor, style"""
# Backup rehearsals seed bots in pre-0076 databases too. The returned row
# carries the schema's own execution column and _bot handles either spelling.
_INSERT = """
    INSERT INTO public.bots (
      id, owner_kind, owner_id, slug, name, avatar_color, role, instructions, scope_id,
      projects, publishes, sidebar, permission_mode, model_profiles, tools, created_at,
      updated_at
    ) VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $15)
    ON CONFLICT (owner_id, slug) DO NOTHING
    RETURNING *
"""
_LIST = f"SELECT {_COLUMNS} FROM public.bots ORDER BY name, id"
_GET = f"SELECT {_COLUMNS} FROM public.bots WHERE id = $1"
_GET_FOR_SHARE = f"SELECT {_COLUMNS} FROM public.bots WHERE id = $1 FOR SHARE"
# Load only the references on the settings surface. Ordinary bot reads and
# pre-0077 upgrade rehearsals need neither skill content nor the extra join.
_WITH_BINDINGS = f"""SELECT {_COLUMNS},
    (SELECT jsonb_agg(jsonb_build_object(
        'skill_id', bs.skill_id, 'builtin', bs.builtin, 'pinned', bs.pinned
    ) ORDER BY bs.position)
    FROM public.bot_skills bs
    WHERE bs.owner_id=bots.owner_id AND bs.bot_id=bots.id) AS skills
    FROM public.bots"""
_LIST_BOUND = _WITH_BINDINGS + " ORDER BY name, id"
_GET_BOUND = _WITH_BINDINGS + " WHERE id = $1"
_GET_BOUND_SHARE = _GET_BOUND + " FOR SHARE"
_GET_BOUND_UPDATE = _GET_BOUND + " FOR NO KEY UPDATE"
_BINDINGS = TypeAdapter(tuple[SkillBinding, ...])
_TRUST = "UPDATE public.bots SET permission_mode=$2, updated_at=$3 WHERE id=$1"
_UPDATE = f"""
    UPDATE public.bots SET
      name = $3, avatar_color = $4, instructions = $5, projects = $6, model_profiles = $7,
      permission_mode = $8, notify = $9, max_concurrent_runs = $10, night_policy = $11,
      home_device = $12, allowed_devices = $13, status = $14, executor = $16, tools = $17, style = $18,
      version = version + 1, updated_at = $15
    WHERE id = $1 AND version = $2
    RETURNING {_COLUMNS}
"""


def _json(value: object) -> object:
    return json.loads(value) if isinstance(value, str) else value


def _template(row: asyncpg.Record) -> RoleTemplate:
    return RoleTemplate(
        id=row["id"],
        version=row["version"],
        name=row["name"],
        instructions=row["instructions"],
        sidebar=cast(list[str], _json(row["sidebar"])),
        tools=list(row["tools"]),
        publishes=list(row["publishes"]),
        default_permission_mode=cast(JsonObject, _json(row["default_permission_mode"])),
        default_capabilities=list(row["default_capabilities"]),
        model_profiles=cast(JsonObject, _json(row["model_profiles"])),
    )


def _bot(row: asyncpg.Record) -> Bot:
    # The M2 bot API keeps its list of names after the first M5 layout save.
    sidebar = cast(list[object], _json(row["sidebar"]))
    names = [
        item if isinstance(item, str) else str(item["panel"])
        for item in sidebar
        if isinstance(item, str) or (isinstance(item, dict) and item["config"]["visible"])
    ]
    return Bot(
        id=row["id"],
        slug=row["slug"],
        name=row["name"],
        avatar_color=row["avatar_color"],
        role=row["role"],
        instructions=row["instructions"],
        scope_id=row["scope_id"],
        projects=list(row["projects"]),
        publishes=list(row["publishes"]),
        sidebar=names,
        permission_mode=cast(JsonObject, _json(row["permission_mode"])),
        notify=cast(JsonObject, _json(row["notify"])),
        model_profiles=cast(JsonObject, _json(row["model_profiles"])),
        tools=list(row["tools"]),
        max_concurrent_runs=row["max_concurrent_runs"],
        night_policy=row["night_policy"],
        status=row["status"],
        version=row["version"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        home_device=row["home_device"],
        allowed_devices=list(row["allowed_devices"]),
        skills=_BINDINGS.validate_python(_json(row.get("skills")) or ()),
        runtime=to_runtime(cast(JsonObject, _json(row.get("executor", row.get("runtime"))))),
        style=row.get("style") or "",
    )


class PostgresTemplateStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def templates(self) -> list[RoleTemplate]:
        async with self._database.unscoped_transaction() as conn:
            return [_template(row) for row in await conn.fetch(_TEMPLATES)]

    async def template(
        self, template_id: str, version: int | None = None, *, work: UnitOfWork | None = None
    ) -> RoleTemplate:
        # Role definitions are global. Reuse the caller's tenant transaction when
        # creating a copy so a full pool never waits on a second connection.
        if work is not None:
            async with self._database.unit_of_work(work.tenant, work) as unit:
                conn = unit.connection_for(self._database, work.tenant)
                return await _resolve_role(conn, template_id, version)
        async with self._database.unscoped_transaction() as conn:
            return await _resolve_role(conn, template_id, version)


async def _resolve_role(conn: Connection, template_id: str, version: int | None) -> RoleTemplate:
    if version is None:
        for candidate in await conn.fetch(_TEMPLATES):
            if candidate["id"] == template_id:
                return _template(candidate)
        raise TemplateNotFound
    row = await conn.fetchrow(_TEMPLATE, template_id, version)
    if row is None:
        raise TemplateNotFound
    return _template(row)


class PostgresBotStore:
    def __init__(
        self,
        database: Database,
        events: PostgresEventLog,
        *,
        skills: PostgresSkillStore | None = None,
    ) -> None:
        self._skills = skills
        self._database = database
        self._events = events

    @tenant_query
    async def create(
        self, ctx: TenantContext, draft: BotDraft, now: datetime, *, work: UnitOfWork | None = None
    ) -> Bot:
        root = f"user:{ctx.user_id}"
        scope = bot_scope(ctx.user_id, draft.slug)
        template = draft.template
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            await conn.execute(_ROOT, root, ctx.user_id, now)
            await conn.execute(_SCOPE, scope, ctx.user_id, root, draft.name, now)
            row = await conn.fetchrow(
                _INSERT,
                draft.id,
                ctx.user_id,
                draft.slug,
                draft.name,
                draft.avatar_color,
                template.role,
                draft.instructions,
                scope,
                list(draft.projects),
                template.publishes,
                template.sidebar,
                template.default_permission_mode,
                draft.model_profiles or template.model_profiles,
                template.tools,
                now,
            )
            if row is None:
                raise BotConflict(reason="slug")
            await self._events.append(ctx, bot_event(ctx, draft.id, "bot.created"), uow=unit)
            return _bot(row)

    @tenant_query
    async def list_bots(self, ctx: TenantContext) -> list[Bot]:
        async with self._database.tenant_transaction(ctx) as conn:
            return [_bot(row) for row in await conn.fetch(_LIST_BOUND if self._skills else _LIST)]

    @tenant_query
    async def get(
        self, ctx: TenantContext, bot_id: UUID, *, work: UnitOfWork | None = None
    ) -> Bot | None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            query = _GET if work is None else _GET_FOR_SHARE
            if self._skills:
                query = _GET_BOUND if work is None else _GET_BOUND_SHARE
            row = await conn.fetchrow(query, bot_id)
        return None if row is None else _bot(row)

    @tenant_query
    async def set_full_trust(
        self, ctx: TenantContext, bot_id: UUID, on: bool, now: datetime
    ) -> Bot:
        return await self._remode(ctx, bot_id, lambda mode: trust_mode(mode, on), now)

    @tenant_query
    async def allow_admin(
        self, ctx: TenantContext, bot_id: UUID, device_id: UUID, now: datetime
    ) -> Bot:
        return await self._remode(ctx, bot_id, lambda mode: admin_mode(mode, device_id), now)

    async def _remode(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        change: Callable[[JsonObject], JsonObject],
        now: datetime,
    ) -> Bot:
        async with self._database.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(
                "SELECT * FROM public.bots WHERE id=$1 FOR NO KEY UPDATE", bot_id
            )
            if row is None:
                raise BotNotFound
            current = _bot(row)
            mode = change(current.permission_mode)
            if mode != current.permission_mode:
                await conn.execute(_TRUST, bot_id, mode, now)
                await self._events.append(ctx, bot_event(ctx, bot_id, "bot.updated"), uow=unit)
        found = await self.get(ctx, bot_id)
        if found is None:
            raise BotNotFound
        return found

    @tenant_query
    async def update(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        changes: BotChanges,
        expected_version: int | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        clear_home: bool = False,
        restore_versions: JsonObject | None = None,
    ) -> Bot:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            current_row = await conn.fetchrow(
                _GET_BOUND_UPDATE
                if self._skills
                else "SELECT * FROM public.bots WHERE id=$1 FOR NO KEY UPDATE",
                bot_id,
            )
            if current_row is None:
                raise BotNotFound
            current = _bot(current_row)
            merged = apply_changes(current, changes)
            if clear_home:
                merged = replace(merged, home_device=None)
            row = await conn.fetchrow(
                _UPDATE,
                bot_id,
                current.version if expected_version is None else expected_version,
                merged.name,
                merged.avatar_color,
                merged.instructions,
                merged.projects,
                merged.model_profiles,
                merged.permission_mode,
                merged.notify,
                merged.max_concurrent_runs,
                merged.night_policy,
                merged.home_device,
                merged.allowed_devices,
                merged.status,
                now,
                to_executor(merged.runtime),
                merged.tools,
                merged.style,
            )
            if row is None:
                raise BotConflict(current.version)
            versions: JsonObject = {}
            if changes.skills is not None:
                if self._skills is None or expected_version is None:
                    raise InvalidSkill
                # Bind the inverse to the exact unmounted versions. Restoring an
                # edited skill would feed different instructions to an existing bot.
                previous = {b.skill_id for b in current.skills if b.skill_id is not None}
                requested = {b.skill_id for b in changes.skills if b.skill_id is not None}
                for key in sorted(previous | requested):
                    skill = await self._skills.get(ctx, key, work=unit)
                    if key in previous:
                        versions[str(key)] = skill.version
                    if (
                        key in requested
                        and restore_versions is not None
                        and restore_versions.get(str(key)) != skill.version
                    ):
                        raise SkillConflict
                await self._skills.set_bindings(ctx, bot_id, changes.skills, now, work=unit)
            event = (
                "bot.paused"
                if changes.status == "paused" and current.status != "paused"
                else "bot.resumed"
                if changes.status == "active" and current.status != "active"
                else "bot.updated"
            )
            if self._database.action_ids is not None:
                snapshot = TypeAdapter(Bot).dump_python(current, mode="json")
                inverse: JsonObject = {
                    field.name: snapshot[field.name]
                    for field in fields(BotChanges)
                    if getattr(current, field.name) != getattr(merged, field.name)
                }
                if "skills" in inverse:
                    inverse["skill_versions"] = versions
                if inverse:
                    await record_action(
                        self._database,
                        conn,
                        ctx,
                        "bot.settings",
                        bot_id,
                        current.scope_id,
                        now,
                        before=current.version,
                        after=current.version + 1,
                        inverse=inverse,
                        sensitive=bool(
                            {
                                "permission_mode",
                                "runtime",
                                "home_device",
                                "allowed_devices",
                                "skills",
                                "tools",
                            }
                            & inverse.keys()
                        ),
                    )
            await self._events.append(ctx, bot_event(ctx, bot_id, event), uow=unit)
            return replace(_bot(row), skills=merged.skills)
