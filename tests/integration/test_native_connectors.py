"""Real native loop and single-use approval recovery, with an offline MCP peer."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import UUID

import psycopg
import pytest
from conftest import psycopg_url
from fastapi import FastAPI
from pydantic import SecretStr
from test_task_store import ALICE, BOB, World
from test_task_store import task_db as task_db
from test_task_store import world as world

from mantle.auth.credential_cipher import CredentialCipher
from mantle.fabric.bot_connectors import BotConnectorService
from mantle.fabric.connector_catalog import discover_tools
from mantle.gateway.connector_calls import ConnectorCalls, usage_budget
from mantle.gateway.model_router import RouterCaller
from mantle.gateway.supervision import _supervisor
from mantle.models.embedding import EmbeddingNotConfigured
from mantle.runtime.agent import AgentRuntime, RunHandle
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import CallRef, ModelPiece, ModelReply
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import ToolContext, ToolRegistry
from mantle.substrate.bot_connectors import PostgresBotConnectorStore
from mantle.substrate.bot_connectors_fakes import InMemoryBotConnectorStore
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.connectors import PostgresConnectorStore
from mantle.substrate.connectors_fakes import InMemoryConnectorStore
from mantle.substrate.connectors_protocol import (
    ConnectorDraft,
    ConnectorPatch,
    DeviceStdio,
    ToolPolicy,
)
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.tasks_protocol import Transition
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.usage_fakes import InMemoryUsageStore
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceBot
from sim.connector import TOOL, Peer


@pytest.fixture
async def stores(world: World, request: pytest.FixtureRequest) -> AsyncIterator[Database | None]:
    if isinstance(world.events, PostgresEventLog):
        db = request.getfixturevalue("task_db")
        try:
            yield db
        finally:
            urls = request.getfixturevalue("migrated_database")
            with psycopg.connect(psycopg_url(urls.admin)) as conn:
                conn.execute("DELETE FROM public.approvals WHERE owner_id=%s", (ALICE.user_id,))
                conn.execute("DELETE FROM public.connectors WHERE owner_id=%s", (ALICE.user_id,))
    else:
        yield None


async def _start(world: World, stores: Database | None, *, ask: bool, device: UUID | None = None):
    clock, ids, events = world.clock, world.id, world.events
    tasks, bots = world.tasks, world.bots
    bot_id = await world.bot(ALICE, "helper")
    bot = await bots.get(ALICE, bot_id)
    assert bot
    if device:
        bot = await bots.update(
            ALICE, bot.id, BotChanges(allowed_devices=(device,)), bot.version, clock.now()
        )
    w, cid = ids(), ids()
    if stores is not None:
        assert stores.action_keys is not None
        connectors = PostgresConnectorStore(
            stores, events, CredentialCipher(stores.action_keys), ids
        )
        grants = PostgresBotConnectorStore(stores, events)
        workspaces = PostgresWorkspaceStore(stores)
        access = PostgresDeviceAccessStore(stores, clock)
        usage = PostgresUsageStore(stores, events)
    else:
        connectors = InMemoryConnectorStore(
            workspaces={ALICE.user_id: [w]}, devices={ALICE.user_id: [device]} if device else None
        )
        grants = InMemoryBotConnectorStore(bots, connectors, events)
        workspaces = FakeWorkspaceStore({(ALICE.user_id, bot_id)})
        access = InMemoryDeviceAccessStore(lambda ctx, id_: ctx == ALICE and id_ == bot_id, bots)
        usage = InMemoryUsageStore(events)
    defaults = tuple(
        Workspace(
            ids() if i else w,
            key,
            f"user:{ALICE.user_id}/domain:{key}",
            key,
            key,
            i,
            False,
            {},
            1,
            () if i else (WorkspaceBot(bot_id, True),),
        )
        for i, key in enumerate(("research", "learning", "daily"))
    )
    if stores:
        async with stores.tenant_transaction(ALICE) as conn:
            for item in defaults:
                await conn.execute(
                    "INSERT INTO public.scopes(id,owner_kind,owner_id,kind,parent_id) "
                    "VALUES($1,'user',$2,'domain',$3)",
                    item.scope_id,
                    ALICE.user_id,
                    f"user:{ALICE.user_id}",
                )
    await workspaces.ensure(ALICE, defaults, clock.now())
    await connectors.create(
        ALICE,
        ConnectorDraft(
            cid,
            "Peer",
            "" if device else "https://peer.example/mcp",
            "none" if device else "bearer",
            None if device else SecretStr("fake-bearer"),
            (w,),
            discover_tools([TOOL]),
            DeviceStdio(device, "papers") if device else None,
        ),
        clock.now(),
    )
    policy = ToolPolicy(enabled=True, action_class="read", decision="ask" if ask else None)
    await connectors.update(
        ALICE, cid, ConnectorPatch(tool_policy={"read": policy}), clock.now(), if_version=1
    )
    bindings = BotConnectorService(grants, bots, connectors, workspaces, ids)
    grant = await bindings.bind(
        ALICE, bot_id, cid, connector_version=2, if_grant_id=None, tools=("read",)
    )
    await world.task(ALICE, bot_id, "Find one item")
    run = await tasks.start_next(ALICE, bot_id, ids(), clock.now(), user_limit=2)
    assert run
    return bot, run, connectors, workspaces, usage, access, bindings, grant


@pytest.mark.parametrize(
    "case",
    ["allow", "approve", "revoke", "replace", "unknown", "deny", "crash", "withdraw", "duplicate"],
)
async def test_native_loop(
    world: World, stores: Database | None, case: str, caplog: pytest.LogCaptureFixture
) -> None:
    ask = case not in ("allow", "unknown", "crash", "withdraw", "duplicate")
    bot, run, connectors, workspaces, usage, access, bindings, grant = await _start(
        world, stores, ask=ask
    )
    clock, ids, events = world.clock, world.id, world.events
    tasks, bots = world.tasks, world.bots
    cid, bot_id, task_id = grant.connector_id, bot.id, run.task_id
    run_id = run.id
    engine = PermissionEngine(bots, events, clock)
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
        usage_budget(ALICE, usage, clock, workspaces),
    )
    isolated = []

    async def isolate(ctx, text, sources, instruction):
        if case == "crash":
            raise asyncio.CancelledError
        if case == "withdraw":
            await bindings.revoke(ALICE, bot_id, cid, if_grant_id=grant.grant_id)
            return "withdrawn"
        assert ctx == ALICE and text == "external content" and sources == (f"connector:{cid}",)
        isolated.append(text)
        return "isolated facts"

    async def claim():
        task = await tasks.get(ALICE, task_id)
        leased = await tasks.claim_run(ALICE, run_id, clock.now())
        assert task and leased
        return RunHandle(ALICE, bot, task, leased)

    handle = await claim()
    context = ToolContext(ALICE, bot, handle.task, handle.run)
    (entry,) = await broker.available(context)
    assert not await broker.available(replace(context, tenant=BOB))
    assert not await broker.available(
        replace(context, task=replace(handle.task, has_device_job=True))
    )
    assert not await broker.available(
        replace(context, task=replace(handle.task, scope_id="group:foreign"))
    )
    alias = entry.definition.name
    action = CallRef("opaque-private-id", alias, '{"item":"private argument"}')
    if case == "duplicate":
        action = replace(action, arguments='{"item":"private argument","item":"other"}')
    model = ScriptedModel(
        [
            ModelReply("", (action,), "fixture", reasoning="Read the private argument."),
            ModelReply("done", (), "fixture"),
        ]
    )
    service = TaskService(tasks, clock, ids, eager_start=False)

    async def execute(handle):
        # A fresh runtime on each wake cannot depend on unsealed in-process state.
        runtime = AgentRuntime(
            model=model,
            tasks=tasks,
            service=service,
            registry=ToolRegistry(),
            clock=clock,
            permissions=ToolPermissions(engine, access, clock, ids, 600),
            read_external=isolate,
            connectors=broker.available,
        )
        return [event async for event in runtime.execute(handle)]

    if case == "crash":
        with pytest.raises(asyncio.CancelledError):
            await execute(handle)
        await service.pause(ALICE, task_id)
        await service.resume(ALICE, task_id)
        retry = await tasks.start_next(ALICE, bot_id, ids(), clock.now(), user_limit=2)
        assert retry
        run_id = retry.id
        handle = await claim()
    trace = await execute(handle)
    assert not await tasks.get_run(BOB, run_id)
    if ask:
        waiting = await tasks.get_run(ALICE, run_id)
        assert waiting and waiting.status == "waiting" and not peer.methods
        assert waiting.checkpoint["connector_pending"] == alias
        aid = UUID(str(waiting.checkpoint["approval_id"]))
        review = await access.get(ALICE, aid)
        assert review and review.review and review.review.action["one_time"] is True
        assert not await access.get(BOB, aid)
        assert not await access.take_invocation(BOB, handle.run, aid, clock.now())
        assert "private argument" not in repr((review, waiting.checkpoint, trace))
        if stores:
            async with stores.tenant_transaction(ALICE) as conn:
                sealed = await conn.fetchval(
                    "SELECT invocation FROM public.approvals WHERE id=$1", aid
                )
                assert sealed and "private argument" not in str(sealed)
        await access.decide(ALICE, aid, case != "deny", False, ids(), clock.now())
        if case == "revoke":
            await bindings.revoke(ALICE, bot_id, cid, if_grant_id=grant.grant_id)
        if case == "replace":
            await bindings.bind(
                ALICE, bot_id, cid, connector_version=2, if_grant_id=grant.grant_id, tools=("read",)
            )
        await service.move(ALICE, task_id, Transition("running"))
        handle = await claim()
        trace.extend(await execute(handle))
        if case == "approve":
            assert not await access.take_invocation(ALICE, handle.run, aid, clock.now())
    final = await tasks.get_run(ALICE, run_id)
    assert final
    if case in ("allow", "approve"):
        assert final.status == "done" and len(model.calls) == 2
        assert f"connector:{cid}" in final.tainted_by
        assert len(isolated) == 1
        assert any(
            m.trust == "untrusted" and "isolated facts" in m.content
            for m in model.calls[1].messages
        )
        assert trace[-2].trust == "untrusted"
    else:
        assert final.status == "failed" and final.error_code == "connector_unavailable"
        assert not isolated and len(model.calls) == 1
        if case in ("unknown", "crash"):
            assert final.checkpoint["in_flight_tool"] == alias
            assert len(model.calls) == 1
        elif case != "withdraw":
            assert not peer.methods
    if case in ("allow", "approve", "unknown", "crash", "withdraw"):
        assert peer.sent == [{"name": "read", "arguments": {"item": "private argument"}}]
    else:
        assert not peer.sent
    visible = repr((trace, final, await events.list(ALICE), caplog.text))
    for private in (
        "private argument",
        "private peer response",
        "opaque-private-id",
        "fake-bearer",
        "peer.example",
        "remote description",
        "external content",
    ):
        assert private not in visible
        assert private not in repr([call.tools for call in model.calls])
    assert "private argument" not in repr(model.calls)
    assert not any(message.reasoning for call in model.calls for message in call.messages)


@pytest.mark.integration
@pytest.mark.parametrize("world", ["postgres"], indirect=True)
async def test_gateway_approval_wake_and_isolated_read(
    world: World, stores: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise real composition, context compilation, wake, approval and dispatch."""
    _, run, _, _, _, _, _, grant = await _start(world, stores, ask=True)
    assert stores.action_keys
    app = FastAPI()
    state = app.state
    state.supervision_clock = world.clock
    state.supervision_ids = world.id
    state.task_user_limit = 3
    state.approval_seconds = 300
    state.local_background_models = True
    state.embedding_model = "BAAI/bge-m3"
    state.embedder = None
    state.action_permissions = True
    state.credential_cipher = CredentialCipher(stores.action_keys)
    peer = state.connector_transport = Peer()
    state.model_router = AsyncMock()
    state.model_router.context_budget.return_value = ((32768,), 3.0)
    state.model_router.embed.side_effect = EmbeddingNotConfigured
    chat, extraction = [], []

    async def stream(self, ctx, call):
        assert ctx.user_id == ALICE.user_id
        if call.background:
            extraction.append(call)
            reply = ModelReply('{"facts":["isolated fact"]}', (), "sim")
        elif not chat:
            chat.append(call)
            (tool,) = [tool for tool in call.tools if tool.name.startswith("connector_")]
            action = CallRef("id", tool.name, '{"item":"approved input"}')
            reply = ModelReply("", (action,), "sim")
        else:
            chat.append(call)
            reply = ModelReply("done", (), "sim")
        yield ModelPiece("done", reply=reply)

    monkeypatch.setattr(RouterCaller, "stream", stream)
    supervisor = _supervisor(app, stores)
    await supervisor.dispatch(ALICE, run)
    await supervisor.wait_idle()
    waiting = await world.tasks.get_run(ALICE, run.id)
    assert waiting and waiting.status == "waiting" and not peer.methods
    aid = UUID(str(waiting.checkpoint["approval_id"]))
    ledger = PostgresDeviceAccessStore(stores, world.clock)
    pending = await ledger.get(ALICE, aid)
    assert pending and pending.review
    assert (
        pending.review.expires_at - pending.created_at
    ).total_seconds() == state.approval_seconds
    assert await supervisor.decide_approval(BOB, aid, "once") is None
    assert await supervisor.decide_approval(ALICE, aid, "always") is None
    assert await supervisor.decide_approval(ALICE, aid, "once")
    await supervisor.wait_idle()
    assert await supervisor.decide_approval(ALICE, aid, "once") is None
    final = await world.tasks.get_run(ALICE, run.id)
    assert final and final.status == "done"
    assert final.lease_epoch == waiting.lease_epoch + 1
    assert f"connector:{grant.connector_id}" in final.tainted_by
    assert peer.sent == [{"name": "read", "arguments": {"item": "approved input"}}]
    assert len(chat) == 2 and "isolated fact" in repr(chat[1].messages)
    assert "external content" not in repr(chat)
    assert "approved input" not in repr((chat, waiting, final, await world.events.list(ALICE)))
    assert any("external content" in repr(call.messages) for call in extraction)
    assert all(not call.tools for call in extraction)
