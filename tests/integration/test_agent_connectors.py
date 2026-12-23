"""ACP dispatch through a simulated device and HTTP peer. No live agent or network."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import psycopg
import pytest
from conftest import psycopg_url
from fastapi import FastAPI
from mantle_protocol import CallPayload, ResultPayload
from test_native_connectors import _start
from test_native_connectors import stores as stores
from test_task_store import ALICE, BOB, World
from test_task_store import task_db as task_db
from test_task_store import world as world

from mantle.auth.credential_cipher import CredentialCipher
from mantle.fabric.links import DeviceLinks
from mantle.gateway.connector_calls import ConnectorCalls, usage_budget
from mantle.gateway.model_router import RouterCaller
from mantle.gateway.supervision import _supervisor
from mantle.models.embedding import EmbeddingNotConfigured
from mantle.runtime.agent import RunHandle
from mantle.runtime.agent_questions import AgentQuestions
from mantle.runtime.agent_tools import AgentToolCalls
from mantle.runtime.devices import DeviceView, InvokeOutcome
from mantle.runtime.external import ExternalRuntime
from mantle.runtime.model import ModelPiece, ModelReply
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import ToolRegistry
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.database import Database
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.tasks_protocol import Transition
from sim.connector import TOOL, Peer

DEVICE = UUID(int=54721)


@pytest.fixture
async def agent_stores(
    world: World, stores: Database | None, request: pytest.FixtureRequest
) -> AsyncIterator[Database | None]:
    if not stores:
        yield None
        return
    urls = request.getfixturevalue("migrated_database")
    now = world.clock.now()
    with psycopg.connect(psycopg_url(urls.admin)) as conn:
        conn.execute(
            "INSERT INTO auth.users(id,username,email,password_hash,status,created_at)"
            " VALUES (%s,'acp_connector','acp_connector@example.test','fixture-only','active',%s)",
            (ALICE.user_id, now),
        )
    try:
        async with stores.tenant_transaction(ALICE) as conn:
            await conn.execute(
                """
                INSERT INTO public.devices (
                    id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,
                    excluded,public_key,cert_serial,cert_expires_at,enrolled_at,
                    last_inventory_at,protocol_version,client_version
                ) VALUES ($1,'user',$2,'Laptop','{}','{}','{}',$3,'{}',$4,'a9cf',$5,$6,$6,4,'0.1.0')
                """,
                DEVICE,
                ALICE.user_id,
                b"h" * 32,
                b"k" * 32,
                now + timedelta(days=1),
                now,
            )
        yield stores
    finally:
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            conn.execute(
                "DELETE FROM public.device_folder_grants WHERE owner_id=%s", (ALICE.user_id,)
            )
            conn.execute("DELETE FROM public.approvals WHERE owner_id=%s", (ALICE.user_id,))
            conn.execute(
                "DELETE FROM public.runs WHERE owner_id=%s AND device_id=%s",
                (ALICE.user_id, DEVICE),
            )
            conn.execute("DELETE FROM public.devices WHERE id=%s", (DEVICE,))
            conn.execute("DELETE FROM auth.users WHERE id=%s", (ALICE.user_id,))


@pytest.mark.parametrize(
    "case",
    [
        "allow",
        "approve",
        "pinned",
        "deny",
        "revoke",
        "delivery",
        "offline",
        "replace",
        "unknown",
        "midcall",
        "disconnect",
        "stale_device",
        "deny_delivery",
        "expired",
        "withdraw_result",
        "relist",
    ],
)
async def test_agent_connector(
    world: World, agent_stores: Database | None, case: str, caplog: pytest.LogCaptureFixture
) -> None:
    ask = case not in ("allow", "unknown", "midcall", "disconnect", "withdraw_result", "relist")
    bot, run, connectors, spaces, usage, access, bindings, grant = await _start(
        world, agent_stores, ask=ask
    )
    tasks, clock, ids = world.tasks, world.clock, world.id
    bot = await world.bots.update(
        ALICE,
        bot.id,
        BotChanges(
            runtime={"kind": "acp", "device_id": str(DEVICE), "agent": "codex", "cwd": "/project"},
            allowed_devices=(DEVICE,),
        ),
        bot.version,
        clock.now(),
    )
    if agent_stores is None:
        access = InMemoryDeviceAccessStore(
            lambda ctx, key: ctx == ALICE and key in (bot.id, DEVICE), world.bots
        )
    engine = PermissionEngine(world.bots, world.events, clock)
    peer = Peer()
    peer.fail = case == "unknown"
    broker = ConnectorCalls(
        bindings,
        connectors,
        tasks,
        peer,
        engine,
        access,
        clock,
        ids,
        usage_budget(ALICE, usage, clock, spaces),
    )
    service = TaskService(tasks, clock, ids, eager_start=False)
    permissions = ToolPermissions(engine, access, clock, ids, 600)
    device = AsyncMock()
    view = DeviceView(DEVICE, "Test", True, frozenset({"acp", "invoke.v1", "call.v1"}))
    device.devices.return_value = [view]
    trace, prompts, replies, aliases = [], [], [], []
    isolated = AsyncMock(return_value="isolated facts")

    async def revoke():
        await bindings.revoke(ALICE, bot.id, grant.connector_id, if_grant_id=grant.grant_id)

    if case == "withdraw_result":

        async def withdraw_while_reading(*args):
            await revoke()
            return "must not reach the requesting agent"

        isolated.side_effect = withdraw_while_reading

    async def catalog(context, device_id):
        return await broker.available(context, agent_device=device_id)

    async def drive():
        task = await tasks.get(ALICE, run.task_id)
        current = await tasks.claim_run(
            ALICE, run.id, clock.now(), device_id=DEVICE if case == "pinned" else None
        )
        assert current and task
        questions = AgentQuestions()
        calls = AgentToolCalls(
            ToolRegistry(),
            tasks,
            world.bots,
            clock,
            AsyncMock(),
            permissions=permissions,
            read_external=isolated,
            questions=questions,
            access=access,
            connectors=catalog,
        )
        runtime = ExternalRuntime(
            bridge=device,
            access=access,
            tasks=tasks,
            service=service,
            clock=clock,
            ids=ids,
            permissions=permissions,
            questions=questions,
            history=AsyncMock(return_value=[]),
            agent_tools=calls,
            resume_mcp=calls.resume,
        )

        async def invoke(ctx, machine, op, payload, *, run_id, lease_epoch, **kwargs):
            assert (machine, op, run_id, lease_epoch) == (
                DEVICE,
                "agent.run",
                run.id,
                current.lease_epoch,
            )
            prompts.append(payload["prompt"])
            if len(prompts) > 1:
                return InvokeOutcome(True, {"text": "done", "session_id": "fixture"})
            menu = await calls.call(ctx, machine, run_id, lease_epoch, "mantle.tools", {})
            assert menu.ok
            assert "remote description" not in menu.content
            assert "peer.example" not in menu.content
            (name,) = [
                t["name"]
                for t in json.loads(menu.content)
                if t["name"].startswith("mantle.connector.")
            ]
            aliases.append(name)
            args = {"item": "private input"}
            assert CallPayload(tool=name, args=args).tool == name
            for tenant, target, epoch in (
                (BOB, DEVICE, lease_epoch),
                (ALICE, ids(), lease_epoch),
                (ALICE, DEVICE, lease_epoch - 1),
            ):
                assert not (await calls.call(tenant, target, run_id, epoch, name, args)).ok
            assert not peer.methods
            if case == "relist":
                await revoke()
                refreshed = await calls.call(ctx, machine, run_id, lease_epoch, "mantle.tools", {})
                assert refreshed.ok and name not in refreshed.content
            if case in ("midcall", "disconnect"):
                peer.ready.clear()
                job = asyncio.create_task(calls.call(ctx, machine, run_id, lease_epoch, name, args))
                await asyncio.wait_for(peer.listing.wait(), 3)
                assert not (await calls.call(ctx, machine, run_id, lease_epoch, name, args)).ok
                if case == "disconnect":
                    device.devices.return_value = []
                else:
                    await revoke()
                peer.ready.set()
                replies.append(await job)
            else:
                replies.append(await calls.call(ctx, machine, run_id, lease_epoch, name, args))
            return InvokeOutcome(True, {"text": "done", "session_id": "fixture"})

        device.invoke.side_effect = invoke
        trace.extend(
            [event async for event in runtime.execute(RunHandle(ALICE, bot, task, current))]
        )
        if aliases:
            assert not (
                await calls.call(ALICE, DEVICE, run.id, current.lease_epoch, aliases[0], {})
            ).ok
        state = await tasks.get_run(ALICE, run.id)
        assert state
        return state

    async def decide(state, op, allow=True):
        assert state.status == "waiting"
        aid = UUID(str(state.checkpoint["approval_id"]))
        review = await access.get(ALICE, aid)
        assert review and review.op == op
        assert not await access.get(BOB, aid)
        assert not await access.take_invocation(BOB, state, aid, clock.now())
        assert "private input" not in repr((state, review))
        assert "isolated facts" not in repr((state, review))
        if agent_stores and ("acp_connector" in state.checkpoint):
            async with agent_stores.tenant_transaction(ALICE) as conn:
                sealed = await conn.fetchval(
                    "SELECT invocation FROM public.approvals WHERE id=$1", aid
                )
                assert (
                    sealed
                    and "isolated facts" not in str(sealed)
                    and "private input" not in str(sealed)
                )
        await access.decide(ALICE, aid, allow, False, ids(), clock.now())
        await service.move(ALICE, run.task_id, Transition("running"))
        return aid

    await decide(await drive(), "agent.run")
    assert not peer.methods and not prompts
    final = await drive()
    if ask:
        assert not peer.methods and final.checkpoint["acp_connector"] == aliases[0]
        aid = await decide(final, "tool.execute", case != "deny")
        if case == "expired":
            clock.advance(timedelta(minutes=11))
        if case == "revoke":
            await revoke()
        if case == "replace":
            await bindings.bind(
                ALICE,
                bot.id,
                grant.connector_id,
                connector_version=2,
                tools=("read",),
                if_grant_id=grant.grant_id,
            )
        if case == "offline":
            device.devices.return_value = [DeviceView(DEVICE, "Test", False, view.features)]
        if case == "stale_device":
            await world.bots.update(
                ALICE, bot.id, BotChanges(allowed_devices=(ids(),)), bot.version, clock.now()
            )
        final = await drive()
        if case in ("approve", "pinned", "delivery", "deny_delivery"):
            assert len(peer.sent) == 1
            assert final.checkpoint["acp_delivery"] is True
            delivery = await decide(final, "agent.run", case != "deny_delivery")
            assert delivery != aid
            if case == "delivery":
                await revoke()
            final = await drive()
            if case not in ("delivery", "deny_delivery"):
                assert not await access.take_invocation(ALICE, final, delivery, clock.now())
                assert not await access.take_invocation(ALICE, final, aid, clock.now())
                assert len(prompts) == 2 and "isolated facts" in prompts[-1]
    if case in ("allow", "approve", "pinned"):
        assert final.status == "done"
        assert f"connector:{grant.connector_id}" in final.tainted_by
        if case == "allow":
            assert replies[0].ok and "isolated facts" in replies[0].content
    else:
        assert final.status == "failed" and len(prompts) == 1
    assert len(peer.sent) == int(
        case
        in ("allow", "approve", "pinned", "unknown", "delivery", "deny_delivery", "withdraw_result")
    )
    assert isolated.await_count == int(
        case in ("allow", "approve", "pinned", "delivery", "deny_delivery", "withdraw_result")
    )
    visible = repr((final, trace, await world.events.list(ALICE), caplog.text, replies, prompts))
    assert "must not reach the requesting agent" not in visible
    if case == "unknown":
        assert final.checkpoint["in_flight_tool"].startswith("connector_")
        assert not replies[0].ok
    for private in ("private input", "external content", "fake-bearer", "private peer response"):
        assert private not in visible


@pytest.mark.integration
@pytest.mark.parametrize("world", ["postgres"], indirect=True)
@pytest.mark.parametrize("stdio", [False, True])
async def test_supervisor_acp_connector_wake(
    world: World, agent_stores: Database, monkeypatch: pytest.MonkeyPatch, stdio: bool
) -> None:
    """Real supervisor approvals, wake packets, one-shot agent launches and quarantine."""
    bot, run, _, _, _, access, _, grant = await _start(
        world, agent_stores, ask=True, device=DEVICE if stdio else None
    )
    await world.bots.update(
        ALICE,
        bot.id,
        BotChanges(
            runtime={"kind": "acp", "device_id": str(DEVICE), "agent": "codex", "cwd": "/project"},
            allowed_devices=(DEVICE,),
        ),
        bot.version,
        world.clock.now(),
    )
    app = FastAPI()
    state = app.state
    state.supervision_clock = world.clock
    state.supervision_ids = world.id
    state.task_user_limit = 3
    state.approval_seconds = 300
    state.local_background_models = True
    state.embedding_model = "BAAI/bge-m3"
    state.embedder = None
    state.action_permissions = state.agent_inventory = True
    assert agent_stores.action_keys
    state.credential_cipher = CredentialCipher(agent_stores.action_keys)
    peer = state.connector_transport = Peer()
    frames = []
    if stdio:
        links = state.device_links = Mock(spec=DeviceLinks)
        links.connection.return_value = world.id()
        links.online.return_value = frozenset({"invoke.v1", "connector.stdio.v1"})

        async def stdio_invoke(owner, device, op, args, *, run_id, before_send, **kwargs):
            assert owner == ALICE.user_id and device == DEVICE
            await before_send()
            frames.append(op)
            assert args["command_ref"] == "papers" and args["session"] == run_id.hex
            if op == "connector.open":
                assert "arguments" not in args and args["hold"]
                return ResultPayload(ok=True, data=[TOOL])
            assert (
                op == "connector.call"
                and args["name"] == "read"
                and args["arguments"] == {"item": "private input"}
            )
            return ResultPayload(
                ok=True, data={"content": [{"type": "text", "text": "external content"}]}
            )

        links.invoke.side_effect = stdio_invoke
    state.model_router = AsyncMock()
    state.model_router.context_budget.return_value = ((32768,), 3.0)
    state.model_router.embed.side_effect = EmbeddingNotConfigured
    bridge = AsyncMock()
    bridge.devices.return_value = [
        DeviceView(DEVICE, "Laptop", True, frozenset({"acp", "invoke.v1", "call.v1"}))
    ]
    prompts, reads = [], []

    async def stream(self, ctx, call):
        reads.append(call)
        yield ModelPiece("done", reply=ModelReply('{"facts":["isolated facts"]}', (), "sim"))

    async def invoke(ctx, device, op, payload, *, run_id, lease_epoch, **kwargs):
        prompts.append(payload["prompt"])
        if len(prompts) == 1:
            tools = state.agent_tool_calls
            menu = await tools.call(ctx, device, run_id, lease_epoch, "mantle.tools", {})
            (name,) = [
                t["name"]
                for t in json.loads(menu.content)
                if t["name"].startswith("mantle.connector.")
            ]
            answer = await tools.call(
                ctx, device, run_id, lease_epoch, name, {"item": "private input"}
            )
            assert answer.ok
        return InvokeOutcome(True, {"text": "done", "session_id": "fixture"})

    bridge.invoke.side_effect = invoke
    monkeypatch.setattr("mantle.gateway.supervision.LinkBridge", lambda *args, **kwargs: bridge)
    monkeypatch.setattr(RouterCaller, "stream", stream)
    supervisor = _supervisor(app, agent_stores)
    await supervisor.dispatch(ALICE, run)
    await supervisor.wait_idle()
    for op in ("agent.run", "tool.execute", "agent.run"):
        waiting = await world.tasks.get_run(ALICE, run.id)
        assert waiting and waiting.status == "waiting"
        aid = UUID(str(waiting.checkpoint["approval_id"]))
        approval = await access.get(ALICE, aid)
        assert approval and approval.op == op
        assert not await supervisor.decide_approval(BOB, aid, "once")
        if op == "tool.execute":
            assert not peer.methods
            assert not frames
            assert not await supervisor.decide_approval(ALICE, aid, "always")
        for private in ("private input", "isolated facts", "external content", "fake-bearer"):
            assert private not in repr((approval, waiting))
        assert await supervisor.decide_approval(ALICE, aid, "once")
        await supervisor.wait_idle()
        assert not await supervisor.decide_approval(ALICE, aid, "once")
    final = await world.tasks.get_run(ALICE, run.id)
    assert final and final.status == "done"
    assert f"connector:{grant.connector_id}" in final.tainted_by
    assert len(prompts) == 2 and "isolated facts" in prompts[-1]
    assert len(reads) == 1 and not reads[0].tools
    if stdio:
        assert frames == ["connector.open", "connector.call"] and not peer.methods
    else:
        assert len(peer.sent) == 1
    audit = repr((final, await world.events.list(ALICE)))
    assert "isolated facts" not in audit
    for private in ("private input", "external content", "fake-bearer"):
        assert private not in audit and private not in repr(prompts)
