"""In-memory Bot connector contracts and grant identity fencing."""

import asyncio
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bot_connectors_fakes import InMemoryBotConnectorStore
from mantle.substrate.bot_connectors_protocol import (
    BotConnectorConflict,
    BotConnectorNotFound,
    InvalidBotConnector,
)
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.connectors_fakes import InMemoryConnectorStore
from mantle.substrate.connectors_protocol import (
    ConnectorDraft,
    ConnectorPatch,
    ConnectorTool,
    ToolPolicy,
)
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import Event, EventDraft
from mantle.substrate.protocol import UnitOfWork

OWNER = TenantContext(UUID(int=94_001))
STRANGER = TenantContext(UUID(int=94_002), group_ids=(OWNER.user_id,))
BOT = UUID(int=94_003)
CONNECTOR = UUID(int=94_004)
FIRST = UUID(int=94_005)
SECOND = UUID(int=94_006)
THIRD = UUID(int=94_007)


class EventWriteFailed(RuntimeError):
    pass


class ControllableEventLog(InMemoryEventLog):
    fail = False

    async def append(
        self, ctx: TenantContext | None, event: EventDraft, *, uow: UnitOfWork | None = None
    ) -> Event:
        result = await super().append(ctx, event, uow=uow)
        if self.fail and event.type == "bot.connector.changed":
            raise EventWriteFailed
        return result


type Stores = tuple[InMemoryBotConnectorStore, InMemoryConnectorStore, ControllableEventLog]


@pytest.fixture
async def stores() -> Stores:
    clock = FakeClock()
    events = ControllableEventLog(clock)
    bots = InMemoryBotStore(events)
    connectors = InMemoryConnectorStore()
    await bots.create(
        OWNER, BotDraft(BOT, "assistant", "Assistant", "#123456", sample_template()), clock.now()
    )
    tools = tuple(
        ConnectorTool(name=name, description=name, input_schema_hash="a" * 64)
        for name in ("lookup", "search", "send")
    )
    await connectors.create(
        OWNER,
        ConnectorDraft(CONNECTOR, "Test", "https://mcp.example.test", "none", None, (), tools),
        clock.now(),
    )
    await connectors.update(
        OWNER,
        CONNECTOR,
        ConnectorPatch(
            tool_policy={
                name: ToolPolicy(enabled=True, action_class="read") for name in ("lookup", "search")
            }
        ),
        clock.now(),
        if_version=1,
    )
    return InMemoryBotConnectorStore(bots, connectors, events), connectors, events


async def test_connector_binding_requires_owned_bot_and_connector(
    stores: Stores,
) -> None:
    grants, connectors, _ = stores
    await connectors.create(
        STRANGER,
        ConnectorDraft(THIRD, "Foreign", "https://mcp.example.test", "none", None, (), ()),
        FakeClock().now(),
    )
    own = await grants.put(
        OWNER, BOT, CONNECTOR, grant_id=FIRST, tools=(), connector_version=2, if_grant_id=None
    )
    assert own.tools == ()
    assert await grants.get(OWNER, BOT, CONNECTOR) == own
    assert await grants.list(OWNER, BOT) == [own]
    assert not await grants.list(STRANGER, BOT)
    assert await grants.get(STRANGER, BOT, CONNECTOR) is None
    with pytest.raises(BotConnectorNotFound):
        await grants.put(
            STRANGER,
            BOT,
            CONNECTOR,
            grant_id=SECOND,
            tools=(),
            connector_version=2,
            if_grant_id=FIRST,
        )
    with pytest.raises(BotConnectorNotFound):
        await grants.put(
            OWNER, BOT, THIRD, grant_id=SECOND, tools=(), connector_version=1, if_grant_id=None
        )
    with pytest.raises(BotConnectorNotFound):
        await grants.delete(STRANGER, BOT, CONNECTOR, if_grant_id=FIRST)
    assert await grants.list(OWNER, BOT) == [own]
    await connectors.delete(OWNER, CONNECTOR, if_version=2)
    assert not await grants.list(OWNER, BOT)
    assert await grants.get(OWNER, BOT, CONNECTOR) is None


@pytest.mark.parametrize("tools", [("lookup", "lookup"), ("send",), ("unknown",), ("bad name",)])
async def test_invalid_or_disabled_tools_do_not_create_a_binding(
    stores: Stores,
    tools: tuple[str, ...],
) -> None:
    grants, _, _ = stores
    with pytest.raises(InvalidBotConnector):
        await grants.put(
            OWNER,
            BOT,
            CONNECTOR,
            grant_id=FIRST,
            tools=tools,
            connector_version=2,
            if_grant_id=None,
        )
    assert not await grants.list(OWNER, BOT)


async def test_grant_cas_fences_competing_and_recreated_grants(
    stores: Stores,
) -> None:
    grants, connectors, _ = stores
    await grants.put(
        OWNER,
        BOT,
        CONNECTOR,
        grant_id=FIRST,
        tools=("search", "lookup"),
        connector_version=2,
        if_grant_id=None,
    )
    grant = await grants.get(OWNER, BOT, CONNECTOR)
    assert grant is not None and grant.tools == ("lookup", "search")
    for stale, new in ((None, SECOND), (FIRST, FIRST)):
        with pytest.raises(BotConnectorConflict):
            await grants.put(
                OWNER,
                BOT,
                CONNECTOR,
                grant_id=new,
                tools=(),
                connector_version=2,
                if_grant_id=stale,
            )
    assert await grants.get(OWNER, BOT, CONNECTOR) == grant
    outcomes = await asyncio.gather(
        *(
            grants.put(
                OWNER,
                BOT,
                CONNECTOR,
                grant_id=new,
                tools=("lookup",),
                connector_version=2,
                if_grant_id=FIRST,
            )
            for new in (SECOND, THIRD)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, BotConnectorConflict) for outcome in outcomes) == 1
    winner = await grants.get(OWNER, BOT, CONNECTOR)
    assert winner is not None and winner.grant_id in {SECOND, THIRD}
    await grants.delete(OWNER, BOT, CONNECTOR, if_grant_id=winner.grant_id)
    replacement = await grants.put(
        OWNER,
        BOT,
        CONNECTOR,
        grant_id=UUID(int=94_008),
        tools=("lookup",),
        connector_version=2,
        if_grant_id=None,
    )
    with pytest.raises(BotConnectorConflict):
        await grants.delete(OWNER, BOT, CONNECTOR, if_grant_id=winner.grant_id)
    await connectors.update(
        OWNER,
        CONNECTOR,
        ConnectorPatch(tool_policy={"lookup": ToolPolicy()}),
        FakeClock().now(),
        if_version=2,
    )
    with pytest.raises(BotConnectorConflict):
        await grants.put(
            OWNER,
            BOT,
            CONNECTOR,
            grant_id=UUID(int=94_009),
            tools=("search",),
            connector_version=2,
            if_grant_id=replacement.grant_id,
        )
    with pytest.raises(InvalidBotConnector):
        await grants.put(
            OWNER,
            BOT,
            CONNECTOR,
            grant_id=UUID(int=94_009),
            tools=("lookup",),
            connector_version=3,
            if_grant_id=replacement.grant_id,
        )
    assert await grants.get(OWNER, BOT, CONNECTOR) == replacement


async def test_audit_is_metadata_only_and_failures_leave_the_grant_unchanged(
    stores: Stores,
) -> None:
    grants, _, events = stores
    kind = {"bot.connector.changed"}
    events.fail = True
    with pytest.raises(EventWriteFailed):
        await grants.put(
            OWNER,
            BOT,
            CONNECTOR,
            grant_id=FIRST,
            tools=("lookup",),
            connector_version=2,
            if_grant_id=None,
        )
    assert await grants.get(OWNER, BOT, CONNECTOR) is None
    assert not await events.list(OWNER, types=kind)
    events.fail = False
    original = await grants.put(
        OWNER,
        BOT,
        CONNECTOR,
        grant_id=FIRST,
        tools=("lookup",),
        connector_version=2,
        if_grant_id=None,
    )
    events.fail = True
    with pytest.raises(EventWriteFailed):
        await grants.put(
            OWNER,
            BOT,
            CONNECTOR,
            grant_id=SECOND,
            tools=("search",),
            connector_version=2,
            if_grant_id=FIRST,
        )
    with pytest.raises(EventWriteFailed):
        await grants.delete(OWNER, BOT, CONNECTOR, if_grant_id=FIRST)
    assert await grants.get(OWNER, BOT, CONNECTOR) == original
    assert len(await events.list(OWNER, types=kind)) == 1
    events.fail = False
    await grants.put(
        OWNER,
        BOT,
        CONNECTOR,
        grant_id=SECOND,
        tools=("search",),
        connector_version=2,
        if_grant_id=FIRST,
    )
    await grants.delete(OWNER, BOT, CONNECTOR, if_grant_id=SECOND)
    assert [event.payload for event in await events.list(OWNER, types=kind)] == [
        {
            "bot_id": str(BOT),
            "connector_id": str(CONNECTOR),
            "grant_id": str(grant),
            "operation": operation,
        }
        for grant, operation in ((FIRST, "created"), (SECOND, "replaced"), (SECOND, "revoked"))
    ]
    assert not await events.list(STRANGER, types=kind)
