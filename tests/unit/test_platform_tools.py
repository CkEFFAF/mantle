"""Bots that look after the owner's bots and chats, on the in-memory stores."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.gateway.platform import OwnerPlatform
from mantle.runtime.platform_tools import PLATFORM_TOOLS, build_platform_tools
from mantle.runtime.tools import ALWAYS_AVAILABLE, ToolContext, ToolError, check_arguments
from mantle.substrate.bots_fakes import InMemoryBotStore, InMemoryTemplateStore, sample_template
from mantle.substrate.bots_protocol import Bot, BotDraft
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.protocol import Owner, UnitOfWork
from mantle.substrate.rooms_fakes import InMemoryRoomStore
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import Scope
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.workspaces.manager import WorkspaceManager
from mantle.workspaces.service import WorkspaceBootstrap

AT = datetime(2026, 12, 22, tzinfo=UTC)
ME, STRANGER = TenantContext(UUID(int=6301)), TenantContext(UUID(int=6302))
ROOT = f"user:{ME.user_id}"


class _Bots(InMemoryBotStore):
    """New bots also become known to the workspace store, as the database does by key."""

    known: set[tuple[UUID, UUID]]

    async def create(
        self,
        ctx: TenantContext,
        draft: BotDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Bot:
        made = await super().create(ctx, draft, now, work=work)
        self.known.add((ctx.user_id, draft.id))
        return made


class World:
    def __init__(self) -> None:
        clock = FakeClock(AT)
        events = InMemoryEventLog(clock)
        count = iter(range(1, 100000))

        def ids() -> UUID:
            return UUID(int=0x6300_0000 + next(count))

        self.clock, self.ids = clock, ids
        self.bots = _Bots(events)
        self.store = FakeWorkspaceStore(events=events)
        self.bots.known = self.store.bots
        roots = [
            Scope(
                f"user:{c.user_id}", Owner.user(c.user_id), "user", None, None, "active", {}, AT, AT
            )
            for c in (ME, STRANGER)
        ]
        scopes = InMemoryScopeStore(events, seed=roots)
        self.chats = InMemoryConversationStore(
            events,
            lambda ctx, bot: (ctx.user_id, bot) in self.store.bots,
            lambda ctx, scope: scope.startswith(f"user:{ctx.user_id}"),
        )
        templates = InMemoryTemplateStore([sample_template(i) for i in ("general", "research")])
        rooms = InMemoryRoomStore(
            self.chats, self.bots, {ME.user_id: "alice"}, lambda user: TenantContext(user)
        )

        async def settings(ctx: TenantContext, patch: Any) -> Any:
            return patch

        self.boot = WorkspaceBootstrap(
            scopes, self.bots, templates, self.chats, ids, clock.now, self.store
        )
        manager = WorkspaceManager(
            self.store,
            scopes,
            self.boot,
            clock,
            ids,
            cast(Any, None),
            settings,
        )
        platform = OwnerPlatform(self.bots, templates, self.chats, rooms, manager, clock, ids)
        self.tools = {tool.name: tool for tool in build_platform_tools(platform)}

    async def add(self, name: str, ctx: TenantContext = ME) -> UUID:
        key = self.ids()
        draft = BotDraft(key, "b" + key.hex[-8:], name, "#ffffff", sample_template(), "负责" + name)
        await self.bots.create(ctx, draft, AT)
        return key

    async def use(self, name: str, ctx: TenantContext = ME, /, **args: Any) -> str:
        tool = self.tools[name]
        bot, task, run = (SimpleNamespace(id=UUID(int=n), scope_id="x") for n in (1, 2, 3))
        call = ToolContext(ctx, cast(Any, bot), cast(Any, task), cast(Any, run))
        assert check_arguments(tool.parameters, args) is None
        return (await tool.handler(call, args)).content


async def test_every_platform_tool_is_offered_and_making_bots_asks_first() -> None:
    world = World()
    assert set(world.tools) == PLATFORM_TOOLS <= ALWAYS_AVAILABLE
    classes = {name: tool.action_class for name, tool in world.tools.items()}
    assert classes["bots.create"] == classes["bots.update"] == "agent"
    assert classes["chats.create"] == classes["chats.update"] == "record.write"
    assert classes["bots.list"] == classes["chats.list"] == "read"


async def test_a_group_chat_from_names() -> None:
    world = World()
    await world.add("研究伙伴")
    await world.add("实验员")
    await world.add("别人的 Bot", STRANGER)
    assert "研究伙伴" in (listed := await world.use("bots.list")) and "别人的" not in listed
    made = await world.use("chats.create", title="论文讨论", bots=["@研究伙伴"])
    assert made.startswith("Created.") and "论文讨论" in made and "bots: 研究伙伴" in made
    changed = await world.use("chats.update", chat="论文讨论", title="投稿", add_bots=["实验员"])
    assert "投稿" in changed and "研究伙伴、实验员" in changed
    changed = await world.use("chats.update", chat="投稿", remove_bots=["研究伙伴"])
    assert "bots: 实验员" in changed
    assert await world.use("chats.list", STRANGER) == "The user has no group chats."
    for args, words in (
        ({"chat": "没有这个群", "title": "x"}, "existing group chat"),
        ({"chat": "投稿"}, "what to change"),
        ({"chat": "投稿", "add_bots": ["别人的 Bot"]}, "No bot is"),
    ):
        with pytest.raises(ToolError, match=words):
            await world.use("chats.update", **args)
    with pytest.raises(ToolError, match="Unknown workspace"):
        await world.use("chats.create", title="x", workspace="nowhere")


async def test_a_bot_that_makes_and_changes_bots() -> None:
    world = World()
    made = await world.use(
        "bots.create", name="审稿人", role="research", instructions="投稿前审阅", style="直说"
    )
    assert "审稿人" in made
    (bot,) = await world.bots.list_bots(ME)
    assert (bot.role, bot.style, bot.instructions) == ("research@1", "直说", "投稿前审阅")
    assert bot.permission_mode == sample_template("research").default_permission_mode
    with pytest.raises(ToolError, match="already exists"):
        await world.use("bots.create", name="审稿人", role="general", instructions="x")
    with pytest.raises(ToolError, match="Unknown role. Use one of: general, research"):
        await world.use("bots.create", name="新", role="root", instructions="x")
    await world.use("bots.update", bot="审稿人", instructions="只看实验部分")
    (bot,) = await world.bots.list_bots(ME)
    assert bot.instructions == "只看实验部分" and bot.name == "审稿人"
    with pytest.raises(ToolError, match="what to change"):
        await world.use("bots.update", bot="审稿人")
