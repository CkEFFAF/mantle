"""A bot whose runtime is a coding agent on a device: approval, streaming, sessions."""

import asyncio
import json
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.context.protocol import CompileRequest, ContextPiece, KnowledgeBoundary
from mantle.context.service import TokenEstimator
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.gateway.agent_briefs import AgentBriefs
from mantle.runtime.agent import AgentRuntime
from mantle.runtime.devices import DeviceOffline, DeviceView, InvokeOutcome, LogSink
from mantle.runtime.external import AgentBrief, ExternalRuntime, PrepareBriefs, RuntimeSelector
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import ModelReply
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.supervisor import (
    APPROVE_ALWAYS,
    APPROVE_ONCE,
    DENY,
    RouteDecision,
    Supervisor,
    conversation_history,
    followed_history,
)
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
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
from mantle.substrate.tasks_protocol import TaskDraft, TaskFilter
from mantle.trust.reader import QuarantinedReader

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
    inventory: bool = False
    on_prompt: object = None
    briefs: bool = False
    load_success: bool = True
    prompts: list[dict[str, JsonValue]] = field(default_factory=list)
    access: InMemoryDeviceAccessStore | None = None
    requests: tuple[str, ...] = ()
    """Permission requests the agent makes; the device waits only for the first."""
    asks: tuple[str, str] = ("Edit notes.md", "edit")
    answers: list[str] = field(default_factory=list)
    reports: list[dict[str, JsonValue]] = field(default_factory=list)
    files: list[JsonValue] = field(default_factory=list)
    fail: bool = False
    also: tuple[UUID, ...] = ()
    used: list[UUID] = field(default_factory=list)

    opened: int = 0

    def _new_session(self) -> str:
        self.opened += 1
        return f"sess-{self.opened}"

    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        features = {"invoke.v1", "acp"}
        if self.inventory:
            features.add("agents.v1")
        if self.briefs:
            features.update(("brief.v1", "call.v1"))
        more = [DeviceView(d, "VPS", True, frozenset(features)) for d in self.also]
        return [DeviceView(LAPTOP, "Laptop", self.online, frozenset(features)), *more]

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
        self.used.append(device_id)
        if callable(self.on_prompt):
            await self.on_prompt(run_id)
        number = len(self.prompts)
        await on_log(
            "info", json.dumps({"acp": "tool", "title": "Read main.py", "status": "pending"})
        )
        for index, request in enumerate(self.requests):
            await on_log("info", json.dumps({"acp": "text", "text": "Editing. "}))
            report = {
                "acp": "permission",
                "request": request,
                "title": self.asks[0],
                "kind": self.asks[1],
                "paths": ["/home/me/project/notes.md"] if self.asks[1] == "edit" else [],
                "detail": '{"file_path": "notes.md"}',
            }
            await on_log("info", json.dumps(report))
            if index == 0 and self.access is not None:
                while True:
                    found = await self.access.agent_request(ctx, run_id, request)
                    if found is not None and found.status != "pending":
                        self.answers.append(found.status)
                        break
                    await asyncio.sleep(0)
        for piece in (f"Answer {number}: ", "done."):
            await on_log("info", json.dumps({"acp": "text", "text": piece}))
        for report in self.reports:
            await on_log("info", json.dumps(report))
        if self.fail:
            return InvokeOutcome(False, None, "timeout", "The agent did not finish in time")
        return InvokeOutcome(
            True,
            {
                **({"files": self.files} if self.files else {}),
                "stop_reason": "end_turn",
                "text": f"Answer {number}: done.",
                "session_id": args.get("session_id") or self._new_session(),
                "usage": {"input_tokens": 17, "output_tokens": 11},
                "resumed": bool(args.get("session_id")) and self.load_success,
            },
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

    async def say(self, text: str, *, reply_to: UUID | None = None) -> Message:
        self.clock.advance(timedelta(seconds=1))
        content, plain = validate_content([{"type": "text", "text": text}])
        draft = MessageDraft(
            self.id(),
            self.conversation.id,
            "user",
            ALICE.user_id,
            "user",
            content,
            plain,
            reply_to=reply_to,
        )
        message = await self.conversations.post(ALICE, draft, self.clock.now())
        await self.supervisor.handle(ALICE, self.conversation, message)
        await self.supervisor.wait_idle()
        return message

    async def bot_messages(self) -> list[Message]:
        page = await self.conversations.messages(ALICE, self.conversation.id, limit=200)
        return [m for m in page if m.author_kind == "bot"]


RESEARCH = f"user:{ALICE.user_id}/domain:research/project:vision"


async def _world(
    prepare: PrepareBriefs | None = None,
    *,
    m5: bool = False,
    deny_edits: bool = False,
    full_trust: bool = False,
    mode: dict[str, JsonValue] | None = None,
    ledger=None,
    questions=None,
    records=None,
    tool=None,
    approval_wait_s=0.0,
    research: bool = False,
    research_member: bool = True,
    runtime: dict[str, JsonValue] = RUNTIME,
    classifier: list[ModelReply | None] | None = None,
) -> World:
    clock = FakeClock(START)
    events = InMemoryEventLog(clock)
    root = f"user:{ALICE.user_id}"
    bots = InMemoryBotStore(events)
    template = sample_template()
    if records:
        template.tools.append("records.write")
    projects = (RESEARCH,) if research and research_member else ()
    await bots.create(
        ALICE, BotDraft(BOT, "coder", "Coder", "#4f46e5", template, projects=projects), START
    )
    await bots.update(ALICE, BOT, BotChanges(runtime=runtime), None, START)
    if deny_edits:
        await bots.update(
            ALICE,
            BOT,
            BotChanges(
                permission_mode={
                    "preset": "custom",
                    "rules": [{"class": "files.write", "decision": "deny"}],
                }
            ),
            None,
            START,
        )
    if mode is not None:
        await bots.update(ALICE, BOT, BotChanges(permission_mode=mode), None, START)
    if full_trust:
        await bots.set_full_trust(ALICE, BOT, True, START)
    tasks = InMemoryTaskStore(events, lambda ctx, bot: (3, "active") if bot == BOT else None)
    conversations = InMemoryConversationStore(
        events, lambda ctx, bot: bot == BOT, lambda ctx, scope: scope.startswith(root)
    )
    counter = iter(range(10_000, 99_999))

    def ids() -> UUID:
        return UUID(int=0x01900000_0000_7000_8000_000000000000 + next(counter))

    device = AgentDevice()
    access = InMemoryDeviceAccessStore(
        lambda ctx, thing: thing in (LAPTOP, BOT, *device.also), bots
    )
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
    resume = None
    if records:
        from unittest.mock import AsyncMock

        from mantle.runtime.agent_tools import AgentToolCalls
        from mantle.runtime.core_tools import build_core_tools

        registry = ToolRegistry(
            build_core_tools(
                memory=AsyncMock(),
                refs=AsyncMock(),
                records=records,
                tasks=tasks,
                clock=clock,
                ids=ids,
            )
        )
        if tool:
            registry.register(tool)
        asks = (
            (tool.name, {})
            if tool
            else ("records.put", {"type": "note", "body": {"text": "private first draft"}})
        )
        gate = ToolPermissions(
            PermissionEngine(bots, events, clock), access, clock, ids, 600, records=records
        )
        calls = AgentToolCalls(
            registry,
            tasks,
            bots,
            clock,
            events.unit_of_work,
            permissions=gate,
            access=access,
            questions=questions,
            approval_wait_s=approval_wait_s,
        )
        resume = calls.resume

        async def request_write(run_id):
            device.on_prompt = None
            run = await tasks.get_run(ALICE, run_id)
            result = await calls.call(
                ALICE,
                LAPTOP,
                run_id,
                run.lease_epoch,
                "mantle." + asks[0],
                asks[1],
            )
            assert result.ok
            if "paused" not in result.content:
                return  # Answered in time, so the agent finishes its turn.
            async with asyncio.timeout(3):
                await asyncio.Event().wait()

        device.on_prompt = request_write
    external = ExternalRuntime(
        resume_mcp=resume,
        ledger=ledger,
        questions=questions,
        bridge=device,
        access=access,
        tasks=tasks,
        service=service,
        clock=clock,
        ids=ids,
        history=history,
        followed=followed_history(conversations, tasks),
        prepare_briefs=prepare,
        permissions=ToolPermissions(PermissionEngine(bots, events, clock), access, clock, ids, 10)
        if m5
        else None,
    )
    supervisor = Supervisor(
        clock=clock,
        ids=ids,
        tasks=tasks,
        service=service,
        bots=bots,
        conversations=conversations,
        runtime=RuntimeSelector(native, external),
        model=ScriptedModel(classifier or []),
        access=access,
    )
    draft = (
        ConversationDraft(ids(), "project", RESEARCH, None, (BOT,))
        if research
        else ConversationDraft(ids(), "direct", root, None, (BOT,))
    )
    conversation = await conversations.create(ALICE, draft, START)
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


async def test_the_chosen_model_goes_with_every_turn() -> None:
    world = await _world(runtime={**RUNTIME, "model": "haiku", "effort": "low"})
    await world.say("Sort the notes")
    (pending,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    (sent,) = world.device.prompts
    assert (sent["model"], sent["effort"]) == ("haiku", "low")


def _verdict(decision: str, task_id: UUID | None = None) -> ModelReply:
    answer = {"decision": decision, "task_id": str(task_id) if task_id else None}
    return ModelReply(json.dumps({**answer, "confidence": 0.95}), (), "sim-classify")


@pytest.mark.parametrize("briefs", (False, True))
async def test_each_topic_keeps_its_own_agent_session(briefs: bool) -> None:
    async def prepare(handle, query, sent):  # noqa: ANN001, ANN202
        return AgentBrief("", frozenset()), None if sent is None else AgentBrief("", frozenset())

    verdicts: list[ModelReply | None] = [_verdict("new_task")]
    world = await _world(prepare if briefs else None, classifier=verdicts)
    world.device.briefs = briefs
    await world.say("Fix the failing test")
    (approval,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, approval.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    (first,) = await world.tasks.list_tasks(ALICE, TaskFilter())

    await world.say("Write the release notes")
    other = world.device.prompts[-1]
    assert "session_id" not in other and "failing test" not in str(other)

    # Back to the first topic: its session, not the latest one.
    said = next(m for m in await world.bot_messages() if m.task_id == first.id)
    await world.say("Also cover the edge case", reply_to=said.id)
    back = world.device.prompts[-1]
    assert back["session_id"] == "sess-1" and back["prompt"] == "Also cover the edge case"
    assert "Fix the failing test" in str(back["fallback_prompt"])
    assert "release notes" not in str(back)

    # A changed bot cannot reuse the session, so the new one is told what was said.
    bots = world.supervisor._bots
    await bots.update(ALICE, BOT, BotChanges(instructions="Be brief"), None, world.clock.now())
    last = (await world.bot_messages())[-1]
    await world.say("And document it", reply_to=last.id)
    fresh = world.device.prompts[-1]
    assert "session_id" not in fresh and "release notes" not in str(fresh)
    for text in ("Fix the failing test", "Also cover the edge case", "And document it"):
        assert text in str(fresh["prompt"])


async def test_a_resumed_session_hears_what_the_built_in_model_said_meanwhile() -> None:
    world = await _world()
    await world.say("Fix the failing test")
    (approval,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, approval.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    await world.say("Is it flaky?")
    stood_in = (await world.tasks.list_tasks(ALICE, TaskFilter()))[0]
    (run,) = await world.tasks.runs(ALICE, stood_in.id)
    # As if the built-in model had answered this one: no agent session, and the marker.
    owner, saved = world.tasks._runs[run.id]
    world.tasks._runs[run.id] = (owner, replace(saved, checkpoint={}))
    owner, task = world.tasks._tasks[stood_in.id]
    marked = replace(task, progress={"executor_fallback": {"to": "native"}})
    world.tasks._tasks[stood_in.id] = (owner, marked)
    await world.say("Then make it stable")
    sent = world.device.prompts[-1]
    assert sent["session_id"] == "sess-1"
    assert "Is it flaky?" in str(sent["prompt"]) and "Answer 2: done." in str(sent["prompt"])


async def test_tasks_nobody_placed_keep_the_latest_agent_session() -> None:
    world = await _world()
    await world.say("Fix the failing test")
    (approval,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, approval.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    chat = world.conversation.id
    draft = TaskDraft(world.id(), BOT, "Nightly check", {}, conversation_id=chat)
    await world.tasks.create(ALICE, draft, world.clock.now())
    await world.supervisor.start_after_route(ALICE, RouteDecision("new_task", BOT))
    await world.supervisor.wait_idle()
    assert world.device.prompts[-1]["session_id"] == "sess-1"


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


async def test_scoped_briefs_follow_actual_load_outcome_with_bounded_deltas() -> None:
    source = AsyncMock()
    bots = AsyncMock()
    traces = AsyncMock()
    traces.save.return_value = True
    prepared = []
    root = f"user:{ALICE.user_id}"
    profile = ContextPiece(
        UUID(int=12),
        root,
        "profile",
        "My display name",
        "memory:p",
        "trusted",
        START,
        tier="confirmed",
    )
    fact = ContextPiece(
        UUID(int=13),
        root,
        "fact",
        "Deployment checklist version A",
        "memory:a",
        "internal",
        START,
        text_rank=1,
        similarity=0.95,
    )
    new = replace(
        fact,
        id=UUID(int=14),
        source="memory:b",
        text="Deployment new </external> criteria",
        trust="untrusted",
    )
    other = replace(
        fact, id=UUID(int=15), scope_id=root + "/project:other", text="private other project"
    )
    large = replace(fact, id=UUID(int=16), text="Deployment " + "大" * 800)
    choices = [fact, other]

    async def prepare(handle, query, seen):
        prepared.append(seen)
        bots.get.return_value = handle.bot
        source.prepare.return_value = CompileRequest(
            KnowledgeBoundary(ALICE.user_id, handle.bot.scope_id, ()),
            START,
            "Role rules",
            query,
            8192,
            0,
            candidates=tuple(choices),
            profile=(profile,),
            recent=(replace(other, scope_id=root, kind="message", text="unrelated history"),),
        )
        return await AgentBriefs(
            source, bots, world.conversations, traces, world.clock, None
        ).prepare(handle, query, seen)

    world = await _world(prepare)
    world.device.briefs = True
    await world.say("Deployment checklist details")
    assert not prepared and not world.device.prompts
    (approval,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, approval.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    (first,) = world.device.prompts
    assert prepared == [None] and "session_id" not in first
    assert first["prompt"] == "Deployment checklist details"
    assert "Role rules" in first["brief"] and "My display name" in first["brief"]
    assert "version A" in first["brief"]
    assert "private other project" not in str(first) and "unrelated history" not in str(first)
    assert "conversation" not in source.prepare.await_args.kwargs
    choices.extend((new, large))
    await world.say("Deployment new criteria")
    second = world.device.prompts[-1]
    assert second["prompt"] == "Deployment new criteria" and second["session_id"] == "sess-1"
    assert prepared[-1] == {profile.id, fact.id}
    assert "Deployment checklist details" in second["fallback_prompt"]
    assert (
        "Answer 1: done." in second["fallback_prompt"] and "<external" in second["fallback_prompt"]
    )
    assert "Deployment checklist details" not in second["prompt"]
    assert "Role rules" not in second["brief"] and "version A" not in second["brief"]
    assert "new &lt;/external&gt; criteria" in second["brief"]
    assert "Role rules" in second["fallback_brief"] and "version A" in second["fallback_brief"]
    assert "大" not in second["brief"] and TokenEstimator().count(second["brief"]) <= 600
    assert [item.id for item in traces.save.await_args.args[2].blocks] == [new.id]
    choices[:] = [new]
    world.device.load_success = False
    await world.say("Deployment new criteria again")
    assert prepared[-1] == {profile.id, fact.id, new.id}
    assert world.device.prompts[-1]["brief"] == ""
    assert "Role rules" in world.device.prompts[-1]["fallback_brief"]
    assert {item.id for item in traces.save.await_args.args[2].blocks} == {profile.id, new.id}
    await world.say("Deployment checklist status")
    assert prepared[-1] == {profile.id, new.id}
    for task in await world.tasks.list_tasks(ALICE, TaskFilter()):
        (run,) = await world.tasks.runs(ALICE, task.id)
        assert "Role rules" not in str(run.checkpoint)
        assert "criteria" not in str(run.checkpoint)
    world.device.briefs = False
    await world.say("Deployment checklist fallback")
    legacy = world.device.prompts[-1]
    assert "brief" not in legacy and "session_id" not in legacy


async def test_unavailable_agent_context_is_not_sent_to_device() -> None:
    from mantle.substrate.device_access_protocol import FolderGrant

    async def stale(handle, query, sent):
        bots = AsyncMock()
        bots.get.return_value = replace(handle.bot, version=handle.bot.version + 1)
        compiler = AgentBriefs(
            AsyncMock(), bots, world.conversations, AsyncMock(), world.clock, None
        )
        return await compiler.prepare(handle, query, sent)

    world = await _world(stale)
    world.device.briefs = True
    await world.access.grant(
        ALICE, FolderGrant(UUID(int=1), LAPTOP, "/home/me", "agent", None, None, START)
    )
    await world.say("Inspect the latest report")
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "failed" and not world.device.prompts
    (run,) = await world.tasks.runs(ALICE, task.id)
    assert run.error_code == "agent_context"


async def test_agent_folder_revoked_while_compiling_sends_nothing() -> None:
    from mantle.runtime.external import AgentBrief
    from mantle.substrate.device_access_protocol import FolderGrant

    grant = FolderGrant(UUID(int=1), LAPTOP, "/home/me", "agent", None, None, START)

    async def revoke_during_compilation(handle, query, seen):
        await world.access.revoke(ALICE, grant.id)
        return AgentBrief("private context", frozenset()), None

    world = await _world(revoke_during_compilation)
    world.device.briefs = True
    await world.access.grant(ALICE, grant)
    await world.say("Read the task")
    assert not world.device.prompts
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    (run,) = await world.tasks.runs(ALICE, task.id)
    assert run.error_code == "agent_access"


async def test_agent_authorization_expires_during_brief_compilation() -> None:
    from mantle.runtime.external import AgentBrief

    async def slow(handle, query, seen):
        world.clock.advance(timedelta(seconds=10))
        return AgentBrief("private context", frozenset()), None

    world = await _world(slow, m5=True)
    world.device.briefs = True
    await world.say("Read the task")
    (approval,) = await world.access.approvals(ALICE)
    assert await world.supervisor.decide_approval(ALICE, approval.id, APPROVE_ONCE)
    await world.supervisor.wait_idle()
    assert not world.device.prompts
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    (run,) = await world.tasks.runs(ALICE, task.id)
    assert run.error_code == "agent_access"


async def test_agent_brief_filters_scope_before_extraction_and_transmission() -> None:
    source, bots, traces = AsyncMock(), AsyncMock(), AsyncMock()
    root = f"user:{ALICE.user_id}"
    extract = AsyncMock(return_value='{"facts":["bounded finding"]}')

    async def prepare(handle, query, sent):
        bot = replace(
            handle.bot,
            permission_mode={
                "preset": "custom",
                "rules": [
                    {"class": "read", "scope": root, "decision": "deny"},
                    {"class": "read", "scope": handle.bot.scope_id, "decision": "allow"},
                ],
            },
        )
        bots.get.return_value = bot
        forbidden = ContextPiece(
            UUID(int=33),
            root,
            "profile",
            "hidden profile",
            "memory:p",
            "trusted",
            START,
            tier="confirmed",
        )
        item = ContextPiece(
            UUID(int=34),
            bot.scope_id,
            "fact",
            "Private external checklist",
            "memory:f",
            "untrusted",
            START,
            text_rank=1,
            similarity=0.94,
            external_sources=("email:source",),
        )
        source.prepare.return_value = CompileRequest(
            KnowledgeBoundary(ALICE.user_id, bot.scope_id, ()),
            START,
            "Role rules",
            query,
            8192,
            0,
            candidates=(item,),
            profile=(forbidden,),
        )
        provider = AgentBriefs(
            source,
            bots,
            world.conversations,
            traces,
            world.clock,
            None,
            QuarantinedReader(extract, TokenEstimator().count),
        )
        return await provider.prepare(replace(handle, bot=bot), query, sent)

    world = await _world(prepare, m5=True)
    world.device.briefs = True
    await world.say("Show the checklist")
    (pending,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ONCE)
    await world.supervisor.wait_idle()
    extract.assert_awaited_once()
    assert "hidden profile" not in str(extract.call_args)
    (prompt,) = world.device.prompts
    assert "bounded finding" in prompt["brief"]
    assert "hidden profile" not in prompt["brief"] and "Private external" not in prompt["brief"]


async def test_agent_permission_requests_reach_the_owner_during_the_run() -> None:
    from mantle.substrate.device_access_protocol import AGENT_PERMISSION, FolderGrant

    world = await _world()
    standing = FolderGrant(UUID(int=1), LAPTOP, "/home/me", "agent", None, None, START)
    await world.access.grant(ALICE, standing)
    world.device.access = world.access
    world.device.requests = ("r1", "r2")
    saying = asyncio.create_task(world.say("Update the notes"))
    while not any(m.provenance.get("approval") for m in await world.bot_messages()):
        assert not saying.done()
        await asyncio.sleep(0)
    (asked,) = await world.access.approvals(ALICE)
    assert (asked.op, asked.op_class, asked.path) == (
        AGENT_PERMISSION,
        "agent",
        "/home/me/project",
    )
    assert asked.review and asked.review.expires_at == asked.created_at + timedelta(minutes=15)
    *before, card = await world.bot_messages()
    assert (before[-1].text, before[-1].status) == ("Editing. ", "complete")
    (choice,) = [block for block in card.content if block.get("type") == "choice"]
    assert [option["id"] for option in choice["options"]] == [APPROVE_ONCE, DENY]
    assert "The claude agent on Laptop asks to: Edit notes.md" in card.text
    assert "Path: /home/me/project/notes.md" in card.text
    assert card.trust == "untrusted"
    # "Always" would widen the agent's folder grant.
    assert await world.supervisor.decide_approval(ALICE, asked.id, APPROVE_ALWAYS) is None
    assert await world.supervisor.decide_approval(ALICE, asked.id, APPROVE_ONCE)
    await saying

    assert world.device.answers == ["approved"]
    requests = {
        a.detail["request"]: a.status
        for a in await world.access.approvals(ALICE, status=None)
        if a.op == AGENT_PERMISSION
    }
    assert requests == {"r1": "approved", "r2": "cancelled"}
    assert await world.access.grants(ALICE, LAPTOP) == [standing]
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "done"
    texts = [m.text for m in await world.bot_messages()]
    assert "Approved once. The agent continues." in texts
    assert "Answer 1: done." in texts
    # The request the agent stopped waiting for is closed when the run ends.
    assert texts[-1] == "Approval expired or cancelled. The action was not authorized."


async def test_full_trust_answers_the_agent_without_asking_but_keeps_the_record() -> None:
    from mantle.substrate.agents_fakes import InMemoryAgentStore
    from mantle.substrate.agents_protocol import Adapter

    ledger = InMemoryAgentStore(lambda ctx, d: d == LAPTOP, lambda ctx, run: ctx == ALICE)
    await ledger.refresh(
        ALICE, LAPTOP, [Adapter(UUID(int=711), "claude", "acp", None, "ok", True, START)], START
    )
    world = await _world(m5=True, full_trust=True, ledger=ledger)
    world.device.inventory = True
    world.device.access = world.access
    world.device.requests = tuple(f"r{n}" for n in range(60))  # More than anyone would be asked.
    await world.say("Edit many files")
    await world.supervisor.wait_idle()
    assert world.device.answers == ["approved"]  # The device waits for the first only.
    assert not await world.access.approvals(ALICE)
    everything = await world.access.approvals(ALICE, status=None, limit=100)
    kept = [a for a in everything if a.op != "agent.run"]
    assert [(a.status, a.detail["full_trust"]) for a in kept] == [("approved", True)] * 60
    messages = await world.bot_messages()
    assert not any(b.get("type") == "choice" for m in messages for b in m.content)
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "done"


async def test_explicit_edit_denial_blocks_live_elevation() -> None:
    from mantle.substrate.agents_fakes import InMemoryAgentStore
    from mantle.substrate.agents_protocol import Adapter

    ledger = InMemoryAgentStore(lambda ctx, d: d == LAPTOP, lambda ctx, run: ctx == ALICE)
    await ledger.refresh(
        ALICE, LAPTOP, [Adapter(UUID(int=711), "claude", "acp", None, "ok", True, START)], START
    )
    world = await _world(m5=True, deny_edits=True, ledger=ledger)
    world.device.inventory = True
    world.device.access = world.access
    world.device.requests = ("blocked",)
    await world.say("Edit a file")
    (launch,) = await world.access.approvals(ALICE)
    assert launch.op == "agent.run"
    assert await world.supervisor.decide_approval(ALICE, launch.id, APPROVE_ONCE)
    await world.supervisor.wait_idle()
    assert world.device.prompts
    assert not await world.access.approvals(ALICE)
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "failed"
    assert any("denied by policy" in m.text for m in await world.bot_messages())
    (closed,) = await ledger.sessions(ALICE, LAPTOP)
    assert closed.status == "cancelled"


async def _web_request(title: str, mode: dict[str, JsonValue] | None = None) -> str:
    """How one web request ends: answered alone, waiting for the owner, or refused."""
    from mantle.substrate.agents_fakes import InMemoryAgentStore
    from mantle.substrate.agents_protocol import Adapter

    ledger = InMemoryAgentStore(lambda ctx, d: d == LAPTOP, lambda ctx, run: ctx == ALICE)
    await ledger.refresh(
        ALICE, LAPTOP, [Adapter(UUID(int=711), "claude", "acp", None, "ok", True, START)], START
    )
    world = await _world(m5=True, ledger=ledger, mode=mode)
    world.device.inventory = True
    world.device.requests = ("w1",)
    world.device.asks = (title, "fetch")
    await world.say("Look it up")
    for launch in await world.access.approvals(ALICE):
        assert launch.op == "agent.run"
        await world.supervisor.decide_approval(ALICE, launch.id, APPROVE_ONCE)
    await world.supervisor.wait_idle()
    kept = [
        a for a in await world.access.approvals(ALICE, status=None) if a.op == "agent.permission"
    ]
    if not kept:
        assert any("denied by policy" in m.text for m in await world.bot_messages())
        return "refused"
    (request,) = kept
    if request.status == "approved":
        assert request.detail["web"] is True and "full_trust" not in request.detail
        return "answered"
    return "asked"


def _rule(category: str, decision: str) -> dict[str, JsonValue]:
    rules: list[JsonValue] = [{"class": category, "decision": decision}]
    return {"preset": "ask_for_risky", "rules": rules}


@pytest.mark.parametrize(
    ("title", "mode", "expected"),
    [
        ('Search "wal http://localhost error"', None, "answered"),
        ("Fetch https://sqlite.org/wal.html", None, "answered"),
        ("Fetch https://93.184.216.34/", None, "answered"),
        ("Fetch http://localhost:8080/admin", None, "asked"),
        ("Fetch http://192.168.1.1/", None, "asked"),
        ("Fetch http://[::1]/", None, "asked"),
        ("Fetch http://2130706433/", None, "asked"),
        ("Fetch http://nas.local/x", None, "asked"),
        ("Fetch http://sqlite.org\\@localhost/", None, "asked"),
        ("Fetch sqlite.org", None, "asked"),
        ("Fetch https://sqlite.org/?q=" + "x" * 300, None, "asked"),
        ('Search "wal"', {"preset": "ask_every_time", "rules": []}, "asked"),
        ('Search "wal"', _rule("web.read", "ask"), "asked"),
        ('Search "wal"', _rule("web.read", "deny"), "refused"),
        # What the owner said about commands and agents before this rule existed still holds.
        ('Search "wal"', _rule("device.exec", "ask"), "asked"),
        ('Search "wal"', _rule("device.exec", "deny"), "refused"),
    ],
)
async def test_the_web_is_read_without_a_question_unless_the_owner_wants_one(
    title: str, mode: dict[str, JsonValue] | None, expected: str
) -> None:
    assert await _web_request(title, mode) == expected


async def test_metered_agent_run_is_linked_to_the_approved_install() -> None:
    from mantle.substrate.agents_fakes import InMemoryAgentStore
    from mantle.substrate.agents_protocol import Adapter
    from mantle.substrate.device_access_protocol import FolderGrant

    catalog = InMemoryAgentStore(
        lambda ctx, d: ctx == ALICE and d == LAPTOP, lambda ctx, run: ctx == ALICE
    )
    adapter = Adapter(UUID(int=891), "claude", "acp", None, "unknown", True, START)
    await catalog.refresh(ALICE, LAPTOP, [adapter], START)
    world = await _world(ledger=catalog)
    world.device.inventory = True
    await world.access.grant(
        ALICE, FolderGrant(UUID(int=1), LAPTOP, "/home/me", "agent", None, None, START)
    )
    await world.say("Test")
    (session,) = await catalog.sessions(ALICE, LAPTOP)
    assert session.status == "done" and session.install_id == adapter.id
    assert session.usage == {"input_tokens": 17, "output_tokens": 11}
    assert world.device.prompts[0]["session_key"] == session.id.hex


async def test_cli_requires_task_bound_approval_despite_permanent_folder_grant() -> None:
    from mantle.substrate.agents_fakes import InMemoryAgentStore
    from mantle.substrate.agents_protocol import Adapter
    from mantle.substrate.device_access_protocol import FolderGrant

    store = InMemoryAgentStore(lambda ctx, d: d == LAPTOP, lambda ctx, s: ctx == ALICE)
    await store.refresh(
        ALICE, LAPTOP, [Adapter(UUID(int=1010), "claude", "cli", None, "ok", True, START)], START
    )
    world = await _world(m5=True, ledger=store)
    world.device.inventory = True
    await world.access.grant(
        ALICE, FolderGrant(UUID(int=1011), LAPTOP, "/home/me", "agent", None, None, START)
    )
    await world.say("Inspect project")
    (launch,) = await world.access.approvals(ALICE)
    assert not world.device.prompts and launch.review
    assert "workspace.read" in launch.review.summary and "cli" in launch.review.summary
    approval = await world.supervisor.decide_approval(ALICE, launch.id, APPROVE_ONCE)
    assert approval
    await world.supervisor.wait_idle()
    (prompt,) = world.device.prompts
    assert prompt["expected_tier"] == "cli" and prompt["allowed_actions"] == [
        "workspace.read",
        "reply",
    ]


async def test_mcp_question_stops_the_turn_and_routes_the_reply_to_the_same_task() -> None:
    from mantle.runtime.agent_questions import AgentQuestions
    from mantle.runtime.tools import ToolResult
    from mantle.substrate.device_access_protocol import FolderGrant

    questions = AgentQuestions()
    world = await _world(questions=questions)
    await world.access.grant(
        ALICE, FolderGrant(UUID(int=1100), LAPTOP, "/home/me", "agent", None, None, START)
    )
    stopped = asyncio.Event()

    async def ask(run_id):
        run = await world.tasks.get_run(ALICE, run_id)
        assert run
        sent = questions.post(ALICE, run, ToolResult("waiting", question="Which format?"))
        assert sent
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    world.device.on_prompt = ask
    await world.say("Make the report")
    (waiting,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert waiting.status == "waiting" and waiting.waiting_on == "user" and stopped.is_set()
    question = next(m for m in await world.bot_messages() if "Which format?" in m.text)
    world.device.on_prompt = None
    await world.say("Use CSV", reply_to=question.id)
    (finished,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert finished.id == waiting.id and finished.status == "done"
    assert "Use CSV" in world.device.prompts[-1]["prompt"]


async def test_mcp_owner_approval_resumes_the_exact_request_before_the_next_agent_launch() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from mantle.runtime.agent_questions import AgentQuestions

    records = AsyncMock()
    records.create.return_value = SimpleNamespace(id=UUID(int=3101), version=1)
    world = await _world(m5=True, questions=AgentQuestions(), records=records)
    await world.say("Save the draft")

    async def approve(op):
        (review,) = await world.access.approvals(ALICE)
        assert review.op == op and "private first draft" not in str(review)
        decision = await world.supervisor.decide_approval(ALICE, review.id, APPROVE_ONCE)
        assert decision
        await world.supervisor.wait_idle()

    await approve("agent.run")
    assert not records.create.called
    await approve("tool.execute")
    records.create.assert_awaited_once()
    assert records.create.await_args.args[1].body == {"text": "private first draft"}
    await approve("agent.run")
    assert records.create.await_count == 1
    assert "completed the approved records.put" in world.device.prompts[-1]["prompt"]
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "done"


async def test_the_outcome_of_an_approved_command_reaches_the_next_launch_unsaved() -> None:
    from unittest.mock import AsyncMock

    from mantle.runtime.agent_questions import AgentQuestions
    from mantle.runtime.tools import Tool, ToolResult

    ran = AsyncMock(
        return_value=ToolResult(
            "3 passed in 0.1s",
            trust="untrusted",
            files=({"device_id": str(LAPTOP), "path": "/work/out.txt", "op": "create"},),
        )
    )
    tool = Tool("device.run", "run", {"type": "object"}, "record.write", ran)
    world = await _world(m5=True, questions=AgentQuestions(), records=AsyncMock(), tool=tool)
    await world.say("Run the tests")

    async def approve(op):
        (review,) = await world.access.approvals(ALICE)
        assert review.op == op and "3 passed" not in str(review)
        await world.supervisor.decide_approval(ALICE, review.id, APPROVE_ONCE)
        await world.supervisor.wait_idle()

    await approve("agent.run")
    ran.assert_not_awaited()
    await approve("tool.execute")
    ran.assert_awaited_once()
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    (run,) = await world.tasks.runs(ALICE, task.id)
    assert "3 passed" not in str(run.checkpoint)
    await approve("agent.run")  # The launch asks again; the outcome waits sealed with it.
    ran.assert_awaited_once()
    prompt = world.device.prompts[-1]["prompt"]
    assert "completed the approved device.run" in prompt and "3 passed in 0.1s" in prompt
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    (run,) = await world.tasks.runs(ALICE, task.id)
    assert task.status == "done" and "3 passed" not in str(run.checkpoint)
    assert "3 passed" not in "".join(m.text for m in await world.bot_messages())
    files = [b for m in await world.bot_messages() for b in m.content if b["type"] == "files"]
    assert "/work/out.txt" in str(files)


@pytest.mark.parametrize("decision", [APPROVE_ONCE, APPROVE_ALWAYS, DENY])
@pytest.mark.parametrize("what", ["device.admin", "client.sdk"])
async def test_a_permission_is_given_or_the_work_goes_on_without_it(
    what: str, decision: str
) -> None:
    from unittest.mock import AsyncMock

    from mantle.runtime.agent_questions import AgentQuestions
    from mantle.runtime.tools import Tool, ToolResult

    calls = 0

    async def ask(call, args):  # noqa: ANN001, ANN202
        nonlocal calls
        calls += 1
        if calls > 1:
            return ToolResult("It is on now")
        ids = iter(range(777, 779))
        gate = ToolPermissions(
            world.supervisor._bots, world.access, world.clock, lambda: UUID(int=next(ids)), 600
        )  # type: ignore[arg-type]
        result = await gate.request_sdk(call, LAPTOP, "Laptop")
        owner, item = world.access._approvals[result.approval_id]
        review = replace(item.review, action={**item.review.action, "elevate": what})
        world.access._approvals[item.id] = (owner, replace(item, review=review))
        return result

    tool = Tool("device.run", "run", {"type": "object"}, "read", ask, resolves_device=True)
    world = await _world(
        m5=True,
        full_trust=True,
        questions=AgentQuestions(),
        records=AsyncMock(),
        tool=tool,
        approval_wait_s=0.0,
    )
    await world.say("Run the evaluation")
    (review,) = await world.access.approvals(ALICE)
    before = await world.supervisor._bots.get(ALICE, BOT)
    card = next(b for m in await world.bot_messages() for b in m.content if b["type"] == "choice")
    names = [option["id"] for option in card["options"]]
    assert names == ([*["once", "always"], "deny"] if what == "device.admin" else ["once", "deny"])
    decided = await world.supervisor.decide_approval(
        ALICE, review.id, decision, message_id=review.message_id
    )
    if what == "client.sdk" and decision == APPROVE_ALWAYS:
        assert decided is None and await world.access.approvals(ALICE) == [review]
        return
    assert decided is not None
    await world.supervisor.wait_idle()
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "done" and len(world.device.prompts) == 2
    prompt = str(world.device.prompts[-1]["prompt"])
    after = await world.supervisor._bots.get(ALICE, BOT)
    rule = {"class": "device.admin", "device": str(LAPTOP), "decision": "allow"}
    assert after.version == before.version
    assert (rule in after.permission_mode["rules"]) is (decision == APPROVE_ALWAYS)
    assert calls == (1 if decision == DENY else 2)
    if decision == DENY:
        assert "did not allow it" in prompt
    else:
        assert "completed the approved device.run" in prompt


@pytest.mark.parametrize("answer", ["in time", "late"])
async def test_one_card_whether_the_turn_goes_on_or_pauses(
    monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    from unittest.mock import AsyncMock

    from mantle.runtime import agent_tools
    from mantle.runtime.agent_questions import AgentQuestions
    from mantle.runtime.tools import Tool, ToolResult

    monkeypatch.setattr(agent_tools, "APPROVAL_POLL_S", 0.001)
    ran = AsyncMock(return_value=ToolResult("3 passed", trust="untrusted"))
    tool = Tool("device.run", "run", {"type": "object"}, "record.write", ran)
    world = await _world(
        m5=True,
        questions=AgentQuestions(),
        records=AsyncMock(),
        tool=tool,
        approval_wait_s=5.0 if answer == "in time" else 0.05,
    )
    await world.say("Run the tests")

    async def pending(op):
        async with asyncio.timeout(3):
            while True:
                reviews = await world.access.approvals(ALICE)
                if reviews and reviews[0].op == op and reviews[0].message_id:
                    return reviews[0]
                await asyncio.sleep(0.001)

    launch = await pending("agent.run")
    await world.supervisor.decide_approval(ALICE, launch.id, APPROVE_ONCE)
    review = await pending("tool.execute")
    if answer == "late":
        await world.supervisor.wait_idle()
        (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
        assert (task.status, task.waiting_on) == ("waiting", "approval")
    await world.supervisor.decide_approval(ALICE, review.id, APPROVE_ONCE)
    await world.supervisor.wait_idle()
    ran.assert_awaited_once()
    cards = [
        b["question_id"]
        for m in await world.bot_messages()
        for b in m.content
        if b["type"] == "choice"
    ]
    assert cards.count(str(review.id)) == 1
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    if answer == "in time":
        assert task.status == "done" and len(world.device.prompts) == 1
        assert len(cards) == 2  # The launch and the command; no second launch.
    else:
        assert (task.status, task.waiting_on) == ("waiting", "approval") and len(cards) == 3


async def test_research_chat_tells_the_agent_its_project_and_how_to_use_the_sdk() -> None:
    world = await _world(research=True)
    await world.say("Implement edge pooling as a new variant")
    (pending,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    (first,) = world.device.prompts
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert first["research"] == {
        "scope": RESEARCH,
        "conversation_id": str(world.conversation.id),
        "bot_id": str(BOT),
        "task_id": str(task.id),
    }
    prompt = str(first["prompt"])
    assert prompt.startswith("[Mantle 科研项目上下文]")
    assert "queue submit" in prompt and "Implement edge pooling" in prompt
    # m32 §0.4: the bot drives the loop by the project manual, not by drafts.
    assert "git commit" in prompt and "docs onboarding" in prompt
    assert "reminder set" in prompt and "项目手册" in prompt
    await world.say("Also try a second seed")
    second = world.device.prompts[-1]
    assert second["session_id"] == "sess-1"
    assert second["prompt"] == "Also try a second seed"  # the live session already has it
    assert second["research"] == {**first["research"], "task_id": second["research"]["task_id"]}


async def test_ordinary_chat_sends_no_research_context() -> None:
    world = await _world()
    await world.say("Fix the failing test")
    (pending,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    (first,) = world.device.prompts
    assert "research" not in first
    assert "Mantle 科研项目上下文" not in str(first["prompt"])


async def test_only_project_members_can_launch_the_local_research_agent() -> None:
    world = await _world(research=True, research_member=False)
    await world.say("Review the project's experiment")
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert task.status == "failed"
    assert world.device.prompts == [] and not await world.access.approvals(ALICE)


@pytest.mark.parametrize("decision", ["allow", "ask", None])
async def test_the_agent_may_become_administrator_only_when_allowed(decision: str | None) -> None:
    rule: dict[str, JsonValue] = {"class": "device.admin", "device": str(LAPTOP)}
    world = await _world(
        m5=True,
        mode={
            "preset": "full_trust",
            "rules": [{**rule, "decision": decision}] if decision else [],
        },
    )
    await world.say("Clean the disk")
    (sent,) = world.device.prompts
    assert sent.get("admin") is (True if decision == "allow" else None)


async def test_an_agent_begins_with_the_words_of_a_long_report_and_can_read_on() -> None:
    from mantle.runtime.agent_questions import AgentQuestions
    from mantle.runtime.external import AgentBrief
    from mantle.runtime.model import Message

    report = "".join(f"point {n}: {n / 9:.3f}\n" for n in range(900))
    said, web = f"message:{UUID(int=5)}", "web:example.org"
    asked: list[str] = []

    async def prepare(handle, query, sent):  # noqa: ANN001, ANN202
        async def report_use(reply: str) -> None: ...

        return AgentBrief("", frozenset(), (), report_use), None

    async def extract(ctx, text, question):  # noqa: ANN001, ANN202
        asked.append(text)
        return '{"facts":["isolated"]}'

    async def around(ctx, task, stood_in):  # noqa: ANN001, ANN202
        return [
            Message("assistant", report, trust="untrusted", references=(said,)),
            Message("assistant", report, trust="untrusted", references=(web,)),
        ]

    questions = AgentQuestions()
    world = await _world(prepare, m5=True, questions=questions)
    world.device.briefs = True
    external = world.supervisor._runtime._external  # type: ignore[attr-defined]
    external._read_external = QuarantinedReader(extract, TokenEstimator().count).read
    external._background = around
    more: list[str] = []

    async def look(run_id: UUID) -> None:
        run = await world.tasks.get_run(ALICE, run_id)
        assert run is not None
        channel = questions.active(ALICE, run)
        assert channel is not None and channel.long is not None
        prompt = str(world.device.prompts[-1]["prompt"])
        key = prompt.partition('"id":"')[2].partition('"')[0]
        assert channel.long.source(key) == (said,)
        context: Any = None
        more.append((await channel.long.more(context, {"id": key, "offset": 5_000})).content)

    world.device.on_prompt = look
    await world.say("Go on with the report")
    (pending,) = await world.access.approvals(ALICE)
    await world.supervisor.decide_approval(ALICE, pending.id, APPROVE_ONCE)
    await world.supervisor.wait_idle()
    (sent,) = world.device.prompts
    prompt = str(sent["prompt"])
    assert "point 0:" in prompt and "point 899:" in prompt and "mantle.result.more" in prompt
    assert report[5_000:7_000] not in prompt and more[0].startswith(report[5_000:7_000])
    assert len(asked) == 1 and "isolated" in prompt
