"""What the owner says while a bot works is heard at once and never lost (0017 §5)."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
import test_agent_runtime as loop
import test_local_agent_bots as local
from test_supervisor import ALICE, World, _classified, _reply, _world, several

from mantle.core.tenancy import TenantContext
from mantle.runtime import agent, external
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.runtime.supervisor import APPROVE_ALWAYS, model_message
from mantle.runtime.tools import Tool, ToolContext, ToolResult
from mantle.substrate.conversations_protocol import Message, MessageDraft
from mantle.substrate.tasks_protocol import Task, TaskDraft, TaskFilter

OBJECT = {"type": "object", "properties": {}}


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent, "STEER_POLL_S", 0.01)
    monkeypatch.setattr(external, "STEER_POLL_S", 0.01)


async def _until(check: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(5):
        while not await check():
            await asyncio.sleep(0.005)


class Thinking:
    """The first answer never ends by itself; the next ones are scripted."""

    def __init__(self, *replies: ModelReply) -> None:
        self.calls: list[ModelCall] = []
        self.started, self.dropped = asyncio.Event(), False
        self._replies = list(replies)

    async def stream(self, ctx: TenantContext, call: ModelCall) -> AsyncIterator[ModelPiece]:
        self.calls.append(call)
        if len(self.calls) == 1:
            yield ModelPiece("token", "先说一半")
            self.started.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.dropped = True
        reply = self._replies.pop(0)
        yield ModelPiece("token", reply.content)
        yield ModelPiece("done", reply=reply)


async def _tasks(world: World | local.World) -> list[Task]:
    return await world.tasks.list_tasks(ALICE_OF(world), TaskFilter())


def ALICE_OF(world: World | local.World) -> TenantContext:  # noqa: N802
    return local.ALICE if isinstance(world, local.World) else ALICE


async def _thinking(*replies: ModelReply) -> tuple[World, Thinking]:
    world = await _world([], [])
    model = Thinking(*replies)

    async def told(ctx: TenantContext, message_id: UUID) -> Any:
        message = await world.conversations.get_message(ctx, message_id)
        return None if message is None else model_message(ctx, message)

    world.supervisor._runtime._steering_message = told  # type: ignore[union-attr]
    world.supervisor._runtime._model = model  # type: ignore[union-attr, assignment]
    await world.supervisor.handle(ALICE, world.conversation, await world.say("写周报"))
    await asyncio.wait_for(model.started.wait(), 5)
    return world, model


async def test_a_message_stops_the_answer_and_the_bot_thinks_again() -> None:
    world, model = await _thinking(_reply("改成三点。"))
    (decision,) = await world.supervisor.handle(
        ALICE, world.conversation, await world.say("只写三点")
    )
    (task,) = await _tasks(world)
    assert (decision.decision, decision.task_id) == ("steer", task.id)
    await world.supervisor.wait_idle()
    assert model.dropped and world.classifier.calls == []
    heard = model.calls[1].messages
    assert "只写三点" in heard[-1].content and heard[-1].role == "user"
    assert (heard[-2].role, heard[-2].content) == ("assistant", "先说一半")
    said = [(m.text, m.status) for m in await world.bot_messages()]
    assert said == [("先说一半", "complete"), ("改成三点。", "complete")]
    finished = await world.tasks.get(ALICE, task.id)
    assert finished is not None and finished.status == "done"


async def test_another_persons_message_waits_for_a_safe_point() -> None:
    world, model = await _thinking(_reply("好"))
    world.tasks.conversations = world.conversations
    (task,) = await _tasks(world)
    (run,) = await world.tasks.runs(ALICE, task.id)
    mine = await world.say("x")
    owner, kept = world.conversations._messages[mine.id]
    world.conversations._messages[mine.id] = (owner, replace(kept, author_id=UUID(int=77)))
    await world.tasks.steer(ALICE, world.id(), run.id, "steer", mine.id, world.clock.now())
    assert not await world.tasks.owner_waits(ALICE, run.id)
    await asyncio.sleep(0.05)
    assert not model.dropped
    (work,) = await world.tasks.work_in(ALICE, world.conversation.id)
    assert (work.task.id, work.run_id, work.unread) == (task.id, run.id, (mine.id,))
    await world.supervisor.shutdown()


async def test_stop_says_where_the_work_stands_and_a_message_goes_on() -> None:
    world, model = await _thinking(_reply("接着写完了"))
    (task,) = await _tasks(world)
    (run,) = await world.tasks.runs(ALICE, task.id)
    await world.service.interrupt(ALICE, run.id)
    await world.supervisor.wait_idle()
    stopped = await world.tasks.get(ALICE, task.id)
    assert stopped is not None and (stopped.status, stopped.waiting_on) == ("waiting", "user")
    texts = [m.text for m in await world.bot_messages()]
    assert texts[0] == "先说一半" and texts[1].startswith("已停止")
    await world.supervisor.handle(ALICE, world.conversation, await world.say("接着写"))
    await world.supervisor.wait_idle()
    done = await world.tasks.get(ALICE, task.id)
    assert done is not None and done.status == "done" and len(await _tasks(world)) == 1


async def test_something_separate_starts_its_own_task() -> None:
    world, _ = await _thinking(_reply("好"))
    message = await world.say("订酒店")
    message = replace(message, provenance={**message.provenance, "new_topic": True})
    (decision,) = await world.supervisor.route(ALICE, world.conversation, message)
    assert (decision.decision, decision.continues) == ("new_task", None)
    await world.supervisor.shutdown()


async def test_work_that_starts_by_itself_is_not_what_the_owner_talks_about() -> None:
    world = await _world([], [_classified("new_task", 0.9)], execute=False)
    draft = TaskDraft(
        world.id(), world.bot_id, "晨报", {}, conversation_id=world.conversation.id,
        trigger_id=UUID(int=9),
    )  # fmt: skip
    await world.tasks.create(ALICE, draft, world.clock.now())
    (decision,) = await world.supervisor.route(ALICE, world.conversation, await world.say("你好"))
    assert decision.decision == "new_task"


async def test_in_a_group_naming_the_bot_reaches_its_work_and_other_words_are_judged() -> None:
    world = await _world([], [_classified("new_task", 0.9)], execute=False)
    several(world)
    task = await world.service.create(
        ALICE,
        TaskDraft(world.id(), world.bot_id, "写周报", {}, conversation_id=world.conversation.id),
    )
    (named,) = await world.supervisor.route(
        ALICE, world.conversation, await world.say("@Helper 只写三点")
    )
    assert (named.decision, named.task_id) == ("steer", task.id) and not world.classifier.calls
    (judged,) = await world.supervisor.route(ALICE, world.conversation, await world.say("订酒店"))
    assert judged.decision == "new_task" and len(world.classifier.calls) == 1


async def test_a_message_that_just_missed_the_end_starts_a_follow_up() -> None:
    world = await _world([_reply("写好了"), _reply("补上了")], [])
    store, late = world.tasks, []

    async def ended(
        ctx: TenantContext, task_id: UUID, change: Any, *rest: Any, **more: Any
    ) -> Task:
        if change.to == "done" and not late:
            late.append(await world.say("还要加标题"))
            (run,) = await store.runs(ctx, task_id)
            await store.steer(ctx, world.id(), run.id, "steer", late[0].id, world.clock.now())
        return await transition(ctx, task_id, change, *rest, **more)

    transition = store.transition
    store.transition = ended  # type: ignore[method-assign]
    await world.supervisor.handle(ALICE, world.conversation, await world.say("写周报"))
    await world.supervisor.wait_idle()
    tasks = sorted(await _tasks(world), key=lambda task: task.created_at)
    assert [task.status for task in tasks] == ["done", "done"]
    assert tasks[1].created_by["continues"] == str(tasks[0].id)
    assert tasks[1].title == "还要加标题"
    assert [m.text for m in await world.bot_messages()] == ["写好了", "补上了"]


@pytest.mark.parametrize("kind", ("read", "record.write"))
async def test_a_read_is_dropped_and_a_change_is_finished_before_the_message(kind: str) -> None:
    ran: list[str] = []
    started, finish = asyncio.Event(), asyncio.Event()

    async def slow(call: ToolContext, args: Any) -> ToolResult:
        started.set()
        await finish.wait()
        ran.append("slow")
        return ToolResult("changed")

    async def after(call: ToolContext, args: Any) -> ToolResult:
        ran.append("after")
        return ToolResult("ran")

    tools = (
        Tool("records.query" if kind == "read" else "records.put", "", OBJECT, kind, slow),  # type: ignore[arg-type]
        Tool("tasks.update", "", OBJECT, "task.write", after),
    )
    world = await loop._world(
        [loop._reply("", (tools[0].name, {}), ("tasks.update", {})), loop._reply("好")]
    )
    for tool in tools:
        world.registry._tools[tool.name] = tool

    async def told(ctx: TenantContext, message_id: UUID) -> agent.Message:
        return agent.Message("user", "等等")

    world.runtime._steering_message = told
    events: list[agent.RunEvent] = []

    async def drive() -> None:
        events.extend(await loop._run(world))

    job = asyncio.create_task(drive())
    await asyncio.wait_for(started.wait(), 5)
    run = world.handle.run
    await world.tasks.steer(loop.ALICE, UUID(int=1), run.id, "steer", UUID(int=2), loop.START)
    if kind != "read":
        await asyncio.sleep(0.05)
        assert not job.done() and len(world.model.calls) == 1
        finish.set()
    await asyncio.wait_for(job, 5)
    assert ran == ([] if kind == "read" else ["slow"])  # The next planned call never runs.
    answers = [m.content for m in world.model.calls[1].messages if m.role == "tool"]
    assert len(answers) == 2 and answers[-1].startswith("Not run")
    assert answers[0].startswith("Not run") == (kind == "read")
    assert await loop._status(world) == ("done", "done")


# Local agents -------------------------------------------------------------------------------


async def _at_work(*, known: bool, briefs: bool = False) -> tuple[local.World, asyncio.Event]:
    """An agent in the middle of its first turn. ``known``: the device named its session."""

    async def prepare(handle: Any, query: str, sent: Any) -> Any:
        brief = local.AgentBrief("", frozenset())
        return brief, None if sent is None else brief

    world = await local._world(prepare if briefs else None)
    world.device.briefs = briefs
    world.tasks.conversations = world.conversations
    working = asyncio.Event()
    invoke = world.device.invoke

    async def turn(*args: Any, **more: Any) -> Any:
        if world.device.prompts:
            return await invoke(*args, **more)
        world.device.prompts.append(args[3])
        if known:
            await more["on_log"]("info", '{"acp": "session", "id": "sess-live"}')
        await more["on_log"]("info", '{"acp": "text", "text": "正在改"}')
        working.set()
        await asyncio.Event().wait()

    # Only the first turn hangs; everything else is the ordinary fake device.
    bridge = SimpleNamespace(devices=world.device.devices, invoke=turn)
    world.supervisor._runtime._external._bridge = bridge  # type: ignore[union-attr, assignment]
    message = await _post(world, "修好测试")
    await world.supervisor.handle(local.ALICE, world.conversation, message)
    await world.supervisor.wait_idle()
    (pending,) = await world.access.approvals(local.ALICE)
    await world.supervisor.decide_approval(local.ALICE, pending.id, APPROVE_ALWAYS)
    await asyncio.wait_for(working.wait(), 5)
    return world, working


async def _post(world: local.World, text: str) -> Message:
    world.clock.advance(local.timedelta(seconds=1))
    content, plain = local.validate_content([{"type": "text", "text": text}])
    draft = MessageDraft(
        # The same id source as the bot's messages, so the chat keeps its real order.
        world.supervisor._ids(),
        world.conversation.id,
        "user",
        local.ALICE.user_id,
        "user",
        content,
        plain,
    )
    return await world.conversations.post(local.ALICE, draft, world.clock.now())


@pytest.mark.parametrize("known", (True, False))
@pytest.mark.parametrize("briefs", (True, False))
async def test_a_local_agent_hears_the_message_in_the_same_session(
    known: bool, briefs: bool
) -> None:
    world, _ = await _at_work(known=known, briefs=briefs)
    await world.supervisor.handle(local.ALICE, world.conversation, await _post(world, "先别改接口"))
    await asyncio.wait_for(world.supervisor.wait_idle(), 5)
    second = world.device.prompts[1]
    prompt = str(second["prompt"])
    assert "先别改接口" in prompt
    if known:
        assert second["session_id"] == "sess-live" and "cut short" in prompt
        assert "修好测试" not in prompt and "修好测试" in str(second["fallback_prompt"])
    else:  # An older device client: a new session that is told everything.
        assert "session_id" not in second and "修好测试" in prompt
    (task,) = await _tasks(world)
    (run,) = await world.tasks.runs(local.ALICE, task.id)
    assert (task.status, run.status) == ("done", "done")
    assert "acp_steered" not in run.checkpoint
    texts = [m.text for m in await world.bot_messages() if m.content[0]["type"] == "text"]
    assert texts == ["正在改", "Answer 2: done."]


async def test_stopping_a_local_agent_leaves_its_session_for_later() -> None:
    world, _ = await _at_work(known=True)
    (task,) = await _tasks(world)
    (run,) = await world.tasks.runs(local.ALICE, task.id)
    await world.supervisor._service.interrupt(local.ALICE, run.id)
    await asyncio.wait_for(world.supervisor.wait_idle(), 5)
    stopped = await world.tasks.get(local.ALICE, task.id)
    assert stopped is not None and (stopped.status, stopped.waiting_on) == ("waiting", "user")
    assert (await world.bot_messages())[-1].text.startswith("已停止")
    assert len(world.device.prompts) == 1
    await world.supervisor.handle(local.ALICE, world.conversation, await _post(world, "接着改"))
    await asyncio.wait_for(world.supervisor.wait_idle(), 5)
    assert world.device.prompts[1]["session_id"] == "sess-live"
    assert "接着改" in str(world.device.prompts[1]["prompt"])


async def test_a_message_instead_of_a_decision_closes_the_request() -> None:
    world = await local._world()
    await world.say("修好测试")
    (first,) = await world.access.approvals(local.ALICE)
    await world.say("用另一个分支")
    closed = await world.access.get(local.ALICE, first.id)
    assert closed is not None and closed.status == "cancelled"
    (second,) = await world.access.approvals(local.ALICE)  # It still needs to ask.
    assert second.id != first.id
    card = next(m for m in await world.bot_messages() if m.id == first.message_id)
    assert card.content[0]["answered"] == "deny"
    assert any("said something first" in m.text for m in await world.bot_messages())
    await world.supervisor.decide_approval(local.ALICE, second.id, APPROVE_ALWAYS)
    await world.supervisor.wait_idle()
    (sent,) = world.device.prompts
    assert "用另一个分支" in str(sent["prompt"]) and "修好测试" in str(sent["prompt"])
    # Deciding the closed one later changes nothing.
    assert await world.supervisor.decide_approval(local.ALICE, first.id, APPROVE_ALWAYS) is None
