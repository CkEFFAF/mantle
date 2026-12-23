"""Bots work on devices only inside granted folders, and ask the owner otherwise."""

import base64
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent import AgentRuntime
from mantle.runtime.devices import (
    DeviceOffline,
    DeviceView,
    InvokeOutcome,
    LogSink,
    build_device_tools,
)
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import CallRef, ModelReply
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.supervisor import (
    APPROVE_ALWAYS,
    APPROVE_ONCE,
    DENY,
    Supervisor,
    conversation_history,
)
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import ToolContext, ToolRegistry
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.conversations_protocol import (
    Conversation,
    ConversationDraft,
    Message,
    MessageDraft,
    validate_content,
)
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.device_access_protocol import (
    FolderGrant,
    InvalidPath,
    covers,
    normal_path,
)
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskFilter

ALICE = TenantContext(UUID(int=4401))
BOB = TenantContext(UUID(int=4402))
BOT = UUID(int=4410)
LAPTOP = UUID(int=4420)
START = datetime(2026, 12, 10, 12, tzinfo=UTC)


@dataclass(slots=True)
class FakeBridge:
    online: bool = True
    intents: list[tuple[UUID, UUID, str, int]] = field(default_factory=list)
    calls: list[tuple[str, dict[str, JsonValue]]] = field(default_factory=list)

    async def owned(self, ctx: TenantContext, device_id: UUID) -> DeviceView | None:
        return next((d for d in await self.devices(ctx) if d.id == device_id), None)

    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        if ctx != ALICE:
            return []
        return [
            DeviceView(
                LAPTOP, "Laptop", self.online, frozenset({"invoke.v1", "shell", "agents.v1"})
            )
        ]

    async def invoke(
        self,
        ctx: TenantContext,
        device_id: UUID,
        op: str,
        args: dict[str, JsonValue],
        *,
        run_id: UUID,
        timeout_s: float,
        on_log: LogSink | None = None,
        lease_epoch: int | None = None,
    ) -> InvokeOutcome:
        if not self.online:
            raise DeviceOffline
        self.calls.append((op, args))
        if op == "shell.exec":
            data: JsonValue = {
                "exit_code": 0,
                "timed_out": False,
                "duration_s": 0.1,
                "stdout_tail": "3 tests passed\n",
                "stderr_tail": "",
            }
        else:
            data = {"data": base64.b64encode(b"hello").decode(), "eof": True, "offset": 0}
        return InvokeOutcome(True, data)


@dataclass(slots=True)
class World:
    supervisor: Supervisor
    model: ScriptedModel
    bridge: FakeBridge
    access: InMemoryDeviceAccessStore
    tasks: InMemoryTaskStore
    conversations: InMemoryConversationStore
    conversation: Conversation
    clock: FakeClock
    counter: int = 0x01900000_0000_7000_8000_000000500000

    def id(self) -> UUID:
        self.counter += 1
        return UUID(int=self.counter)

    async def say(self, text: str) -> Message:
        self.clock.advance(timedelta(seconds=1))
        content, plain = validate_content([{"type": "text", "text": text}])
        draft = MessageDraft(
            self.id(), self.conversation.id, "user", ALICE.user_id, "user", content, plain
        )
        return await self.conversations.post(ALICE, draft, self.clock.now())

    async def bot_messages(self) -> list[Message]:
        page = await self.conversations.messages(ALICE, self.conversation.id, limit=200)
        return [m for m in page if m.author_kind == "bot"]


def _call(name: str, args: dict[str, object]) -> ModelReply:
    return ModelReply("", (CallRef("c0", name, json.dumps(args)),), "sim-chat")


RUN_TESTS = {"device": "Laptop", "command": "pytest -q", "cwd": "/home/me/project"}


async def _world(replies: list[ModelReply | None], *, m5: bool = False, ledger=None) -> World:
    clock = FakeClock(START)
    events = InMemoryEventLog(clock)
    root = f"user:{ALICE.user_id}"
    bots = InMemoryBotStore(events)
    await bots.create(ALICE, BotDraft(BOT, "helper", "Helper", "#4f46e5", sample_template()), START)
    tasks = InMemoryTaskStore(events, lambda ctx, bot: (3, "active") if bot == BOT else None)
    conversations = InMemoryConversationStore(
        events, lambda ctx, bot: bot == BOT, lambda ctx, scope: scope.startswith(root)
    )
    counter = iter(range(10_000, 99_999))

    def ids() -> UUID:
        return UUID(int=0x01900000_0000_7000_8000_000000000000 + next(counter))

    def owns(ctx: TenantContext, thing: UUID) -> bool:
        return ctx == ALICE and thing in (LAPTOP, BOT)

    access = InMemoryDeviceAccessStore(owns, bots)
    gate = (
        ToolPermissions(PermissionEngine(bots, events, clock), access, clock, ids, 60)
        if m5
        else None
    )
    bridge = FakeBridge()
    service = TaskService(tasks, clock, ids)
    model = ScriptedModel(replies)

    async def record(call: ToolContext, device: UUID, op: str) -> None:
        bridge.intents.append((call.bot.id, device, op, len(bridge.calls)))

    runtime = AgentRuntime(
        permissions=gate,
        model=model,
        tasks=tasks,
        service=service,
        registry=ToolRegistry(
            build_device_tools(
                bridge=bridge,
                access=access,
                clock=clock,
                ids=ids,
                before_effect=record,
                ledger=ledger,
                permissions=gate,
            )
        ),
        clock=clock,
        history=conversation_history(conversations),
    )
    supervisor = Supervisor(
        clock=clock,
        ids=ids,
        tasks=tasks,
        service=service,
        bots=bots,
        conversations=conversations,
        runtime=runtime,
        model=ScriptedModel([]),
        access=access,
    )
    conversation = await conversations.create(
        ALICE, ConversationDraft(ids(), "direct", root, None, (BOT,)), START
    )
    return World(supervisor, model, bridge, access, tasks, conversations, conversation, clock)


def test_paths_are_normalised_and_folders_cover_their_children() -> None:
    assert normal_path("/home/me/project/./src/") == "/home/me/project/src"
    assert normal_path("C:\\Users\\Me\\Work") == "c:/users/me/work"
    for bad in ("", "relative/path", "/home/me/../root", "/x\x00y"):
        with pytest.raises(InvalidPath):
            normal_path(bad)
    assert covers("/home/me/project", "/home/me/project/src")
    assert covers("/home/me/project", "/home/me/project")
    assert not covers("/home/me/project", "/home/me/project-other")


async def test_without_a_grant_the_bot_asks_and_once_means_once() -> None:
    world = await _world(
        [
            _call("device.run", RUN_TESTS),
            _call("device.run", RUN_TESTS),
            ModelReply("All 3 tests passed.", (), "sim-chat"),
        ]
    )
    message = await world.say("Run the tests on my laptop")
    await world.supervisor.handle(ALICE, world.conversation, message)
    await world.supervisor.wait_idle()

    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert (task.status, task.waiting_on) == ("waiting", "approval")
    assert world.bridge.calls == []  # Nothing ran before the owner decided.
    assert not world.bridge.intents
    (question,) = await world.bot_messages()
    block = question.content[0]
    assert block["type"] == "choice" and "pytest -q" in str(block["prompt"])
    (pending,) = await world.access.approvals(ALICE)
    assert (pending.op, pending.path, pending.message_id) == (
        "shell.exec",
        "/home/me/project",
        question.id,
    )

    decided = await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ONCE)
    assert decided is not None and decided.status == "approved"
    await world.supervisor.wait_idle()
    assert world.bridge.intents == [(BOT, LAPTOP, "shell.exec", 0)]
    assert world.bridge.calls == [
        (
            "shell.exec",
            {
                "command": "pytest -q",
                "cwd": "/home/me/project",
                "timeout_s": 600.0,
                "allowed_root": "/home/me/project",
            },
        )
    ]
    finished = await world.tasks.get(ALICE, task.id)
    assert finished is not None and finished.status == "done"
    assert (await world.bot_messages())[-1].text == "All 3 tests passed."
    assert await world.access.grants(ALICE, LAPTOP) == []  # The single use is spent.
    assert await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ONCE) is None


async def test_an_approval_received_during_publication_still_resumes_the_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = await _world(
        [
            _call("device.run", RUN_TESTS),
            _call("device.run", RUN_TESTS),
            ModelReply("Done.", (), "sim-chat"),
        ]
    )
    attach = world.access.attach_message

    async def approve_while_running(
        ctx: TenantContext, approval_id: UUID, message_id: UUID
    ) -> None:
        await attach(ctx, approval_id, message_id)
        (task,) = await world.tasks.list_tasks(ctx, TaskFilter())
        assert task.status == "running"
        decided = await world.supervisor.decide_approval(ctx, approval_id, APPROVE_ONCE)
        assert decided is not None

    monkeypatch.setattr(world.access, "attach_message", approve_while_running)
    await world.supervisor.handle(ALICE, world.conversation, await world.say("Run the tests"))
    await world.supervisor.wait_idle()
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "done"
    assert [operation for operation, _ in world.bridge.calls] == ["shell.exec"]


async def test_always_grants_the_folder_and_deny_stops_the_attempt() -> None:
    world = await _world(
        [
            _call("device.run", RUN_TESTS),
            _call("device.run", RUN_TESTS),
            ModelReply("Done.", (), "sim-chat"),
        ]
    )
    await world.supervisor.handle(ALICE, world.conversation, await world.say("Run the tests"))
    await world.supervisor.wait_idle()
    (pending,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    (grant,) = await world.access.grants(ALICE, LAPTOP)
    assert (grant.root, grant.op_class, grant.uses_left, grant.bot_id) == (
        "/home/me/project",
        "shell",
        None,
        BOT,
    )
    sub = "/home/me/project/sub"
    assert await world.access.use(ALICE, LAPTOP, "shell", sub, BOT)
    assert not await world.access.use(ALICE, LAPTOP, "files.write", sub, BOT)
    assert not await world.access.use(BOB, LAPTOP, "shell", sub, BOT)

    denied = await _world([_call("device.run", RUN_TESTS), ModelReply("Okay.", (), "sim-chat")])
    await denied.supervisor.handle(ALICE, denied.conversation, await denied.say("Run it"))
    await denied.supervisor.wait_idle()
    (ask,) = await denied.access.approvals(ALICE)
    decided = await denied.supervisor.decide_approval(ALICE, ask.id, DENY)
    assert decided is not None and decided.status == "denied"
    await denied.supervisor.wait_idle()
    assert denied.bridge.calls == []
    assert denied.bridge.intents == []
    notices = [m.text for m in await denied.bot_messages()]
    assert any("Denied" in text for text in notices)


async def test_granted_reads_run_at_once_and_offline_devices_fail_softly() -> None:
    read = {"device": "Laptop", "path": "/home/me/project/README.md"}
    world = await _world([_call("device.read", read), ModelReply("It says hello.", (), "sim-chat")])
    await world.access.grant(
        ALICE,
        FolderGrant(UUID(int=1), LAPTOP, "/home/me/project", "files.read", None, None, START),
    )
    await world.supervisor.handle(ALICE, world.conversation, await world.say("Read the README"))
    await world.supervisor.wait_idle()
    assert [op for op, _ in world.bridge.calls] == ["files.read"]
    assert (await world.bot_messages())[-1].text == "It says hello."
    assert await world.access.approvals(ALICE) == []

    offline = await _world(
        [_call("device.read", read), ModelReply("The laptop is offline.", (), "sim-chat")]
    )
    offline.bridge.online = False
    await offline.access.grant(
        ALICE,
        FolderGrant(UUID(int=2), LAPTOP, "/home/me", "files.read", None, None, START),
    )
    await offline.supervisor.handle(ALICE, offline.conversation, await offline.say("Read it"))
    await offline.supervisor.wait_idle()
    assert offline.bridge.calls == []
    assert (await offline.bot_messages())[-1].text == "The laptop is offline."


async def test_m5_existing_grant_cannot_answer_a_policy_question() -> None:
    changed = {**RUN_TESTS, "timeout_s": 5}
    world = await _world(
        [
            _call("device.run", RUN_TESTS),
            _call("device.run", changed),
            ModelReply("Done", (), "sim"),
        ],
        m5=True,
    )
    await world.access.grant(
        ALICE, FolderGrant(UUID(int=1), LAPTOP, "/home", "shell", BOT, None, START)
    )
    message = await world.say("Run the tests")
    await world.supervisor.handle(ALICE, world.conversation, message)
    await world.supervisor.wait_idle()
    (first,) = await world.access.approvals(ALICE)
    assert first.review and first.review.action["class"] == "device.exec"
    assert not world.bridge.calls
    assert await world.supervisor.decide_approval(ALICE, first.id, APPROVE_ONCE)
    await world.supervisor.wait_idle()
    (second,) = await world.access.approvals(ALICE)
    assert second.review and second.id != first.id and len(world.bridge.calls) == 1
    assert first.detail["fingerprint"] != second.detail["fingerprint"]
    await world.supervisor.reconcile_approval(ALICE, first.id)
    assert len(world.bridge.calls) == 1
    assert await world.supervisor.decide_approval(ALICE, second.id, APPROVE_ONCE)
    await world.supervisor.wait_idle()
    assert len(world.bridge.calls) == 2 and world.bridge.calls[1][1]["timeout_s"] == 5
    assert not await world.access.approvals(ALICE)


async def test_m5_expiration_fails_only_the_waiting_run() -> None:
    world = await _world([_call("device.run", RUN_TESTS)], m5=True)
    message = await world.say("Run the tests")
    await world.supervisor.handle(ALICE, world.conversation, message)
    await world.supervisor.wait_idle()
    (pending,) = await world.access.approvals(ALICE)
    world.clock.advance(timedelta(seconds=60))
    assert not await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ONCE)
    await world.supervisor.reconcile_approval(ALICE, pending.id)
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "failed" and not world.bridge.calls
    assert not await world.access.approvals(ALICE)


async def test_agent_tool_binds_worktree_and_uses_the_same_ledger() -> None:
    from mantle.substrate.agents_fakes import InMemoryAgentStore
    from mantle.substrate.agents_protocol import Adapter
    from mantle.substrate.device_access_protocol import FolderGrant

    store = InMemoryAgentStore(lambda ctx, d: d == LAPTOP, lambda ctx, s: ctx == ALICE)
    await store.refresh(
        ALICE, LAPTOP, [Adapter(UUID(int=1010), "editor", "acp", None, "ok", True, START)], START
    )
    args = {"device": "Laptop", "agent": "editor", "cwd": "/home/me/project", "prompt": "Test"}
    world = await _world(
        [_call("device.agent", args), ModelReply("done", (), "sim-chat")], ledger=store
    )
    await world.access.grant(
        ALICE, FolderGrant(UUID(int=1011), LAPTOP, "/home/me", "agent", None, None, START)
    )
    await world.supervisor.handle(ALICE, world.conversation, await world.say("Use editor"))
    await world.supervisor.wait_idle()
    (session,) = await store.sessions(ALICE, LAPTOP)
    assert session.status == "done"
    assert world.bridge.calls[0][1]["session_key"] == session.id.hex


async def test_limited_bot_reaches_only_its_devices_and_loses_switched_off_tools() -> None:
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from mantle.runtime.tools import ToolError

    views = [DeviceView(UUID(int=n), f"host-{n}", True, frozenset()) for n in (1, 2)]
    tools = build_device_tools(
        bridge=SimpleNamespace(devices=AsyncMock(return_value=views)),  # type: ignore[arg-type]
        access=AsyncMock(),
        clock=FakeClock(START),
        ids=AsyncMock(),
        before_effect=AsyncMock(),
    )
    registry = ToolRegistry(tools)
    bot = SimpleNamespace(allowed_devices=[UUID(int=2)], home_device=UUID(int=2))
    call = SimpleNamespace(tenant=ALICE, bot=bot, check_run=None)
    listing = registry.get("devices.list")
    reading = registry.get("device.read")
    assert listing and reading
    text = (await listing.handler(call, {})).content  # type: ignore[arg-type]
    assert "host-1" not in text and "preferred" in text
    with pytest.raises(ToolError, match="No such device"):
        await reading.handler(call, {"device": "host-1", "path": "/a"})  # type: ignore[arg-type]
    store, template = InMemoryBotStore(InMemoryEventLog(FakeClock(START))), sample_template()
    made = await store.create(
        ALICE, BotDraft(BOT, "limited", "Limited", "#112233", template), START
    )
    assert "device.run" in {t.name for t in registry.for_bot(made)}
    off = replace(made, tools=[*made.tools, "-device.run"])
    assert "device.run" not in {t.name for t in registry.for_bot(off)}
