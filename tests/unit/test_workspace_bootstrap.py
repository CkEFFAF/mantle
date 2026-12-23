from datetime import UTC, datetime
from uuid import UUID

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_fakes import InMemoryBotStore, InMemoryTemplateStore, sample_template
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.workspaces.catalog import WORKSPACES
from mantle.workspaces.service import WorkspaceBootstrap

START = datetime(2026, 12, 19, 8, tzinfo=UTC)
ALICE = TenantContext(UUID(int=7001))
BOB = TenantContext(UUID(int=7002))
TEMPLATES = ["research", "library", "lab", "coding", "general", "writing", "schedule", "ops"]


def world() -> tuple[WorkspaceBootstrap, InMemoryBotStore, InMemoryConversationStore]:
    events = InMemoryEventLog(FakeClock(START))
    scopes = InMemoryScopeStore(events)
    bots = InMemoryBotStore(events)
    conversations = InMemoryConversationStore(
        events,
        lambda ctx, bot: True,
        lambda ctx, scope: scope.startswith(f"user:{ctx.user_id}"),
    )
    counter = iter(range(1, 100_000))

    def ids() -> UUID:
        return UUID(int=0x01900000_0000_7000_8000_000000000000 + next(counter))

    service = WorkspaceBootstrap(
        scopes,
        bots,
        InMemoryTemplateStore([sample_template(t) for t in TEMPLATES]),
        conversations,
        ids,
        lambda: START,
    )
    return service, bots, conversations


async def test_bootstrap_provisions_three_workspaces_with_dedicated_bots_and_group_chats() -> None:
    service, bots, conversations = world()
    states = await service.ensure(ALICE)
    assert [s.key for s in states] == ["research", "learning", "daily"]
    for spec, state in zip(WORKSPACES, states, strict=True):
        assert state.scope_id == f"user:{ALICE.user_id}/domain:{spec.key}"
        assert state.hub_id == state.scope_id + "/project:hub"
        assert len(state.bot_ids) == len(spec.bots)
        assert state.group_id is not None
        assert "group" in state.created
    made = await bots.list_bots(ALICE)
    assert sorted(b.slug for b in made) == sorted(b.slug for spec in WORKSPACES for b in spec.bots)
    assert all(len(b.projects) == 1 and b.projects[0].endswith("/project:hub") for b in made)
    chats = await conversations.list_conversations(ALICE, limit=50)
    assert sorted(c.title or "" for c in chats) == sorted(spec.group_title for spec in WORKSPACES)


async def test_bootstrap_is_idempotent_and_keeps_user_changes() -> None:
    service, bots, conversations = world()
    first = await service.ensure(ALICE)
    partner = next(b for b in await bots.list_bots(ALICE) if b.slug == "research-partner")
    await bots.update(ALICE, partner.id, BotChanges(name="我的研究搭档"), None, START)
    second = await service.ensure(ALICE)
    assert all(not s.created for s in second)
    assert [s.group_id for s in second] == [s.group_id for s in first]
    assert any(b.name == "我的研究搭档" for b in await bots.list_bots(ALICE))
    assert len(await conversations.list_conversations(ALICE, limit=50)) == 3


async def test_listing_without_create_changes_nothing_and_accounts_stay_apart() -> None:
    service, bots, conversations = world()
    await service.ensure(ALICE)
    states = await service.ensure(BOB, create=False)
    assert all(s.bot_ids == () and s.group_id is None and s.hub_id == "" for s in states)
    assert await bots.list_bots(BOB) == []
    assert await conversations.list_conversations(BOB, limit=50) == []
