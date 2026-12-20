"""Provision the three workspaces for an account: domain scope, hub project, dedicated bots, group chat.

Idempotent: every call only fills in what is missing. A workspace is the domain scope
``user:<id>/domain:<key>``; its hub project ``…/project:hub`` carries the workspace group chat, and a
bot belongs to the workspace when its projects include any project under the domain.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import (
    Bot,
    BotConflict,
    BotDraft,
    BotStore,
    TemplateNotFound,
    TemplateStore,
)
from mantle.substrate.conversations_protocol import (
    Conversation,
    ConversationDraft,
    ConversationStore,
)
from mantle.substrate.scopes_protocol import ScopeStore

from .catalog import WORKSPACES, WorkspaceSpec, research_defaults


@dataclass(frozen=True, slots=True)
class WorkspaceState:
    key: str
    title: str
    scope_id: str
    hub_id: str
    bot_ids: tuple[UUID, ...]
    group_id: UUID | None
    created: tuple[str, ...]


class WorkspaceBootstrap:
    def __init__(
        self,
        scopes: ScopeStore,
        bots: BotStore,
        templates: TemplateStore,
        conversations: ConversationStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
    ) -> None:
        self._scopes, self._bots, self._templates = scopes, bots, templates
        self._conversations, self._ids, self._now = conversations, ids, now

    async def ensure(self, ctx: TenantContext, *, create: bool = True) -> list[WorkspaceState]:
        root = f"user:{ctx.user_id}"
        if create:
            await self._scopes.roots(ctx, self._now())
        bots = await self._bots.list_bots(ctx)
        chats = await self._conversations.list_conversations(
            ctx, limit=200, scope_patterns=(f"{root}/**",)
        )
        return [await self._one(ctx, spec, root, bots, chats, create) for spec in WORKSPACES]

    async def _scope(
        self, ctx: TenantContext, parent: str, kind: str, slug: str, title: str, create: bool
    ) -> str | None:
        scope_id = f"{parent}/{kind}:{slug}"
        if await self._scopes.get(ctx, scope_id) is not None:
            return scope_id
        if not create:
            return None
        made = await self._scopes.create(ctx, parent, kind, slug, title, self._now())  # type: ignore[arg-type]
        return made.id

    async def _one(
        self,
        ctx: TenantContext,
        spec: WorkspaceSpec,
        root: str,
        bots: list[Bot],
        chats: list[Conversation],
        create: bool,
    ) -> WorkspaceState:
        created: list[str] = []
        domain = await self._scope(ctx, root, "domain", spec.key, spec.title, create)
        hub = domain and await self._scope(ctx, domain, "project", "hub", spec.group_title, create)
        if domain is None or hub is None:
            return WorkspaceState(spec.key, spec.title, domain or "", hub or "", (), None, ())
        by_slug = {bot.slug: bot for bot in bots}
        members: list[UUID] = []
        for item in spec.bots:
            bot = by_slug.get(item.slug)
            if bot is None and create:
                try:
                    template = await self._templates.template(item.template)
                except TemplateNotFound:
                    continue
                # Copy the original 0027 seed only for brand-new dedicated bots.
                # Versioned global templates and any configured policy remain untouched.
                if spec.key == "research" and template.default_permission_mode == {
                    "preset": "ask_for_risky",
                    "rules": [],
                }:
                    mode = research_defaults(item.slug, template.role)
                    if mode is not None:
                        template = replace(template, default_permission_mode=mode)
                draft = BotDraft(
                    self._ids(),
                    item.slug,
                    item.name,
                    item.color,
                    template,
                    item.instructions,
                    (hub,),
                )
                try:
                    bot = await self._bots.create(ctx, draft, self._now())
                    created.append(item.slug)
                except BotConflict:
                    bot = next(
                        (b for b in await self._bots.list_bots(ctx) if b.slug == item.slug), None
                    )
            if bot is not None:
                members.append(bot.id)
        # Bots the user moved into this workspace themselves also belong to its group chat.
        for bot in bots:
            if bot.id not in members and any(
                p == domain or p.startswith(domain + "/") for p in bot.projects
            ):
                members.append(bot.id)
        group = next(
            (
                c
                for c in chats
                if c.kind == "project" and c.scope_id == hub and c.archived_at is None
            ),
            None,
        )
        if group is None and create and members:
            group = await self._conversations.create(
                ctx,
                ConversationDraft(self._ids(), "project", hub, spec.group_title, tuple(members)),
                self._now(),
            )
            created.append("group")
        return WorkspaceState(
            spec.key,
            spec.title,
            domain,
            hub,
            tuple(members),
            group.id if group else None,
            tuple(created),
        )
