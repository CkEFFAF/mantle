"""Bots and group chats as a bot sees them: the same stores and rules as the owner's own pages."""

import hashlib
from contextlib import suppress
from uuid import UUID

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.runtime.platform_tools import BotCard, ChatCard, NewBot, PlatformError
from mantle.substrate.bots_protocol import (
    BotChanges,
    BotConflict,
    BotDraft,
    BotNotFound,
    BotStore,
    TemplateNotFound,
    TemplateStore,
)
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import (
    Conversation,
    ConversationChanges,
    ConversationConflict,
    ConversationDraft,
    ConversationNotFound,
    ConversationStore,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.rooms import PostgresRoomStore
from mantle.substrate.rooms_protocol import RoomNotFound, RoomStore, host_of, read_members
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import InvalidSetting, VersionConflict, WorkspaceBot
from mantle.workspaces.manager import WorkspaceManager
from mantle.workspaces.service import WorkspaceBootstrap, WorkspaceState

PALETTE = ("#4f46e5", "#0891b2", "#059669", "#ca8a04", "#dc2626", "#9333ea", "#db2777")


def color_for(slug: str) -> str:
    return PALETTE[hashlib.sha256(slug.encode()).digest()[0] % len(PALETTE)]


class OwnerPlatform:
    def __init__(
        self,
        bots: BotStore,
        templates: TemplateStore,
        conversations: ConversationStore,
        rooms: RoomStore,
        workspaces: WorkspaceManager,
        clock: Clock,
        ids: IdSource,
    ) -> None:
        self._bots, self._templates = bots, templates
        self._conversations, self._rooms = conversations, rooms
        self._workspaces = workspaces
        self._clock, self._ids = clock, ids

    async def _spaces(self, ctx: TenantContext) -> list[WorkspaceState]:
        return await self._workspaces.bootstrap.ensure(ctx, create=False)

    async def _space(self, ctx: TenantContext, key: str | None) -> WorkspaceState | None:
        if key is None:
            return None
        rows = await self._spaces(ctx)
        found = next((s for s in rows if key in (s.key, s.workspace.title)), None)
        if found is None:
            raise PlatformError("Unknown workspace. Use one of: " + ", ".join(s.key for s in rows))
        return found

    async def bots(self, ctx: TenantContext) -> list[BotCard]:
        spaces = await self._spaces(ctx)
        return [
            BotCard(
                bot.id,
                bot.name,
                bot.status,
                " ".join(bot.instructions.split())[:160],
                tuple(s.key for s in spaces if bot.id in s.bot_ids),
            )
            for bot in await self._bots.list_bots(ctx)
        ]

    async def _card(self, ctx: TenantContext, bot: UUID) -> BotCard:
        return next(b for b in await self.bots(ctx) if b.id == bot)

    async def create_bot(self, ctx: TenantContext, new: NewBot) -> BotCard:
        try:
            template = await self._templates.template(new.role)
        except TemplateNotFound:
            known = ", ".join(t.id for t in await self._templates.templates())
            raise PlatformError("Unknown role. Use one of: " + known) from None
        space = await self._space(ctx, new.workspace)
        if any(b.name == new.name for b in await self._bots.list_bots(ctx)):
            raise PlatformError("A bot with this name already exists. Pick another name.")
        key, now = self._ids(), self._clock.now()
        slug = "bot-" + key.hex[-12:]
        draft = BotDraft(
            key,
            slug,
            new.name,
            color_for(slug),
            template,
            new.instructions,
            (space.hub_id,) if space and space.hub_id else (),
        )
        bot = await self._bots.create(ctx, draft, now)
        if new.style:
            await self._bots.update(ctx, bot.id, BotChanges(style=new.style), bot.version, now)
        if space is not None:
            row = space.workspace
            members = (*row.bots, WorkspaceBot(bot.id, True, len(row.bots)))
            try:
                await self._workspaces.members(ctx, row.id, row.version, members)
            except VersionConflict:
                raise PlatformError(
                    f"Bot {bot.id} exists but could not join the workspace. Ask the user to add it."
                ) from None
        return await self._card(ctx, bot.id)

    async def update_bot(
        self,
        ctx: TenantContext,
        bot: UUID,
        name: str | None,
        instructions: str | None,
        style: str | None,
    ) -> BotCard:
        if name is None and instructions is None and style is None:
            raise PlatformError("Say what to change: name, instructions or style.")
        changes = BotChanges(name=name, instructions=instructions, style=style)
        try:
            current = await self._bots.get(ctx, bot)
            if current is None:
                raise BotNotFound
            await self._bots.update(ctx, bot, changes, current.version, self._clock.now())
        except (BotNotFound, BotConflict):
            raise PlatformError("The bot changed or is gone. Look again with bots.list.") from None
        return await self._card(ctx, bot)

    def _chat(
        self, chat: Conversation, names: dict[UUID, str], spaces: list[WorkspaceState]
    ) -> ChatCard:
        return ChatCard(
            chat.id,
            chat.title or "",
            tuple(names[b] for b in chat.bot_ids if b in names),
            max(1, sum(m.left_at is None for m in read_members(chat.members))),
            next((s.key for s in spaces if s.hub_id == chat.scope_id), None),
        )

    async def chats(self, ctx: TenantContext) -> list[ChatCard]:
        spaces = await self._spaces(ctx)
        names = {b.id: b.name for b in await self._bots.list_bots(ctx)}
        own = {s.group_id for s in spaces}
        rows = await self._conversations.list_conversations(ctx, limit=200)
        return [
            self._chat(c, names, spaces)
            for c in rows
            if c.archived_at is None and (c.kind == "group" or c.id in own)
        ]

    async def create_chat(
        self, ctx: TenantContext, title: str, bots: tuple[UUID, ...], workspace: str | None
    ) -> ChatCard:
        space = await self._space(ctx, workspace)
        scope = space.hub_id if space and space.hub_id else f"user:{ctx.user_id}"
        draft = ConversationDraft(self._ids(), "group", scope, title, bots)
        try:
            made = await self._conversations.create(ctx, draft, self._clock.now())
        except ConversationNotFound:
            raise PlatformError("A bot or workspace is gone. Look again with bots.list.") from None
        return await self._chat_card(ctx, made.id)

    async def update_chat(
        self,
        ctx: TenantContext,
        chat: UUID,
        title: str | None,
        add: tuple[UUID, ...],
        remove: tuple[UUID, ...],
    ) -> ChatCard:
        for space in await self._spaces(ctx):
            if space.group_id == chat and (add or remove):
                # The workspace's own group follows its roster, so change the roster.
                row = space.workspace
                kept = [b for b in row.bots if b.bot_id not in remove]
                there = {b.bot_id for b in kept}
                kept += [WorkspaceBot(b) for b in add if b not in there]
                members = tuple(WorkspaceBot(b.bot_id, b.primary, i) for i, b in enumerate(kept))
                try:
                    await self._workspaces.members(ctx, row.id, row.version, members)
                except VersionConflict:
                    raise PlatformError("The workspace just changed. Try again.") from None
                add = remove = ()
        if title is not None or add or remove:
            try:
                current = await self._conversations.get(ctx, chat)
                if current is None:
                    raise ConversationNotFound
                host = host_of(read_members(current.members))
                if title is not None and host is not None and host.user_id != ctx.user_id:
                    raise PlatformError("Only the person who opened this chat can rename it.")
                bots = [b for b in current.bot_ids if b not in remove]
                bots += [b for b in add if b not in bots]
                changes = ConversationChanges(title, tuple(bots) if add or remove else None)
                await self._conversations.update(
                    ctx, chat, changes, current.version, self._clock.now()
                )
            except (ConversationConflict, ConversationNotFound):
                raise PlatformError("The chat just changed. Look again with chats.list.") from None
        # Other people in a shared chat see the same name and bots.
        with suppress(RoomNotFound):
            await self._rooms.publish(ctx, chat, self._clock.now())
        return await self._chat_card(ctx, chat)

    async def _chat_card(self, ctx: TenantContext, chat: UUID) -> ChatCard:
        return next(c for c in await self.chats(ctx) if c.id == chat)


def owner_platform(
    database: Database,
    events: PostgresEventLog,
    clock: Clock,
    ids: IdSource,
    bots: BotStore,
    templates: TemplateStore,
) -> OwnerPlatform:
    scopes = PostgresScopeStore(database, events)
    conversations = PostgresConversationStore(database, events)
    store = PostgresWorkspaceStore(database)
    spaces = WorkspaceBootstrap(scopes, bots, templates, conversations, ids, clock.now, store)

    async def no_settings(ctx: TenantContext, patch: JsonObject) -> JsonObject:
        raise InvalidSetting

    manager = WorkspaceManager(
        store, scopes, spaces, clock, ids, database.unit_of_work, no_settings
    )
    rooms = PostgresRoomStore(database, events, lambda user: background_principal(user).tenant())
    return OwnerPlatform(bots, templates, conversations, rooms, manager, clock, ids)
