"""Provision the three workspaces for an account: domain scope, hub project, dedicated bots, group chat.

The provisioner only seeds dedicated bots, never reconciles saved workspace memberships.
Membership changes must not disclose an existing group's history to new participants.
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
    ConversationChanges,
    ConversationConflict,
    ConversationDraft,
    ConversationStore,
)
from mantle.substrate.scopes_protocol import ChildKind, ScopeExists, ScopeStore
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceBot, WorkspaceStore

from .catalog import WORKSPACES, WorkspaceSpec, research_defaults


@dataclass(frozen=True, slots=True)
class WorkspaceState:
    workspace: Workspace
    hub_id: str
    group_id: UUID | None
    created: tuple[str, ...]

    @property
    def key(self) -> str:
        return self.workspace.key

    @property
    def scope_id(self) -> str:
        return self.workspace.scope_id

    @property
    def bot_ids(self) -> tuple[UUID, ...]:
        return tuple(b.bot_id for b in self.workspace.bots)


def _backfill(ctx: TenantContext, bots: list[Bot]) -> dict[str, tuple[WorkspaceBot, ...]]:
    """Keep actual domain memberships before falling back to templates for legacy bots."""
    groups: dict[str, list[WorkspaceBot]] = {spec.key: [] for spec in WORKSPACES}
    slots = {item.slug: spec.key for spec in WORKSPACES for item in spec.bots}
    for bot in bots:
        keys = []
        for key in groups:
            path = f"user:{ctx.user_id}/domain:{key}"
            if any(p == path or p.startswith(path + "/") for p in bot.projects):
                keys.append(key)
        role = bot.role.split("@", 1)[0]
        if not keys:
            if bot.slug in slots:
                keys = [slots[bot.slug]]
            elif role in {"lab", "experiment_runner", "research", "writing", "code", "coding"}:
                keys = ["research"]
            elif role in {
                "learning",
                "study",
                "teacher",
                "tutor",
                "study-coach",
                "textbook-writer",
                "visual-maker",
                "reviewer",
            }:
                keys = ["learning"]
            else:
                keys = ["daily"]
        for key in keys:
            groups[key].append(WorkspaceBot(bot.id, key == keys[0], len(groups[key])))
    return {k: tuple(v) for k, v in groups.items()}


class WorkspaceBootstrap:
    def __init__(
        self,
        scopes: ScopeStore,
        bots: BotStore,
        templates: TemplateStore,
        conversations: ConversationStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
        store: WorkspaceStore | None = None,
    ) -> None:
        self._store = store
        self._scopes, self._bots, self._templates = scopes, bots, templates
        self._conversations, self._ids, self._now = conversations, ids, now

    async def ensure(self, ctx: TenantContext, *, create: bool = True) -> list[WorkspaceState]:
        root = f"user:{ctx.user_id}"
        rows = await self._store.list_workspaces(ctx) if self._store else []
        created: dict[str, tuple[str, ...]] = {}
        if not rows or create:
            if create or self._store:
                await self._scopes.roots(ctx, self._now())
            by_slug = {b.slug: b for b in await self._bots.list_bots(ctx)}
            for spec in WORKSPACES:
                domain = await self._scope(
                    ctx, root, "domain", spec.key, spec.title, create or self._store is not None
                )
                if not create or not domain:
                    continue
                hub = await self._scope(ctx, domain, "project", "hub", spec.group_title, True)
                if hub:
                    new = await self.seed_bots(ctx, spec, hub, by_slug)
                    created[spec.key] = tuple(b.slug for b in new)
            if not rows:
                members = _backfill(ctx, list(by_slug.values()))
                rows = [
                    Workspace(
                        self._ids(),
                        spec.key,
                        f"{root}/domain:{spec.key}",
                        spec.title,
                        spec.key,
                        idx,
                        False,
                        {},
                        1,
                        members[spec.key],
                    )
                    for idx, spec in enumerate(WORKSPACES)
                ]
                if self._store:
                    await self._store.ensure(ctx, tuple(rows), self._now())
            if self._store:
                # A concurrent read may have seeded the defaults while bots were being
                # created. Only append IDs created in this call, never old memberships.
                for key, slugs in created.items():
                    if slugs:
                        await self._store.add_new_bots(
                            ctx, key, tuple(by_slug[slug].id for slug in slugs), self._now()
                        )
                rows = await self._store.list_workspaces(ctx)
        return [
            await self.state(ctx, row, create=create, created=created.get(row.key, ()))
            for row in rows
        ]

    async def state(
        self,
        ctx: TenantContext,
        row: Workspace,
        *,
        create: bool = False,
        created: tuple[str, ...] = (),
    ) -> WorkspaceState:
        title = next((s.group_title for s in WORKSPACES if s.key == row.key), row.title + "群聊")
        hub = await self._scope(ctx, row.scope_id, "project", "hub", title, create)
        members = tuple(b.bot_id for b in row.bots)
        if not hub or not members:
            return WorkspaceState(row, hub or "", None, created)
        # One group per workspace. Its history stays when the bots change.
        chats = await self._conversations.list_conversations(ctx, limit=200, scope_patterns=(hub,))
        groups = [
            c for c in chats if c.kind == "project" and c.scope_id == hub and not c.archived_at
        ]
        if groups:  # Accounts from before this rule have several: prefer the matching one.
            chat = next((c for c in groups if set(c.bot_ids) == set(members)), groups[0])
            return WorkspaceState(row, hub, chat.id, created)
        if not create:
            return WorkspaceState(row, hub, None, created)
        group = await self._conversations.create(
            ctx, ConversationDraft(self._ids(), "project", hub, title, members), self._now()
        )
        return WorkspaceState(row, hub, group.id, (*created, "group"))

    async def move_bots(
        self, ctx: TenantContext, group_id: UUID, before: set[UUID], after: tuple[UUID, ...]
    ) -> None:
        """Bring added bots into the workspace's group and take removed ones out.

        Bots somebody added to the group by hand stay.
        """
        for attempt in range(3):
            chat = await self._conversations.get(ctx, group_id)
            if chat is None:
                return
            kept = [b for b in chat.bot_ids if b in after or b not in before]
            bots = (*kept, *(b for b in after if b not in kept))
            if list(bots) == chat.bot_ids:
                return
            try:
                await self._conversations.update(
                    ctx, group_id, ConversationChanges(bot_ids=bots), chat.version, self._now()
                )
                return
            except ConversationConflict:
                if attempt == 2:
                    raise

    async def _scope(
        self, ctx: TenantContext, parent: str, kind: ChildKind, slug: str, title: str, create: bool
    ) -> str | None:
        scope_id = f"{parent}/{kind}:{slug}"
        if await self._scopes.get(ctx, scope_id) is not None:
            return scope_id
        if not create:
            return None
        try:
            made = await self._scopes.create(ctx, parent, kind, slug, title, self._now())
        except ScopeExists:
            if await self._scopes.get(ctx, scope_id) is None:
                raise
            return scope_id
        return made.id

    async def seed_bots(
        self, ctx: TenantContext, spec: WorkspaceSpec, hub: str, by_slug: dict[str, Bot]
    ) -> list[Bot]:
        """Return only bots created by this call. Never reassign an existing bot."""
        created: list[Bot] = []
        for item in spec.bots:
            bot = by_slug.get(item.slug)
            if bot is None:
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
                    created.append(bot)
                except BotConflict:
                    bot = next(
                        (b for b in await self._bots.list_bots(ctx) if b.slug == item.slug), None
                    )
            if bot is not None:
                by_slug[bot.slug] = bot
        return created
