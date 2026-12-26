"""Route user messages to tasks and run bots in the background, with fakes."""

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import quantiles
from time import perf_counter
from uuid import UUID

import pytest

from mantle.convo.summaries import summarize_batch
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel
from mantle.runtime.agent import AgentRuntime
from mantle.runtime.core_tools import build_core_tools
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import CallRef, ModelReply
from mantle.runtime.supervisor import (
    NEW,
    RouteDecision,
    Supervisor,
    _safe_reply,
    conversation_history,
    model_message,
)
from mantle.runtime.tasks import TaskService
from mantle.runtime.tools import ToolRegistry
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import Bot, BotDraft
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.conversations_protocol import (
    Conversation,
    ConversationDraft,
    Message,
    MessageDraft,
    Summary,
    validate_content,
)
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import ActorVia
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.protocol import Owner
from mantle.substrate.records_fakes import InMemoryRecordStore
from mantle.substrate.refs_fakes import InMemoryRefStore
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import Scope
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskDraft, TaskFilter

ALICE = TenantContext(UUID(int=3801))
START = datetime(2026, 11, 2, 12, tzinfo=UTC)


@dataclass(slots=True)
class World:
    supervisor: Supervisor
    agent: ScriptedModel
    classifier: ScriptedModel
    tasks: InMemoryTaskStore
    service: TaskService
    conversations: InMemoryConversationStore
    conversation: Conversation
    bot_id: UUID
    clock: FakeClock
    counter: int = 0x01900000_0000_7000_8000_000000100000

    def id(self) -> UUID:
        self.counter += 1
        return UUID(int=self.counter)

    async def say(
        self, text: str, *, reply_to: UUID | None = None, via: ActorVia | None = None
    ) -> Message:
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
            via=via,
        )
        return await self.conversations.post(ALICE, draft, self.clock.now())

    async def bot_messages(self) -> list[Message]:
        page = await self.conversations.messages(ALICE, self.conversation.id, limit=200)
        return [m for m in page if m.author_kind == "bot"]


def several(world: "World") -> None:
    """A chat with a second bot: there a model still decides what a message is about."""
    world.conversation = replace(world.conversation, bot_ids=[world.bot_id, UUID(int=3811)])


def _reply(content: str = "", *calls: tuple[str, dict[str, object]]) -> ModelReply:
    refs = tuple(CallRef(f"c{i}", name, json.dumps(args)) for i, (name, args) in enumerate(calls))
    return ModelReply(content, refs, "sim-chat")


def _classified(decision: str, confidence: float, task_id: UUID | None = None) -> ModelReply:
    answer = {"decision": decision, "task_id": str(task_id) if task_id else None}
    return ModelReply(json.dumps({**answer, "confidence": confidence}), (), "sim-classify")


async def _world(
    agent: list[ModelReply | None],
    classifier: list[ModelReply | None],
    *,
    execute: bool = True,
    opening: str = "",
) -> World:
    clock = FakeClock(START)
    events = InMemoryEventLog(clock)
    root = f"user:{ALICE.user_id}"
    owner = Owner.user(ALICE.user_id)
    scopes = InMemoryScopeStore(
        events,
        [
            Scope(root, owner, "user", None, None, "active", {}, START, START),
            Scope(f"{root}/agent:helper", owner, "agent", root, None, "active", {}, START, START),
        ],
    )
    bots = InMemoryBotStore(events)
    bot_id = UUID(int=3810)
    await bots.create(
        ALICE, BotDraft(bot_id, "helper", "Helper", "#4f46e5", sample_template()), START
    )

    def lookup(ctx: TenantContext, wanted: UUID) -> tuple[int, str] | None:
        return (3, "active") if wanted == bot_id else None

    tasks = InMemoryTaskStore(events, lookup)
    conversations = InMemoryConversationStore(
        events, lambda ctx, bot: bot == bot_id, lambda ctx, scope: scope.startswith(root)
    )
    world_ids = iter(range(10_000, 99_999))

    def ids() -> UUID:
        return UUID(int=0x01900000_0000_7000_8000_000000000000 + next(world_ids))

    service = TaskService(tasks, clock, ids)
    agent_model = ScriptedModel(agent)
    classify_model = ScriptedModel(classifier)
    registry = ToolRegistry(
        build_core_tools(
            memory=InMemoryMemoryStore(events, scopes),
            records=InMemoryRecordStore(events, scopes),
            refs=InMemoryRefStore(events, scopes),
            tasks=tasks,
            clock=clock,
            ids=ids,
        )
    )
    runtime = AgentRuntime(
        model=agent_model,
        tasks=tasks,
        service=service,
        registry=registry,
        clock=clock,
        history=conversation_history(conversations),
    )

    async def told(ctx: TenantContext, bot: Bot) -> str:
        return opening if (ctx, bot.id) == (ALICE, bot_id) else ""

    supervisor = Supervisor(
        opening=told,
        clock=clock,
        ids=ids,
        tasks=tasks,
        service=service,
        bots=bots,
        conversations=conversations,
        runtime=runtime,
        model=classify_model,
        execute=execute,
    )
    conversation = await conversations.create(
        ALICE, ConversationDraft(ids(), "direct", root, None, (bot_id,)), START
    )
    return World(
        supervisor, agent_model, classify_model, tasks, service, conversations, conversation,
        bot_id, clock,
    )  # fmt: skip


async def test_a_first_message_starts_a_task_and_the_bot_replies() -> None:
    world = await _world([_reply("Here is your plan.")], [])
    message = await world.say("Plan my week")
    (decision,) = await world.supervisor.handle(ALICE, world.conversation, message)
    assert decision.decision == "new_task"
    await world.supervisor.wait_idle()
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert (task.title, task.status, task.conversation_id) == (
        "Plan my week",
        "done",
        world.conversation.id,
    )
    (reply,) = await world.bot_messages()
    assert reply.text == "Here is your plan." and reply.task_id == task.id
    assert world.classifier.calls == []


async def test_a_run_is_told_about_device_notes_without_becoming_tainted() -> None:
    world = await _world([_reply("Done.")], [], opening="There are notes about these devices: d1")
    message = await world.say("Run the tests on the lab machine")
    await world.supervisor.handle(ALICE, world.conversation, message)
    await world.supervisor.wait_idle()
    assert "There are notes about these devices: d1" in str(world.agent.calls[0])
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    (run,) = await world.tasks.runs(ALICE, task.id)
    assert run.tainted_by == ()


async def test_token_message_labels_the_streamed_reply_and_run() -> None:
    world = await _world([_reply("The draft is ready.")], [])
    message = await world.say("Summarize the meeting", via="pat")
    await world.supervisor.handle(ALICE, world.conversation, message)
    await world.supervisor.wait_idle()
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    (run,) = await world.tasks.runs(ALICE, task.id)
    (reply,) = await world.bot_messages()
    assert message.trust == reply.trust == "untrusted"
    assert (reply.status, reply.provenance["ref"]) == ("complete", f"run:{run.id}")
    assert run.tainted_by == (f"message:{message.id}",)


async def test_answering_a_question_resumes_the_waiting_task() -> None:
    ask = _reply("", ("ask_user", {"question": "Which week?"}))
    world = await _world([ask, _reply("Planned next week.")], [])
    first = await world.say("Plan my week")
    await world.supervisor.handle(ALICE, world.conversation, first)
    await world.supervisor.wait_idle()
    (question,) = await world.bot_messages()
    assert "Which week?" in question.text
    (task,) = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert (task.status, task.waiting_on) == ("waiting", "user")

    answer = await world.say("Next week", reply_to=question.id)
    (decision,) = await world.supervisor.handle(ALICE, world.conversation, answer)
    assert (decision.decision, decision.task_id) == ("answer", task.id)
    await world.supervisor.wait_idle()
    finished = await world.tasks.get(ALICE, task.id)
    assert finished is not None and finished.status == "done"
    assert (await world.bot_messages())[-1].text == "Planned next week."
    history = world.agent.calls[-1].messages
    assert [m.content for m in history if m.role == "user"][-1] == "Next week"


async def test_unsure_routing_asks_and_the_choice_decides() -> None:
    world = await _world(
        [], [_classified("steer", 0.4), None, _classified("new_task", 0.9)], execute=False
    )
    several(world)
    for title in ("Draft the report", "Book the trip"):
        await world.service.create(
            ALICE,
            TaskDraft(world.id(), world.bot_id, title, {}, conversation_id=world.conversation.id),
        )
    tasks = await world.tasks.list_tasks(ALICE, TaskFilter())
    message = await world.say("Also check the hotel")
    (decision,) = await world.supervisor.handle(ALICE, world.conversation, message)
    assert decision.decision == "ask" and set(decision.candidates) == {t.id for t in tasks}
    (choice,) = await world.bot_messages()
    block = choice.content[0]
    assert block["type"] == "choice" and block["options"][-1]["id"] == NEW  # type: ignore[index]

    trip = next(t for t in tasks if t.title == "Book the trip")
    option = next(item["id"] for item in block["options"] if item["label"] == "Book the trip")  # type: ignore[union-attr, index]
    chosen = await world.supervisor.choose(ALICE, choice, option)
    assert chosen is not None and (chosen.decision, chosen.task_id) == ("steer", trip.id)
    (run,) = await world.tasks.runs(ALICE, trip.id)
    (steering,) = await world.tasks.take_steering(ALICE, run.id, world.clock.now())
    assert steering.message_id == message.id
    again = await world.conversations.get_message(ALICE, choice.id)
    assert again is not None
    chosen_again = await world.supervisor.choose(ALICE, again, NEW)
    assert chosen_again is None  # Answered once only.

    failed = await world.say("And the flights?")  # The classifier fails: ask again.
    (fallback,) = await world.supervisor.handle(ALICE, world.conversation, failed)
    assert fallback.decision == "ask"
    confident = await world.say("Something else entirely")
    (decided,) = await world.supervisor.handle(ALICE, world.conversation, confident)
    assert decided.decision == "new_task"
    assert len(await world.tasks.list_tasks(ALICE, TaskFilter())) == 3


async def test_named_tasks_skip_the_classifier_and_bots_can_be_absent() -> None:
    world = await _world([], [], execute=False)
    task = await world.service.create(
        ALICE,
        TaskDraft(world.id(), world.bot_id, "Draft", {}, conversation_id=world.conversation.id),
    )
    content, text = validate_content([{"type": "text", "text": "Use a shorter intro"}])
    steer = await world.conversations.post(
        ALICE,
        MessageDraft(
            world.id(), world.conversation.id, "user", ALICE.user_id, "user", content, text,
            task_id=task.id,
        ),
        world.clock.now(),
    )  # fmt: skip
    (decision,) = await world.supervisor.handle(ALICE, world.conversation, steer)
    assert (decision.decision, decision.task_id) == ("steer", task.id)
    assert world.classifier.calls == []

    empty = await world.conversations.create(
        ALICE, ConversationDraft(world.id(), "direct", f"user:{ALICE.user_id}"), START
    )
    alone = await world.conversations.post(
        ALICE,
        MessageDraft(world.id(), empty.id, "user", ALICE.user_id, "user", content, text),
        world.clock.now(),
    )
    (chat_only,) = await world.supervisor.handle(ALICE, empty, alone)
    assert chat_only.decision == "chat_only"


async def test_mentions_pick_bots_by_name_and_shared_chats_wait_to_be_asked() -> None:
    world = await _world([], [], execute=False)
    second = UUID(int=3899)
    await world.supervisor._bots.create(
        ALICE, BotDraft(second, "writer", "写作助手", "#4f46e5", sample_template()), START
    )
    first = await world.supervisor._bots.get(ALICE, world.bot_id)
    assert first is not None
    people = [
        {"user_id": str(ALICE.user_id), "name": "alice", "role": "host"},
        {"user_id": str(UUID(int=3802)), "name": "bob", "role": "member"},
    ]
    chat = replace(world.conversation, bot_ids=[world.bot_id, second])
    shared = replace(chat, members=[{**p, "left_at": None} for p in people])

    async def route(where: Conversation, text: str) -> tuple[UUID | None, tuple[UUID, ...]]:
        first, *also = await world.supervisor.route(ALICE, where, await world.say(text))
        return first.bot_id, tuple(d.bot_id for d in also if d.bot_id)

    assert await route(chat, "帮我看看") == (world.bot_id, ())
    assert await route(chat, "@写作助手帮我看看") == (second, ())
    assert await route(chat, "@writer look") == (second, ())
    assert await route(shared, "大家觉得呢") == (None, ())
    assert await route(shared, "@alice/写作助手 看看") == (second, ())
    assert await route(shared, "@所有人 明天开会") == (None, ())
    assert await route(shared, "@bob 你觉得呢") == (None, ())
    assert await route(chat, "@所有人 汇报进度") == (world.bot_id, (second,))

    message = await world.say(f"@写作助手 和 @{first.name} 各写一版")
    both = await world.supervisor.route(ALICE, shared, message)
    assert [d.bot_id for d in both] == [second, world.bot_id]
    for index, decision in enumerate(both):  # The task fake knows one bot only.
        known = replace(decision, bot_id=world.bot_id)
        await world.supervisor.apply(ALICE, shared, message, known, assign=index == 0)
    tasks = await world.tasks.list_tasks(ALICE, TaskFilter())
    assert [t.bot_id for t in tasks] == [world.bot_id, world.bot_id]
    copy = replace(message, provenance={"room_message": str(message.id), "author_name": "bob"})
    assert model_message(ALICE, copy).content.startswith("[bob] ")
    said = replace(copy, author_kind="bot")
    assert model_message(ALICE, said).role == "user"


async def test_named_steering_to_a_queued_task_stays_in_its_own_history() -> None:
    world = await _world([], [], execute=False)
    tasks = [
        await world.tasks.create(
            ALICE,
            TaskDraft(world.id(), world.bot_id, title, {}, conversation_id=world.conversation.id),
            world.clock.now(),
        )
        for title in ("Patch the report", "Review the itinerary")
    ]
    for task, instruction in zip(tasks, ("Use the third chart", "Leave on Sunday"), strict=True):
        message = await world.say(f"#task:{task.id} {instruction}")
        (result,) = await world.supervisor.handle(ALICE, world.conversation, message)
        assert (result.decision, result.task_id) == ("steer", task.id)
    history = conversation_history(world.conversations)
    for task, instruction in zip(tasks, ("Use the third chart", "Leave on Sunday"), strict=True):
        (turn,) = await history(ALICE, task)
        assert turn.role == "user" and turn.content.endswith(instruction)


async def test_history_replaces_covered_turns_only_for_the_task_that_owns_them() -> None:
    world = await _world([], [], execute=False)
    first_task, second_task = [
        await world.tasks.create(
            ALICE,
            TaskDraft(world.id(), world.bot_id, title, {}, conversation_id=world.conversation.id),
            world.clock.now(),
        )
        for title in ("Document the deployment", "Compare the invoices")
    ]
    first = await world.say("Use the recent draft")
    await world.conversations.assign_task(ALICE, first.id, first_task.id)
    target = await world.conversations.summary_target(ALICE, world.conversation.id)
    assert target is not None
    summary = Summary(
        world.id(),
        world.conversation.id,
        first.id,
        "Use the deployment draft",
        "fixture",
        "manual",
        world.clock.now(),
    )
    saved = await world.conversations.save_summary(ALICE, target, summary)
    assert saved

    other = await world.say("Check the March invoice")
    await world.conversations.assign_task(ALICE, other.id, second_task.id)
    newer = await world.say("Add the rollout dates")
    await world.conversations.assign_task(ALICE, newer.id, first_task.id)
    mixed = await world.conversations.summary_target(ALICE, world.conversation.id)
    assert mixed is not None
    saved = await world.conversations.save_summary(
        ALICE,
        mixed,
        Summary(
            world.id(),
            world.conversation.id,
            newer.id,
            "Deployment and invoice",
            "fixture",
            "manual",
            world.clock.now(),
        ),
    )
    assert saved

    history = conversation_history(world.conversations)
    first_history = await history(ALICE, first_task)
    second_history = await history(ALICE, second_task)
    assert [turn.content for turn in first_history] == [
        "Earlier conversation summary:\nUse the deployment draft",
        "Add the rollout dates",
    ]
    assert [turn.content for turn in second_history] == ["Check the March invoice"]


@pytest.mark.parametrize("model_trust", ("internal", "untrusted"))
async def test_summary_coverage_advances_only_over_turns_sent_to_the_model(
    model_trust: TrustLevel,
) -> None:
    world = await _world([], [], execute=False)
    first = await world.say("a" * 60_000)
    second = await world.say("b" * 50_000, via="pat")
    target = await world.conversations.summary_target(ALICE, world.conversation.id)
    assert target is not None
    batch = await world.conversations.summary_batch(ALICE, target)
    assert batch is not None
    sent: list[str] = []

    async def model(ctx: TenantContext, scope: str, transcript: str) -> tuple[str, str, TrustLevel]:
        sent.extend(turn["text"] for turn in json.loads(transcript)["messages"])
        return "First part", "scripted", model_trust

    summary = await summarize_batch(
        ALICE,
        target,
        batch,
        "manual",
        summarize=model,
        clock=world.clock,
        ids=world.id,
    )
    assert summary is not None and summary.upto_message_id == first.id
    assert sent == [first.text]
    assert summary.trust == model_trust
    assert await world.conversations.save_summary(ALICE, target, summary)

    next_target = await world.conversations.summary_target(ALICE, world.conversation.id)
    assert next_target is not None
    next_batch = await world.conversations.summary_batch(ALICE, next_target)
    assert next_batch is not None
    updated = await summarize_batch(
        ALICE, next_target, next_batch, "manual", summarize=model, clock=world.clock, ids=world.id
    )
    assert updated is not None and updated.upto_message_id == second.id
    assert updated.trust == "untrusted"
    assert updated.provenance == {"kind": "provider", "ref": f"summary:{updated.id}"}
    assert sent == [first.text, second.text]


async def test_labeled_routing_corpus() -> None:
    tests = Path(__file__).resolve().parents[1]
    cases = [
        json.loads(line)
        for line in (tests / "fixtures/routing/conversation.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert len({case["text"] for case in cases}) >= 200
    classified_ms: list[float] = []
    explicit_ms: list[float] = []
    matches = 0
    for sample in cases:
        task_id = UUID(int=3850)
        explicit = sample.get("explicit", False)
        model = sample["model"]
        if model is not None and model.get("task_id") == "current":
            model["task_id"] = str(task_id)
        script = None if model is None else ModelReply(json.dumps(model), (), "routing-replay")
        world = await _world([], [script], execute=False)
        several(world)
        task = await world.tasks.create(
            ALICE,
            TaskDraft(
                task_id, world.bot_id, sample["task"], {}, conversation_id=world.conversation.id
            ),
            world.clock.now(),
        )
        message = await world.say(sample["text"].replace("{task_id}", str(task.id)))
        started = perf_counter()
        (decision,) = await world.supervisor.route(ALICE, world.conversation, message)
        (explicit_ms if explicit else classified_ms).append((perf_counter() - started) * 1000)
        matches += int(decision.decision == sample["expected"])
        if sample.get("uncertain", False):
            assert decision.decision == "ask", sample["text"]
        if sample["expected"] == "steer":
            assert decision.task_id == task.id, sample["text"]
        assert len(world.classifier.calls) == (0 if explicit else 1)
    assert matches / len(cases) >= 0.90
    budgets = json.loads((tests.parent / "bench/budgets.json").read_text(encoding="utf-8"))
    assert quantiles(explicit_ms, n=100)[94] < budgets["supervision_p95_ms"]["explicit_route"]
    assert quantiles(classified_ms, n=100)[94] < budgets["supervision_p95_ms"]["classified_route"]


@pytest.mark.parametrize("available", [True, False])
async def test_trigger_input_is_private_and_never_part_of_system_instructions(
    available, monkeypatch
):
    world = await _world([_reply("Reviewed")], [])
    task_id = world.id()

    async def load(ctx, key):
        assert ctx == ALICE and key == task_id
        return (
            {"source": "webhook", "payload": {"note": "private-hook-marker"}} if available else None
        )

    monkeypatch.setattr(world.supervisor, "_trigger_input", load)
    draft = TaskDraft(
        task_id,
        world.bot_id,
        "Review report",
        {"kind": "trigger", "source": "trigger", "trust": "untrusted"},
        description="Report",
        trigger_id=world.id(),
    )
    await world.tasks.create(ALICE, draft, world.clock.now())
    assert await world.supervisor.start_queued(ALICE, world.bot_id)
    await world.supervisor.wait_idle()
    current = await world.tasks.get(ALICE, task_id)
    assert current.description == "Report"
    [run] = await world.tasks.runs(ALICE, task_id)
    assert run.tainted_by == (f"task:{task_id}",)
    if not available:
        assert current.status == "failed" and run.error_code == "trigger_context_unavailable"
        assert not world.agent.calls
        return
    assert current.status == "done"
    [request] = world.agent.calls
    assert [m.role for m in request.messages if "private-hook-marker" in (m.content or "")] == [
        "user"
    ]


def _enable_wake(world, monkeypatch):
    from mantle.gateway.wake import PrepareWake
    from mantle.substrate.inbox_fakes import InMemoryInboxStore
    from mantle.substrate.usage_fakes import InMemoryUsageStore

    events = world.tasks._events
    world.tasks.conversations = world.conversations

    async def candidates(ctx, ids):
        return ()

    wake = PrepareWake(
        world.tasks,
        InMemoryUsageStore(events),
        InMemoryInboxStore(events),
        candidates,
        world.clock,
        world.conversations,
    )
    monkeypatch.setattr(world.supervisor, "_transaction", events.unit_of_work)
    monkeypatch.setattr(world.supervisor, "_wake", wake)
    return wake


async def test_wake_notice_only_on_resume_and_never_as_chat_history(monkeypatch):
    world = await _world(
        [_reply("", ("ask_user", {"question": "Which week?"})), _reply("Next week planned.")], []
    )
    _enable_wake(world, monkeypatch)
    chat = world.conversation
    await world.supervisor.handle(ALICE, chat, await world.say("Plan my week"))
    await world.supervisor.wait_idle()
    (question,) = await world.bot_messages()
    assert question.task_id
    (run,) = await world.tasks.runs(ALICE, question.task_id)
    assert "wake" not in run.checkpoint
    answer = await world.say("Next week", reply_to=question.id)
    await world.supervisor.handle(ALICE, chat, answer)
    await world.supervisor.wait_idle()
    saved = await world.tasks.get_run(ALICE, run.id)
    assert saved.status == "done" and saved.checkpoint["wake"]["cause"] == "resumed after user"
    page = await world.conversations.messages(ALICE, chat.id, limit=20)
    [notice] = [item for item in page if item.role == "system"]
    assert notice.run_id == run.id and notice.content[0]["kind"] == "wake"
    assert saved.checkpoint["wake"]["changes_since"] == ["user.message: 1"]
    assert all(notice.text not in message.content for message in world.agent.calls[-1].messages)
    assert any(
        "Wake: resumed after user" in message.content for message in world.agent.calls[-1].messages
    )


async def test_trigger_hands_off_previous_result_as_data_only(monkeypatch):
    world = await _world([_reply("Next: inspect split B."), _reply("Checked.")], [])
    _enable_wake(world, monkeypatch)

    async def load(ctx, key):
        return {"payload": "PRIVATE-MARKER"}

    monkeypatch.setattr(world.supervisor, "_trigger_input", load)
    trigger_id = world.id()
    for _ in range(2):
        draft = TaskDraft(
            world.id(),
            world.bot_id,
            "Night job",
            {
                "kind": "trigger",
                "source": "trigger",
                "trust": "untrusted",
                "generation": 2,
                "bot_version": 1,
            },
            trigger_id=trigger_id,
            scope_id=f"user:{ALICE.user_id}/agent:helper",
        )
        await world.tasks.create(ALICE, draft, world.clock.now())
        await world.supervisor.start_queued(ALICE, world.bot_id)
        await world.supervisor.wait_idle()
        (run,) = await world.tasks.runs(ALICE, draft.id)
        assert run.status == "done" and "wake" in run.checkpoint
        assert "PRIVATE-MARKER" not in repr(run.checkpoint) and "split B" not in repr(
            run.checkpoint
        )
        world.clock.advance(timedelta(days=1))
    assert len(world.agent.calls) == 2
    messages = world.agent.calls[-1].messages
    assert [m.role for m in messages if "split B" in m.content] == ["user"]
    assert not any("PRIVATE-MARKER" in m.content and m.role == "system" for m in messages)
    assert not await world.conversations.messages(ALICE, world.conversation.id, limit=10)


async def test_prepare_wake_enforces_read_scope_devices_and_window_expiry(monkeypatch):
    from dataclasses import replace
    from decimal import Decimal

    from mantle.runtime.placement import Candidate
    from mantle.substrate.usage_protocol import LimitDraft, QuotaWindow

    world = await _world([], [], execute=False)
    prepare = _enable_wake(world, monkeypatch)
    bot = await world.supervisor._bots.get(ALICE, world.bot_id)
    device, offline, denied = world.id(), world.id(), world.id()

    async def candidates(ctx, allowed):
        assert set(allowed) == {device, offline}
        return tuple(
            Candidate(i, ctx.user_id, i != offline, frozenset(), ())
            for i in (device, offline, denied)
        )

    prepare = replace(prepare, candidates=candidates)
    bot = replace(bot, home_device=device, allowed_devices=[offline])
    now = world.clock.now()
    task = await world.tasks.create(
        ALICE, TaskDraft(world.id(), bot.id, "Report", {}, scope_id=bot.scope_id), now
    )
    run = await world.service.start_next(ALICE, bot.id)
    run = await world.tasks.claim_run(ALICE, run.id, now)
    assert (
        await prepare(
            ALICE, bot, replace(task, scope_id=f"user:{ALICE.user_id}/agent:foreign"), run
        )
        is None
    )
    for mode in ("ask_every_time", "invalid"):
        assert (
            await prepare(
                ALICE, replace(bot, permission_mode={"preset": mode, "rules": []}), task, run
            )
            is None
        )
    for target, amount in [
        ({}, 400),
        ({"project": bot.scope_id}, 300),
        ({"bot": str(world.id())}, 900),
    ]:
        await prepare.usage.create_limit(
            ALICE,
            LimitDraft(world.id(), "private", target, "day", Decimal(amount), "tokens", "pause"),
            now,
        )
    await prepare.usage.observe(
        ALICE,
        [
            QuotaWindow(
                world.id(),
                "weekly",
                "provider",
                None,
                None,
                "requests",
                "near",
                now + timedelta(days=n),
                now,
                {"meta": "SECRET"},
            )
            for n in (1, -1)
        ],
    )
    packet = await prepare(ALICE, bot, task, run)
    assert packet.constraints == (
        "night policy: normal, quiet hours: inactive",
        "online allowed devices: 1/2",
        "day tokens left: 400 (pause)",
        "day tokens left: 300 (pause)",
        "quota weekly near: 1",
        f"device: {device}",
        "pending approvals: 0",
    )


async def test_wake_compacts_changes_tracks_questions_and_never_injects_titles():
    from dataclasses import replace

    from mantle.context.wake import WakeBuilder
    from mantle.substrate.wake_protocol import WakeFacts

    world = await _world([], [], execute=False)
    task = await world.tasks.create(
        ALICE,
        TaskDraft(
            world.id(),
            world.bot_id,
            "UNTRUSTED-TITLE",
            {
                "source": "workflow",
                "trust": "untrusted",
                "node_id": "step",
                "stop": {"metric": True},
            },
            workflow_run_id=world.id(),
        ),
        world.clock.now(),
    )
    run = await world.service.start_next(ALICE, world.bot_id)
    facts = WakeFacts(
        remaining_tokens=45,
        changes=tuple((f"record.created:data{i:02}", i >= 20, 2) for i in range(22)),
        approvals=2,
        approval_result="approved",
        questions=(world.id(),),
        waiting_tasks=(world.id(),),
    )
    packet = WakeBuilder().build(task, run, facts, ())
    assert len(packet.changes_since) == 20
    assert packet.changes_since[-1] == "6 more events; use records.query for records [untrusted]"
    assert packet.open_questions == (
        f"awaiting user task:{facts.waiting_tasks[0]}",
        f"unanswered message:{facts.questions[0]}",
    )
    assert packet.constraints == ("workflow tokens left: 45", "pending approvals: 2")
    assert "metric target" in packet.goal and "budget exhaustion" in packet.goal
    assert "UNTRUSTED-TITLE" not in packet.render(len, 4096)
    resumed = replace(
        run, checkpoint={"_wake_pending": {"reason": "approval"}, "in_flight_tool": "PRIVATE"}
    )
    packet = WakeBuilder().build(task, resumed, facts, ())
    assert packet.cause == "resumed after approval (approved)"
    assert "PRIVATE" not in packet.last_state and "verify" in packet.last_state


async def test_words_without_a_name_go_to_whoever_was_working_and_skip_members_without_access() -> (
    None
):
    world = await _world([], [None], execute=False)
    scope = f"user:{ALICE.user_id}/domain:research/project:hub"
    outsider, lead, worker = world.bot_id, UUID(int=3890), UUID(int=3891)
    for key, name in ((lead, "研究伙伴"), (worker, "Claude")):
        draft = BotDraft(key, f"b{key.int}", name, "#4f46e5", sample_template(), projects=(scope,))
        await world.supervisor._bots.create(ALICE, draft, START)
    chat = replace(world.conversation, scope_id=scope, bot_ids=[outsider, lead, worker])

    async def route(text: str) -> RouteDecision:
        (decision,) = await world.supervisor.route(ALICE, chat, await world.say(text))
        return decision

    world.tasks._bots = lambda ctx, key: (3, "active")
    # The first member cannot open the project, so the next one leads.
    assert (await route("看看进度")).bot_id == lead
    task = TaskDraft(
        world.id(), worker, "先验", {"kind": "user"}, conversation_id=world.conversation.id
    )
    await world.tasks.create(ALICE, task, world.clock.now())
    asked = await route("路径别写进去")
    assert (asked.decision, asked.bot_id, asked.candidates) == ("ask", worker, (task.id,))
    world.classifier._replies += [_classified("steer", 0.9, task.id), _classified("new_task", 0.9)]
    steer = await route("路径别写进去")
    assert (steer.decision, steer.task_id) == ("steer", task.id)
    fresh = await route("另外查一下新论文")
    assert (fresh.decision, fresh.bot_id) == ("new_task", lead)


async def test_picking_an_offered_answer_resumes_the_task_once() -> None:
    ask = {"question": "Which week?", "options": ["Next  week", "Next week", " ", "This week"]}
    world = await _world(
        [
            _reply("", ("ask_user", ask)),
            _reply("", ("ask_user", {"question": "Which day?", "options": ["Monday"]})),
            _reply("Planned."),
        ],
        [],
    )
    chat = world.conversation
    await world.supervisor.handle(ALICE, chat, await world.say("Plan my week"))
    await world.supervisor.wait_idle()
    (question,) = await world.bot_messages()
    assert question.content == [
        {
            "type": "choice",
            "question_id": "question",
            "prompt": "Which week?",
            "options": [{"id": "o1", "label": "Next week"}, {"id": "o2", "label": "This week"}],
        }
    ]
    # Read later as plain text, "the second one" still makes sense.
    assert question.text == "Which week?\n- Next week\n- This week"
    assert await world.supervisor.choose(ALICE, question, "o3") is None
    assert await world.supervisor.choose(TenantContext(UUID(int=77)), question, "o1") is None
    decision = await world.supervisor.choose(ALICE, question, "o2")
    assert decision is not None and (decision.decision, decision.task_id) == (
        "answer",
        question.task_id,
    )
    await world.supervisor.wait_idle()
    page = await world.conversations.messages(ALICE, chat.id, limit=20)
    (said,) = [m for m in page if m.author_kind == "user" and m.reply_to == question.id]
    assert (said.text, said.task_id) == ("This week", question.task_id)
    assert said.trust_for(ALICE.user_id) == "trusted"
    assert any((m.role, m.content) == ("user", "This week") for m in world.agent.calls[1].messages)
    # The answered card and any older one are closed; only the question asked last is open.
    current = await world.conversations.get_message(ALICE, question.id)
    assert current is not None and current.content[0]["answered"] == "o2"
    assert await world.supervisor.choose(ALICE, current, "o1") is None
    assert await world.supervisor.choose(ALICE, question, "o1") is None
    second = (await world.bot_messages())[-1]
    assert await world.supervisor.choose(ALICE, second, "o1") is not None
    await world.supervisor.wait_idle()
    assert (await world.bot_messages())[-1].text == "Planned."


async def test_a_question_answered_in_words_cannot_be_picked_afterwards() -> None:
    ask = {"question": "Which week?", "options": ["Next week"]}
    world = await _world([_reply("", ("ask_user", ask)), _reply("Planned.")], [])
    await world.supervisor.handle(ALICE, world.conversation, await world.say("Plan my week"))
    await world.supervisor.wait_idle()
    (question,) = await world.bot_messages()
    answer = await world.say("In May", reply_to=question.id)
    await world.supervisor.handle(ALICE, world.conversation, answer)
    await world.supervisor.wait_idle()
    assert await world.supervisor.choose(ALICE, question, "o1") is None
    assert len(world.agent.calls) == 2


def test_marks_for_outside_text_do_not_reach_the_chat() -> None:
    marked = '<external source="device:1">Both runs agree.</external>\n\nDone <b>'
    assert _safe_reply(marked) == "Both runs agree.\nDone <b>"
