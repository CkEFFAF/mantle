"""Join the real scope, permission, approval and MCP layers against offline stores."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from itertools import count
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from mantle_protocol import ResultPayload
from pydantic import SecretStr

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.fabric.bot_connectors import BotConnectorService, ToolBinding
from mantle.fabric.connector_catalog import discover_tools
from mantle.fabric.connector_stdio import DeviceConnectors
from mantle.fabric.links import DeviceLinks
from mantle.gateway.connector_calls import ConnectorBudget, ConnectorCalls, usage_budget
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.bot_connectors_fakes import InMemoryBotConnectorStore
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.connectors_fakes import InMemoryConnectorStore
from mantle.substrate.connectors_protocol import (
    ConnectorDraft,
    ConnectorPatch,
    DeviceStdio,
    ToolPolicy,
)
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.devices_protocol import DeviceRegistry
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_protocol import Run, Task, TaskStore
from mantle.substrate.usage_protocol import UsageLimit, UsageStore, WorkflowBudget
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceBot
from sim.connector import TOOL, Peer

USER = TenantContext(UUID(int=1))
BOT, CONNECTOR, WORKSPACE, TASK, RUN = (UUID(int=i) for i in range(2, 7))


class Setup:
    def __init__(
        self, target: DeviceStdio | None = None, devices: DeviceConnectors | None = None
    ) -> None:
        self.target = target
        self.peer = Peer()
        self.tasks = AsyncMock(spec=TaskStore)
        self.clock = FakeClock()
        self.quota = True
        self.events = InMemoryEventLog(self.clock)
        self.bots = InMemoryBotStore(self.events)
        self.store = InMemoryConnectorStore(
            workspaces={USER.user_id: [WORKSPACE]},
            devices={USER.user_id: [target.device_id]} if target else None,
        )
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
            devices=devices,
        )

    async def budget(self, task: Task, run: Run, binding: ToolBinding) -> ConnectorBudget:
        assert (task.id, run.id, binding.connector_id) == (TASK, RUN, CONNECTOR)
        return ConnectorBudget(self.quota)

    async def start(self, *, ask: bool = False) -> ToolContext:
        now = self.clock.now()
        bot = await self.bots.create(
            USER, BotDraft(BOT, "test", "Test", "#123456", sample_template()), now
        )
        if self.target:
            bot = await self.bots.update(
                USER, BOT, BotChanges(allowed_devices=(self.target.device_id,)), bot.version, now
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
                "" if self.target else "https://peer.example/mcp",
                "none" if self.target else "bearer",
                None if self.target else SecretStr("fake-bearer"),
                (WORKSPACE,),
                discover_tools([TOOL]),
                self.target,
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


async def test_catalog_is_tenant_and_lease_local_and_never_reads_a_credential() -> None:
    f = Setup()
    ctx = await f.start()
    (entry,) = await f.broker.available(ctx)
    assert not f.peer.methods
    assert "read" in entry.definition.description
    assert all(x not in repr(entry) for x in ("remote description", "peer.example", "fake-bearer"))
    other = replace(ctx, tenant=TenantContext(UUID(int=20), group_ids=(USER.user_id,)))
    assert not await f.broker.available(other)
    for bad in (other, replace(ctx, run=replace(ctx.run, lease_epoch=3))):
        with pytest.raises(ToolError):
            await entry.invoke(bad, {"item": "hidden"}, None)
    with pytest.raises(ToolError):
        await f.broker.invoke(other, CONNECTOR, "read", {"item": "hidden"})
    assert not await f.broker.available(replace(ctx, bot=replace(ctx.bot, runtime={"kind": "acp"})))
    assert not await f.broker.available(replace(ctx, run=replace(ctx.run, device_id=UUID(int=14))))
    await f.service.bind(
        USER, BOT, CONNECTOR, connector_version=2, if_grant_id=f.grant.grant_id, tools=("read",)
    )
    (changed,) = await f.broker.available(ctx)
    assert entry.definition.name != changed.definition.name
    with pytest.raises(ToolError):
        await entry.invoke(ctx, {"item": "hidden"}, None)
    assert not f.peer.methods


@pytest.mark.parametrize("change", ["none", "budget", "expired", "taint", "wake", "args"])
async def test_only_one_matching_wake_can_access_the_sealed_arguments(change: str) -> None:
    f = Setup()
    ctx = await f.start(ask=True)
    (entry,) = await f.broker.available(ctx)
    pending = await entry.invoke(ctx, {"item": "original"}, None)
    aid = pending.approval_id
    assert aid and not f.peer.methods
    await f.access.decide(USER, aid, True, False, UUID(int=500), f.clock.now())
    if change == "expired":
        f.clock.advance(timedelta(minutes=11))
    if change == "budget":
        f.quota = False
    run = replace(
        ctx.run,
        lease_epoch=3,
        checkpoint={
            "approval_id": str(aid),
            "wake": {
                "lease_epoch": 3,
                "cause": "resumed after " + ("user" if change == "wake" else "approval"),
            },
        },
        tainted_by=("web:source",) if change == "taint" else (),
    )
    f.tasks.get_run.return_value = run
    resumed = replace(ctx, run=run)
    (bound,) = await f.broker.available(resumed)
    supplied = {"item": "other"} if change == "args" else {}
    results = await asyncio.gather(
        *(bound.invoke(resumed, supplied, aid) for _ in range(2)), return_exceptions=True
    )
    assert sum(isinstance(result, ToolError) for result in results) == (
        1 if change == "none" else 2
    )
    if change == "none":
        assert f.peer.sent == [{"name": "read", "arguments": {"item": "original"}}]
        assert f.peer.methods.count("initialize") == 1
    else:
        assert not f.peer.methods


@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "grant",
        "quota",
        "device",
        "removed",
        "offline",
        "reconnect",
        "lease",
        "catalog",
        "invalid",
        "error",
    ],
)
async def test_stdio_approval_rechecks_the_live_device_and_grant(
    case: str, caplog: pytest.LogCaptureFixture
) -> None:
    target = DeviceStdio(UUID(int=601), "papers")
    links = Mock(spec=DeviceLinks)
    links.connection.return_value = UUID(int=608)
    links.online.return_value = frozenset({"invoke.v1", "connector.stdio.v1"})
    registry = AsyncMock(spec=DeviceRegistry)
    device = SimpleNamespace(id=target.device_id, owner_id=USER.user_id, revoked_at=None)
    registry.get.return_value = device
    f = Setup(target, DeviceConnectors(links, registry, lambda: UUID(int=602)))
    ctx = await f.start(ask=True)
    (entry,) = await f.broker.available(ctx)
    assert target.command_ref not in repr(entry.definition)
    pending = await entry.invoke(
        ctx, {"item": 42 if case == "invalid" else "private argument"}, None
    )
    aid = pending.approval_id
    assert aid and not links.invoke.called and not f.peer.methods
    assert "private argument" not in repr(pending)
    await f.access.decide(USER, aid, True, False, UUID(int=603), f.clock.now())
    resumed = replace(
        ctx,
        run=replace(
            ctx.run,
            lease_epoch=3,
            checkpoint={
                "approval_id": str(aid),
                "wake": {"lease_epoch": 3, "cause": "resumed after approval"},
            },
        ),
    )
    f.tasks.get_run.return_value = resumed.run
    sent = []

    async def invoke(owner, device_id, op, args, *, run_id, timeout_s, before_send):
        assert owner == USER.user_id and device_id == target.device_id
        assert args["session"] == run_id.hex and args["command_ref"] == target.command_ref
        if op == "connector.call":
            if case == "grant":
                await f.service.revoke(USER, BOT, CONNECTOR, if_grant_id=f.grant.grant_id)
            if case == "quota":
                f.quota = False
            if case == "device":
                device.revoked_at = f.clock.now()
            if case == "reconnect":
                links.connection.return_value = UUID(int=609)
            if case == "lease":
                f.tasks.get_run.return_value = None
            if case == "removed":
                await f.bots.update(
                    USER, BOT, BotChanges(allowed_devices=()), ctx.bot.version, f.clock.now()
                )
        await before_send()
        sent.append(op)
        if op == "connector.open":
            assert "arguments" not in args
            return ResultPayload(
                ok=True, data=[{**TOOL, "description": "changed"} if case == "catalog" else TOOL]
            )
        if op == "connector.close":
            return ResultPayload(ok=True)
        assert args["arguments"] == {"item": "private argument"}
        if case == "error":
            raise RuntimeError("private diagnostic")
        return ResultPayload(ok=True, data={"content": [{"type": "text", "text": "result"}]})

    links.invoke.side_effect = invoke
    (bound,) = await f.broker.available(resumed)
    if case == "offline":
        links.online.return_value = None
        assert not await f.broker.available(resumed)
    if case == "ok":
        reply = await bound.invoke(resumed, {}, aid)
        assert reply.trust == "untrusted" and reply.content == "result"
    else:
        with pytest.raises(ToolError) as err:
            await bound.invoke(resumed, {}, aid)
        assert "private" not in str(err.value)
    with pytest.raises(ToolError):
        await bound.invoke(resumed, {}, aid)
    assert sent.count("connector.open") == int(case != "offline")
    assert sent.count("connector.call") == int(case in {"ok", "error"})
    assert (
        not f.peer.methods
        and "private argument" not in caplog.text
        and "private diagnostic" not in caplog.text
    )
    if case == "removed":
        assert not await f.service.available(USER, BOT, ctx.bot.scope_id)


async def test_usage_budget_matches_owner_bot_project_and_automation() -> None:
    f = Setup()
    ctx = await f.start()
    usage = AsyncMock(spec=UsageStore)
    workspaces = AsyncMock(spec=FakeWorkspaceStore)
    check = usage_budget(USER, usage, f.clock, workspaces)
    binding = await f.service.resolve(USER, BOT, ctx.bot.scope_id, CONNECTOR, "read")
    project = f"user:{USER.user_id}/domain:research/project:p"
    binding = replace(binding, scope_id=project)
    limit = UsageLimit(
        UUID(int=730), "Test", {}, "day", Decimal(10), "usd", "pause", None, 1, f.clock.now()
    )
    usage.spent.return_value = Decimal(10)
    for target in (
        {},
        {"bot": str(BOT)},
        {"project": project},
        {"project": project.rsplit("/", 1)[0]},
    ):
        usage.limits.return_value = [replace(limit, target=target)]
        assert not (await check(ctx.task, ctx.run, binding)).within_quota
    for target in ({"project": project + "2"}, {"bot": str(UUID(int=100))}, {"model": "other"}):
        usage.limits.return_value = [replace(limit, target=target)]
        assert (await check(ctx.task, ctx.run, binding)).within_quota
    usage.limits.return_value = [replace(limit, action="warn")]
    assert (await check(ctx.task, ctx.run, binding)).within_quota
    usage.limits.return_value = [limit]
    usage.spent.return_value = Decimal(1)
    assert (await check(ctx.task, ctx.run, binding)).within_quota
    assert not (await check(ctx.task, ctx.run, replace(binding, action_class="spend"))).within_quota
    workspaces.automation_allowed.return_value = False
    assert not (await check(replace(ctx.task, trigger_id=TASK), ctx.run, binding)).within_quota
    workspaces.automation_allowed.return_value = True
    usage.workflow_budget.return_value = WorkflowBudget(TASK, 0)
    assert not (await check(replace(ctx.task, workflow_run_id=TASK), ctx.run, binding)).within_quota
