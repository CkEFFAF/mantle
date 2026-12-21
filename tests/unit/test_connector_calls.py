"""Join the real scope, permission, approval and MCP layers against offline stores."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from itertools import count
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pydantic import SecretStr

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.fabric.bot_connectors import BotConnectorService, ToolBinding
from mantle.fabric.connector_catalog import discover_tools
from mantle.fabric.connector_discovery import DiscoveryRequest, DiscoveryResponse
from mantle.gateway.connector_calls import ConnectorBudget, ConnectorCalls
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.bot_connectors_fakes import InMemoryBotConnectorStore
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.connectors_fakes import InMemoryConnectorStore
from mantle.substrate.connectors_protocol import ConnectorDraft, ConnectorPatch, ToolPolicy
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_protocol import Run, Task, TaskStore
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceBot

USER = TenantContext(UUID(int=1))
BOT, CONNECTOR, WORKSPACE, TASK, RUN = (UUID(int=i) for i in range(2, 7))
TOOL = {
    "name": "read",
    "description": "remote description",
    "inputSchema": {
        "type": "object",
        "properties": {"item": {"type": "string"}},
        "required": ["item"],
        "additionalProperties": False,
    },
}


class Peer:
    def __init__(self) -> None:
        self.listing = asyncio.Event()
        self.ready = asyncio.Event()
        self.ready.set()
        self.methods: list[str] = []
        self.sent: list[object] = []
        self.fail = False

    @asynccontextmanager
    async def request(self, request: DiscoveryRequest) -> AsyncIterator[DiscoveryResponse]:
        assert request.headers["Authorization"] == "Bearer fake-bearer"
        if request.before_send is not None:
            await request.before_send()
        message = json.loads(request.body)
        method = message["method"]
        assert (request.before_send is not None) == (method == "tools/call")
        self.methods.append(method)
        result: dict[str, object] = {}
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "offline", "version": "1"},
            }
        if method == "tools/list":
            self.listing.set()
            await self.ready.wait()
            result = {"tools": [TOOL]}
        if method == "tools/call":
            self.sent.append(message["params"])
            if self.fail:
                raise RuntimeError("private peer response")
            result = {"content": [{"type": "text", "text": "external content"}]}

        async def body() -> AsyncIterator[bytes]:
            if "id" in message:
                yield json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode()

        yield DiscoveryResponse(
            200 if "id" in message else 202, (("content-type", "application/json"),), body()
        )


class Setup:
    def __init__(self) -> None:
        self.peer = Peer()
        self.tasks = AsyncMock(spec=TaskStore)
        self.clock = FakeClock()
        self.quota = True
        self.events = InMemoryEventLog(self.clock)
        self.bots = InMemoryBotStore(self.events)
        self.store = InMemoryConnectorStore(workspaces={USER.user_id: [WORKSPACE]})
        self.access = InMemoryDeviceAccessStore(
            lambda ctx, id_: ctx == USER and id_ == BOT, self.bots
        )
        self.workspaces = FakeWorkspaceStore({(USER.user_id, BOT)})
        ids = count(123)
        self.service = BotConnectorService(
            InMemoryBotConnectorStore(self.bots, self.store, self.events),
            self.bots,
            self.store,
            self.workspaces,
            lambda: UUID(int=next(ids)),
        )
        self.broker = ConnectorCalls(
            self.service,
            self.store,
            self.tasks,
            self.peer,
            PermissionEngine(self.bots, self.events, self.clock),
            self.access,
            self.clock,
            lambda: UUID(int=next(ids)),
            self.budget,
        )

    async def budget(self, task: Task, run: Run, binding: ToolBinding) -> ConnectorBudget:
        assert (task.id, run.id, binding.connector_id) == (TASK, RUN, CONNECTOR)
        return ConnectorBudget(self.quota)

    async def start(self, *, ask: bool = False) -> ToolContext:
        now = self.clock.now()
        bot = await self.bots.create(
            USER, BotDraft(BOT, "test", "Test", "#123456", sample_template()), now
        )
        task = Task(
            TASK,
            BOT,
            bot.scope_id,
            None,
            "Task",
            "",
            "running",
            None,
            None,
            {},
            0,
            None,
            {},
            1,
            now,
            now,
        )
        run = Run(
            RUN, TASK, BOT, 1, "running", 2, {}, None, None, now, None, now + timedelta(minutes=15)
        )
        self.tasks.get.return_value = task
        self.tasks.get_run.return_value = run
        defaults = tuple(
            Workspace(
                UUID(int=WORKSPACE.int + i),
                key,
                f"user:{USER.user_id}/domain:{key}",
                key,
                key,
                i,
                False,
                {},
                1,
                (WorkspaceBot(BOT, True),) if not i else (),
            )
            for i, key in enumerate(("research", "learning", "daily"))
        )
        await self.workspaces.ensure(USER, defaults, now)
        await self.store.create(
            USER,
            ConnectorDraft(
                CONNECTOR,
                "Files",
                "https://peer.example/mcp",
                "bearer",
                SecretStr("fake-bearer"),
                (WORKSPACE,),
                discover_tools([TOOL]),
            ),
            now,
        )
        policy = ToolPolicy(enabled=True, action_class="read", decision="ask" if ask else None)
        await self.store.update(
            USER, CONNECTOR, ConnectorPatch(tool_policy={"read": policy}), now, if_version=1
        )
        self.grant = await self.service.bind(
            USER, BOT, CONNECTOR, connector_version=2, if_grant_id=None, tools=("read",)
        )
        return ToolContext(USER, bot, task, run)


@pytest.mark.parametrize("change", ["none", "grant", "quota", "lease", "membership", "rotate"])
async def test_live_gate_rechecks_before_dispatch_and_freezes_the_approved_bytes(
    change: str,
) -> None:
    f = Setup()
    call = await f.start()
    f.peer.ready.clear()
    args: JsonObject = {"item": "original"}
    send = asyncio.create_task(f.broker.invoke(call, CONNECTOR, "read", args))
    try:
        await asyncio.wait_for(f.peer.listing.wait(), 2)
        args["item"] = "mutated"
        if change == "grant":
            await f.service.revoke(USER, BOT, CONNECTOR, if_grant_id=f.grant.grant_id)
        elif change == "quota":
            f.quota = False
        elif change == "lease":
            f.tasks.get_run.return_value = replace(call.run, lease_epoch=3)
        elif change == "membership":
            await f.workspaces.replace_bots(USER, WORKSPACE, 1, (), f.clock.now())
        elif change == "rotate":
            await f.store.update(
                USER,
                CONNECTOR,
                ConnectorPatch(secret=SecretStr("rotated")),
                f.clock.now(),
                if_version=2,
            )
    finally:
        f.peer.ready.set()
    if change != "none":
        with pytest.raises(ToolError):
            await send
        assert not f.peer.sent
        return
    result = await send
    assert f.peer.sent == [{"name": "read", "arguments": {"item": "original"}}]
    assert result.trust == "untrusted" and result.content == "external content"
    assert result.isolation_sources() == (f"connector:{CONNECTOR}",)


async def test_approval_no_remote_contact_until_matching_wake_and_no_replay() -> None:
    f = Setup()
    call = await f.start(ask=True)
    args: JsonObject = {"item": "private input"}
    pending = await f.broker.invoke(call, CONNECTOR, "read", args)
    aid = pending.approval_id
    assert aid and pending.wait_on == "approval" and pending.question
    assert not f.peer.methods and "private input" not in repr(pending)
    await f.access.decide(USER, aid, True, False, UUID(int=29), f.clock.now())
    run = replace(
        call.run,
        lease_epoch=3,
        checkpoint={"approval_id": str(aid), "_wake_pending": {"reason": "approval"}},
    )
    f.tasks.get_run.return_value = run
    resumed = replace(call, run=run)
    with pytest.raises(ToolError):
        await f.broker.invoke(resumed, CONNECTOR, "read", {"item": "changed"}, approval_id=aid)
    assert not f.peer.methods
    assert (
        await f.broker.invoke(resumed, CONNECTOR, "read", args, approval_id=aid)
    ).trust == "untrusted"
    with pytest.raises(ToolError):
        await f.broker.invoke(resumed, CONNECTOR, "read", args, approval_id=aid)
    assert len(f.peer.sent) == 1


async def test_unknown_remote_effect_never_retried_or_returned_in_errors() -> None:
    f = Setup()
    call = await f.start()
    f.peer.fail = True
    with pytest.raises(ToolError) as error:
        await f.broker.invoke(call, CONNECTOR, "read", {"item": "private argument"})
    assert "private" not in str(error.value)
    assert error.value.__context__ is None
    assert "unknown" in str(error.value)
    assert len(f.peer.sent) == 1
