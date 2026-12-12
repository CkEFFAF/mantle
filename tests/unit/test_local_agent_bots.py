"""A bot whose runtime is a coding agent on a device: approval, streaming, sessions."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import JsonValue

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent import AgentRuntime
from mantle.runtime.devices import DeviceOffline, DeviceView, InvokeOutcome, LogSink
from mantle.runtime.external import ExternalRuntime, RuntimeSelector
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.supervisor import APPROVE_ALWAYS, DENY, Supervisor, conversation_history
from mantle.runtime.tasks import TaskService
from mantle.runtime.tools import ToolRegistry
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.conversations_protocol import (
    Conversation,
    ConversationDraft,
    Message,
    MessageDraft,
    validate_content,
)
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskFilter

ALICE = TenantContext(UUID(int=4601))
BOT = UUID(int=4610)
LAPTOP = UUID(int=4620)
START = datetime(2026, 12, 10, 12, tzinfo=UTC)
RUNTIME: dict[str, JsonValue] = {
    "kind": "acp",
    "device_id": str(LAPTOP),
    "agent": "claude",
    "cwd": "/home/me/project",
}


@dataclass(slots=True)
class AgentDevice:
    online: bool = True
    prompts: list[dict[str, JsonValue]] = field(default_factory=list)

    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        return [DeviceView(LAPTOP, "Laptop", self.online, frozenset({"invoke.v1", "acp"}))]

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
        assert op == "agent.run" and on_log is not None
        assert lease_epoch is not None
        self.prompts.append(args)
        number = len(self.prompts)
        await on_log(
            "info", json.dumps({"acp": "tool", "title": "Read main.py", "status": "pending"})
        )
        for piece in (f"Answer {number}: ", "done."):
            await on_log("info", json.dumps({"acp": "text", "text": piece}))
        return InvokeOutcome(
            True,
            {"stop_reason": "end_turn", "text": f"Answer {number}: done.", "session_id": "sess-1"},
        )


@dataclass(slots=True)
class World:
    supervisor: Supervisor
    device: AgentDevice
    access: InMemoryDeviceAccessStore
    tasks: InMemoryTaskStore
    conversations: InMemoryConversationStore
    conversation: Conversation
    clock: FakeClock
    counter: int = 0x01900000_0000_7000_8000_000000600000

    def id(self) -> UUID:
        self.counter += 1
        return UUID(int=self.counter)

    async def say(self, text: str) -> Message:
        self.clock.advance(timedelta(seconds=1))
        content, plain = validate_content([{"type": "text", "text": text}])
        draft = MessageDraft(
            self.id(), self.conversation.id, "user", ALICE.user_id, "user", content, plain
        )
        message = await self.conversations.post(ALICE, draft, self.clock.now())
        await self.supervisor.handle(ALICE, self.conversation, message)
        await self.supervisor.wait_idle()
        return message

    async def bot_messages(self) -> list[Message]:
        page = await self.conversations.messages(ALICE, self.conversation.id, limit=200)
        return [m for m in page if m.author_kind == "bot"]


async def _world() -> World:
    clock = FakeClock(START)
    events = InMemoryEventLog(clock)
    root = f"user:{ALICE.user_id}"
    bots = InMemoryBotStore(events)
    await bots.create(ALICE, BotDraft(BOT, "coder", "Coder", "#4f46e5", sample_template()), START)
    await bots.update(ALICE, BOT, BotChanges(runtime=RUNTIME), None, START)
    tasks = InMemoryTaskStore(events, lambda ctx, bot: (3, "active") if bot == BOT else None)
    conversations = InMemoryConversationStore(
        events, lambda ctx, bot: bot == BOT, lambda ctx, scope: scope.startswith(root)
    )
    counter = iter(range(10_000, 99_999))

    def ids() -> UUID:
        return UUID(int=0x01900000_0000_7000_8000_000000000000 + next(counter))

    access = InMemoryDeviceAccessStore(lambda ctx, thing: thing in (LAPTOP, BOT))
    device = AgentDevice()
    service = TaskService(tasks, clock, ids)
    history = conversation_history(conversations)
    native = AgentRuntime(
        model=ScriptedModel([]),
        tasks=tasks,
        service=service,
        registry=ToolRegistry([]),
        clock=clock,
        history=history,
    )
    external = ExternalRuntime(
        bridge=device,
        access=access,
        tasks=tasks,
        service=service,
        clock=clock,
        ids=ids,
        history=history,
    )
    supervisor = Supervisor(
        clock=clock,
        ids=ids,
        tasks=tasks,
        service=service,
        bots=bots,
        conversations=conversations,
        runtime=RuntimeSelector(native, external),
        model=ScriptedModel([]),
        access=access,
    )
    conversation = await conversations.create(
        ALICE, ConversationDraft(ids(), "direct", root, None, (BOT,)), START
    )
    return World(supervisor, device, access, tasks, conversations, conversation, clock)


async def test_a_local_agent_bot_asks_once_then_streams_and_keeps_its_session() -> None:
    world = await _world()
    await world.say("Fix the failing test")
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert (task.status, task.waiting_on) == ("waiting", "approval")
    assert world.device.prompts == []
    (question,) = await world.bot_messages()
    assert "claude agent in /home/me/project on Laptop" in question.text
    assert (question.trust, question.provenance["ref"]) == ("untrusted", f"device:{LAPTOP}")

    (pending,) = await world.access.approvals(ALICE)
    assert (pending.op, pending.op_class, pending.path) == (
        "agent.run",
        "agent",
        "/home/me/project",
    )
    await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    (first,) = world.device.prompts
    assert first["cwd"] == "/home/me/project" and "session_id" not in first
    assert "Fix the failing test" in str(first["prompt"])
    reply = (await world.bot_messages())[-1]
    assert (reply.text, reply.status) == ("Answer 1: done.", "complete")
    done = await world.tasks.get(ALICE, task.id)
    assert done is not None and done.status == "done"
    (run,) = await world.tasks.runs(ALICE, task.id)
    assert run.checkpoint.get("acp_session") == "sess-1"
    assert reply.trust == "untrusted"
    assert reply.provenance == {"kind": "agent", "ref": f"run:{run.id}", "bot_id": str(run.bot_id)}
    assert run.tainted_by == (f"device:{pending.device_id}", f"message:{question.id}")

    await world.say("Now add a test for the edge case")
    second = world.device.prompts[-1]
    assert second["session_id"] == "sess-1"  # The same agent session continues.
    assert second["prompt"] == "Now add a test for the edge case"
    assert (await world.bot_messages())[-1].text == "Answer 2: done."
    assert len(await world.access.approvals(ALICE, status=None)) == 1  # Asked only once.


async def test_denial_ends_an_external_agent_task() -> None:
    world = await _world()
    await world.say("Run the agent")
    (approval,) = await world.access.approvals(ALICE)
    decided = await world.supervisor.decide_approval(ALICE, approval.id, DENY)
    assert decided is not None
    await world.supervisor.wait_idle()
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "cancelled"
    assert world.device.prompts == []
    assert await world.access.approvals(ALICE) == []


async def test_an_offline_device_makes_the_task_wait() -> None:
    world = await _world()
    from mantle.substrate.device_access_protocol import FolderGrant

    await world.access.grant(
        ALICE, FolderGrant(UUID(int=1), LAPTOP, "/home/me", "agent", None, None, START)
    )
    world.device.online = False
    await world.say("Run the agent")
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert (task.status, task.waiting_on) == ("waiting", "device")
    assert world.device.prompts == []
    notice = (await world.bot_messages())[-1]
    assert "Laptop is offline" in notice.text
    assert (notice.trust, notice.provenance["ref"]) == ("untrusted", f"device:{LAPTOP}")
