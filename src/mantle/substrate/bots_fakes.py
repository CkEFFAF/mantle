"""In-memory role templates and bots."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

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
from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .protocol import UnitOfWork
from .skills_fakes import InMemorySkillStore
from .skills_protocol import InvalidSkill


def sample_template(template_id: str = "general", version: int = 1) -> RoleTemplate:
    return RoleTemplate(
        id=template_id,
        version=version,
        name=template_id.title(),
        instructions="Help with everyday questions.",
        sidebar=["notes", "tasks"],
        tools=["memory.recall", "records.search"],
        publishes=["note"],
        default_permission_mode={"preset": "ask_for_risky", "rules": []},
        default_capabilities=[],
        model_profiles={},
    )


class InMemoryTemplateStore:
    def __init__(self, templates: list[RoleTemplate] | None = None) -> None:
        self._templates = list(templates or [sample_template()])

    async def templates(self) -> list[RoleTemplate]:
        newest: dict[str, RoleTemplate] = {}
        for template in self._templates:
            if template.id not in newest or newest[template.id].version < template.version:
                newest[template.id] = template
        return sorted(newest.values(), key=lambda t: t.id)

    async def template(
        self, template_id: str, version: int | None = None, *, work: UnitOfWork | None = None
    ) -> RoleTemplate:
        for template in await self.templates() if version is None else self._templates:
            if template.id == template_id and (version is None or template.version == version):
                return template
        raise TemplateNotFound


class InMemoryBotStore:
    def __init__(
        self, events: InMemoryEventLog, *, skills: InMemorySkillStore | None = None
    ) -> None:
        self._skills = skills
        self._events = events
        self._bots: dict[UUID, tuple[UUID, Bot]] = {}

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    async def create(
        self, ctx: TenantContext, draft: BotDraft, now: datetime, *, work: UnitOfWork | None = None
    ) -> Bot:
        if any(owner == ctx.user_id and b.slug == draft.slug for owner, b in self._bots.values()):
            raise BotConflict(reason="slug")
        template = draft.template
        bot = Bot(
            id=draft.id,
            slug=draft.slug,
            name=draft.name,
            avatar_color=draft.avatar_color,
            role=template.role,
            instructions=draft.instructions,
            scope_id=bot_scope(ctx.user_id, draft.slug),
            projects=list(draft.projects),
            publishes=list(template.publishes),
            sidebar=list(template.sidebar),
            permission_mode=dict(template.default_permission_mode),
            notify={},
            model_profiles=dict(draft.model_profiles or template.model_profiles),
            tools=list(template.tools),
            max_concurrent_runs=3,
            night_policy="normal",
            status="active",
            version=1,
            created_at=now,
            updated_at=now,
        )
        async with self._work(ctx, work) as unit:
            await self._events.append(ctx, bot_event(ctx, draft.id, "bot.created"), uow=unit)
            self._bots[draft.id] = (ctx.user_id, bot)
            if self._skills is not None:
                self._skills.bots.add((ctx.user_id, draft.id))
            unit.undo.append(lambda: self._undo(draft.id))
        return bot

    def _undo(self, bot_id: UUID) -> None:
        owner, _ = self._bots.pop(bot_id)
        if self._skills is not None:
            self._skills.bots.discard((owner, bot_id))

    async def list_bots(self, ctx: TenantContext) -> list[Bot]:
        return sorted(
            (bot for owner, bot in self._bots.values() if owner == ctx.user_id),
            key=lambda bot: (bot.name, str(bot.id)),
        )

    async def get(
        self, ctx: TenantContext, bot_id: UUID, *, work: UnitOfWork | None = None
    ) -> Bot | None:
        if work is not None:
            self._events._check_unit(ctx, work)
        found = self._bots.get(bot_id)
        return None if found is None or found[0] != ctx.user_id else found[1]

    async def set_full_trust(
        self, ctx: TenantContext, bot_id: UUID, on: bool, now: datetime
    ) -> Bot:
        return await self._remode(ctx, bot_id, lambda mode: trust_mode(mode, on), now)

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
        async with self._work(ctx, None) as unit:
            current = await self.get(ctx, bot_id, work=unit)
            if current is None:
                raise BotNotFound
            mode = change(current.permission_mode)
            if mode == current.permission_mode:
                return current
            bot = replace(current, permission_mode=mode, updated_at=now)
            await self._events.append(ctx, bot_event(ctx, bot_id, "bot.updated"), uow=unit)
            self._bots[bot_id] = (ctx.user_id, bot)
            return bot

    async def update(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        changes: BotChanges,
        expected_version: int | None,
        now: datetime,
        *,
        clear_home: bool = False,
    ) -> Bot:
        async with self._work(ctx, None) as unit:
            current = await self.get(ctx, bot_id, work=unit)
            if current is None:
                raise BotNotFound
            if expected_version is not None and expected_version != current.version:
                raise BotConflict(current.version)
            bot = replace(
                apply_changes(current, changes), version=current.version + 1, updated_at=now
            )
            if clear_home:
                bot = replace(bot, home_device=None)
            if changes.skills is not None:
                if self._skills is None or expected_version is None:
                    raise InvalidSkill
                await self._skills.set_bindings(ctx, bot_id, changes.skills, now, work=unit)
            event = (
                "bot.paused"
                if changes.status == "paused" and current.status != "paused"
                else "bot.resumed"
                if changes.status == "active" and current.status != "active"
                else "bot.updated"
            )
            await self._events.append(ctx, bot_event(ctx, bot_id, event), uow=unit)
            self._bots[bot_id] = (ctx.user_id, bot)
            return bot
