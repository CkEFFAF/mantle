"""Mentions, the chat around a task, bot handoffs and activity markers (0015)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from mantle.convo.activity import activity_of
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import external_text
from mantle.runtime.agent import AgentRuntime
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.group_chat import (
    BACKGROUND_MESSAGES,
    chat_background,
    find_mentions,
    still_said,
)
from mantle.runtime.handoffs import (
    HandoffReplies,
    build_handoff_reader,
    build_handoff_tool,
    roster_note,
)
from mantle.runtime.supervisor import Supervisor, conversation_history
from mantle.runtime.tasks import TaskService
from mantle.runtime.tools import ToolContext, ToolError, ToolRegistry
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import Bot, BotDraft
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.conversations_protocol import (
    Conversation,
    ConversationDraft,
    Message,
    MessageDraft,
    validate_content,
)
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.handoff_documents_fakes import InMemoryHandoffDocumentStore
from mantle.substrate.run_limits_fakes import InMemoryRunLimitStore
from mantle.substrate.run_limits_protocol import RANGES, RunLimits
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import Task, TaskDraft, TaskFilter, Transition

ME = TenantContext(UUID(int=7100))
ROOT = f"user:{ME.user_id}"
START = datetime(2026, 12, 22, 9, tzinfo=UTC)
PARTNER, RUNNER, CODER = UUID(int=7201), UUID(int=7202), UUID(int=7203)
NAMES = (
    (PARTNER, "partner", "研究伙伴"),
    (RUNNER, "runner", "实验员"),
    (CODER, "coder", "代码助手"),
)


class Room:
    supervisor: Supervisor
    chat: Conversation

    def __init__(self) -> None:
        self.clock = FakeClock(START)
        events = self.events = InMemoryEventLog(self.clock)
        self.bots = InMemoryBotStore(events)
        known = {key for key, _, _ in NAMES}
        self.tasks = InMemoryTaskStore(
            events, lambda ctx, bot: (3, "active") if bot in known else None
        )
        self.conversations = InMemoryConversationStore(
            events, lambda ctx, bot: bot in known, lambda ctx, scope: scope.startswith(ROOT)
        )
        self.documents = InMemoryHandoffDocumentStore(self._owns)
        self._next = 0x01900000_0000_7000_8000_000000000000

    async def _owns(self, ctx: TenantContext, task: UUID) -> bool:
        return await self.tasks.get(ctx, task) is not None

    def ids(self) -> UUID:
        self._next += 1
        return UUID(int=self._next)

    async def open(self, *members: UUID) -> "Room":
        for key, slug, name in NAMES:
            await self.bots.create(
                ME, BotDraft(key, slug, name, "#4f46e5", sample_template()), START
            )
        service = TaskService(self.tasks, self.clock, self.ids)
        model = ScriptedModel([])
        runtime = AgentRuntime(
            model=model,
            tasks=self.tasks,
            service=service,
            registry=ToolRegistry([]),
            clock=self.clock,
        )
        self.supervisor = Supervisor(
            clock=self.clock,
            ids=self.ids,
            tasks=self.tasks,
            service=service,
            bots=self.bots,
            conversations=self.conversations,
            runtime=runtime,
            model=model,
            execute=False,
        )
        self.chat = await self.conversations.create(
            ME,
            ConversationDraft(self.ids(), "project", ROOT + "/project:hub", None, members),
            START,
        )
        return self

    async def post(
        self, text: str, bot: UUID | None = None, task: UUID | None = None, **fields: object
    ) -> Message:
        self.clock.advance(timedelta(seconds=1))
        content, plain = validate_content([{"type": "text", "text": text}])
        draft = MessageDraft(
            self.ids(),
            self.chat.id,
            "bot" if bot else "user",
            bot or ME.user_id,
            "assistant" if bot else "user",
            content,
            plain,
            task_id=task,
        )
        return await self.conversations.post(ME, replace(draft, **fields), self.clock.now())

    async def member(self, key: UUID) -> Bot:
        bot = await self.bots.get(ME, key)
        assert bot is not None
        return bot

    async def running(self, bot: UUID, created_by: dict | None = None) -> ToolContext:
        task = await self.tasks.create(
            ME,
            TaskDraft(self.ids(), bot, "分析 v3", created_by or {}, conversation_id=self.chat.id),
            self.clock.now(),
        )
        run = await self.tasks.start_next(ME, bot, self.ids(), self.clock.now(), user_limit=10)
        assert run is not None and run.task_id == task.id
        live = await self.tasks.get(ME, task.id)
        assert live is not None
        return ToolContext(ME, await self.member(bot), live, run)

    def tool(self, run_limits=None):  # noqa: ANN001, ANN201
        return build_handoff_tool(
            tasks=self.tasks,
            bots=self.bots,
            conversations=self.conversations,
            ids=self.ids,
            clock=self.clock,
            documents=self.documents,
            transaction=self.events.unit_of_work,
            run_limits=run_limits,
        )

    def replies(self) -> HandoffReplies:
        return HandoffReplies(
            self.tasks,
            self.bots,
            self.conversations,
            self.clock,
            self.documents,
            self.ids,
            self.events.unit_of_work,
        )

    async def handed(self) -> list[Task]:
        rows = await self.tasks.list_tasks(ME, TaskFilter(), limit=200)
        return [t for t in rows if t.created_by.get("source") == "bot_handoff"]


@pytest.fixture
async def room() -> Room:
    return await Room().open(PARTNER, RUNNER, CODER)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("@实验员 看一下", [RUNNER]),
        ("@实验员看一下", [RUNNER]),
        ("请@runner看一下", [RUNNER]),
        ("＠Runner 看一下", [RUNNER]),
        ("@partner @代码助手 一起看", [PARTNER, CODER]),
        ("@所有人 汇报", [PARTNER, RUNNER, CODER]),
        ("@everyone 汇报", [PARTNER, RUNNER, CODER]),
        ("mR@runner 26.4", []),
        ("me@coder.com", []),
        ("@runner-two 在吗", []),
        ("没有点名", []),
    ],
)
async def test_mentions(room: Room, text: str, expected: list[UUID]) -> None:
    members = [await room.member(key) for key, _, _ in NAMES]
    assert [bot.id for bot in find_mentions(text, members).bots] == expected


async def test_shared_names_are_unresolved_but_a_slug_settles_it(room: Room) -> None:
    first, second = await room.member(PARTNER), await room.member(RUNNER)
    twins = [replace(first, name="助手"), replace(second, name="助手")]
    assert find_mentions("@助手 在吗", twins).unresolved
    assert [b.id for b in find_mentions("@runner 在吗", twins).bots] == [RUNNER]
    # Only an opening name addresses someone, and a single bot is never in doubt.
    assert not find_mentions("用 @dataclass 重写", twins).unresolved
    assert not find_mentions("@dataclass 怎么用", twins[:1]).unresolved


async def test_asking_several_bots_for_their_view_starts_a_task_for_each(room: Room) -> None:
    message = await room.post("@实验员 @代码助手 各自说说 v3")
    decisions = await room.supervisor.handle(ME, room.chat, message)
    assert [(d.decision, d.bot_id) for d in decisions] == [
        ("new_task", RUNNER),
        ("new_task", CODER),
    ]
    tasks = await room.tasks.list_tasks(ME, TaskFilter())
    assert {t.bot_id for t in tasks} == {RUNNER, CODER}
    history = conversation_history(room.conversations)
    for task in tasks:
        assert [turn.content for turn in await history(ME, task)] == [message.text]


async def test_an_unknown_name_asks_instead_of_going_to_the_first_bot(room: Room) -> None:
    message = await room.post("@审稿人 看一下")
    (decision,) = await room.supervisor.handle(ME, room.chat, message)
    assert decision.decision == "ask" and not await room.tasks.list_tasks(ME, TaskFilter())
    page = await room.conversations.messages(ME, room.chat.id)
    card = page[-1]
    options = card.content[0]["options"]
    assert [o["label"] for o in options] == ["研究伙伴", "实验员", "代码助手"]
    assert await room.supervisor.choose(ME, card, "b" + "a" * 26) is None
    chosen = await room.supervisor.choose(ME, card, options[1]["id"])
    assert chosen is not None and (chosen.decision, chosen.bot_id) == ("new_task", RUNNER)


async def test_replying_to_one_bot_while_naming_another_goes_to_the_named_one(room: Room) -> None:
    call = await room.running(PARTNER)
    said = await room.post("我在看", PARTNER, call.task.id)
    plain = await room.post("继续", reply_to=said.id)
    (kept,) = await room.supervisor.route(ME, room.chat, plain)
    assert (kept.decision, kept.task_id) == ("steer", call.task.id)
    other = await room.post("@实验员 你来", reply_to=said.id)
    (moved,) = await room.supervisor.route(ME, room.chat, other)
    assert (moved.decision, moved.bot_id) == ("new_task", RUNNER)


async def test_background_names_authors_and_leaves_out_the_tasks_own_turns(room: Room) -> None:
    first, second = await room.running(PARTNER), await room.running(RUNNER)
    await room.post("结论是 42", PARTNER, first.task.id, trust="untrusted")
    await room.post("我自己的话", RUNNER, second.task.id)
    streaming = await room.post("写到一半", PARTNER, first.task.id, status="streaming")
    args = {"conversation_id": room.chat.id, "task_id": second.task.id, "reader": RUNNER}
    (item,) = await chat_background(room.conversations, room.bots, ME, window_tokens=8192, **args)
    assert "研究伙伴" in item.text and "结论是 42" in item.text and item.trust == "untrusted"
    assert streaming.id != item.id
    for n in range(10):
        await room.post(f"{n}" + "长" * 5000, PARTNER, first.task.id)
    rows = await chat_background(room.conversations, room.bots, ME, window_tokens=8192, **args)
    assert len(rows) == BACKGROUND_MESSAGES and all(len(r.text) < 300 for r in rows)
    # Out of the latest few is not taken back; redacted, changed or from elsewhere is.
    for shown in (item, rows[0]):
        said = await room.conversations.get_message(ME, shown.id)
        assert said is not None and still_said(said, room.chat.id, shown.text)
        assert still_said(said, room.chat.id, said.text)
        for gone in (None, replace(said, status="redacted"), replace(said, text="另一句")):
            assert not still_said(gone, room.chat.id, shown.text)
        assert not still_said(said, RUNNER, shown.text)
    # A local agent's session already holds its own earlier turns.
    own = await chat_background(
        room.conversations,
        room.bots,
        ME,
        conversation_id=room.chat.id,
        task_id=room.ids(),
        reader=PARTNER,
        window_tokens=8192,
        own=False,
    )
    assert [r.text.split("\n")[1] for r in own] == ["我自己的话"]


async def test_handoff_runs_as_the_other_bot_and_reports_back_once(room: Room) -> None:
    call = await room.running(PARTNER)
    result = await room.tool().handler(
        call, {"to": "实验员", "request": "复现 v3", "materials": ["run:12"]}
    )
    assert result.ok and "实验员" in result.content
    (task,) = await room.handed()
    assert (task.bot_id, task.parent_id, task.conversation_id) == (
        RUNNER, call.task.id, room.chat.id,
    )  # fmt: skip
    assert "run:12" in task.description and task.request_trust(ME.user_id) == "internal"
    again = await room.tool().handler(
        call, {"to": "runner", "request": "复现 v3", "materials": ["run:12"]}
    )
    assert "already" in again.content and len(await room.handed()) == 1

    replies = room.replies()
    assert not await replies.deliver(ME, task.id)
    await room.tasks.start_next(ME, RUNNER, room.ids(), room.clock.now(), user_limit=10)
    await room.post("mR@50 = 26.4", RUNNER, task.id)
    await room.tasks.transition(ME, task.id, Transition("done"), None, room.clock.now())
    assert not await replies.deliver(TenantContext(UUID(int=9)), task.id)
    assert await replies.deliver(ME, task.id)
    assert not await replies.deliver(ME, task.id)
    reply = await room.tasks.get(ME, UUID(str(task.created_by["reply_task_id"])))
    assert reply is not None and reply.bot_id == PARTNER
    assert "mR@50 = 26.4" in reply.description and "分析 v3" in reply.description
    assert reply.created_by["root"] == str(call.task.id)
    # The sender picks up its own work; asking the same bot again continues that bot's work.
    assert reply.created_by["continues"] == str(call.task.id)
    assert task.created_by["continues"] is None
    await room.tool().handler(call, {"to": "实验员", "request": "再跑一个种子"})
    assert (await room.handed())[0].created_by["continues"] == str(task.id)


PLAN = "".join(f"第 {n} 步：检查 <loss> 与学习率\n" for n in range(1600))


async def _whole(room: Room, call: ToolContext, key: UUID) -> str:
    """Read a document page by page, as a bot would."""
    reader = build_handoff_reader(tasks=room.tasks, documents=room.documents)
    text, offset, pages = "", 0, 0
    while True:
        page = await reader.handler(call, {"document": str(key), "offset": offset})
        assert len(external_text(page.content, "untrusted", "x").encode()) < 32_000
        head, body = page.content.split("\n", 1)
        text, pages = text + body, pages + 1
        if "this is the end" in head:
            assert pages > 1 or len(text) < 10_000
            return text
        offset = int(head.rpartition("offset ")[2].rstrip("]"))


async def test_long_work_arrives_word_for_word_both_ways(room: Room) -> None:
    call = await room.running(PARTNER)
    patch = "--- a.py\n+++ a.py\n" + "+    x = 1\n" * 3000
    args = {
        "to": "runner",
        "request": PLAN,
        "materials": ["run:12"],
        "documents": [{"name": "补丁", "text": patch}],
    }
    assert (await room.tool().handler(call, args)).ok
    assert "already" in (await room.tool().handler(call, args)).content
    (task,) = await room.handed()
    # What goes into the prompt stays short; the rest is named, not cut away.
    assert len(task.description) < 1200 and "第 0 步" in task.description
    whole, diff = await room.documents.of_task(ME, task.id)
    assert (whole.name, diff.name) == ("完整要求", "补丁")
    assert str(whole.id) in task.description and "《补丁》" in task.description
    worker = replace(call, bot=await room.member(RUNNER), task=task)
    assert (await _whole(room, worker, whole.id)).startswith(PLAN.strip())
    assert "run:12" in whole.body and await _whole(room, worker, diff.id) == patch

    await room.tasks.start_next(ME, RUNNER, room.ids(), room.clock.now(), user_limit=10)
    await room.post(PLAN, RUNNER, task.id)
    await room.tasks.transition(ME, task.id, Transition("done"), None, room.clock.now())
    assert await room.replies().deliver(ME, task.id)
    assert not await room.replies().deliver(ME, task.id)
    reply = await room.tasks.get(ME, UUID(str(task.created_by["reply_task_id"])))
    assert reply is not None and len(reply.description) < 1200
    (result,) = await room.documents.of_task(ME, reply.id)
    back = replace(call, task=reply)
    assert result.name == "实验员 的结果" and await _whole(room, back, result.id) == PLAN
    # The sender may look up what it handed over; its own earlier task never had a document.
    assert await _whole(room, back, diff.id) == patch
    assert len(room.documents.rows) == 3


async def test_documents_stay_inside_the_work_they_came_with(room: Room) -> None:
    call = await room.running(PARTNER)
    await room.tool().handler(
        call, {"to": "runner", "request": "看附件", "documents": [{"name": "方案", "text": "秘密"}]}
    )
    (task,) = await room.handed()
    (document,) = await room.documents.of_task(ME, task.id)
    reader = build_handoff_reader(tasks=room.tasks, documents=room.documents)
    worker = replace(call, task=task)
    asked = {"document": str(document.id)}
    assert "秘密" in (await reader.handler(worker, asked)).content
    stranger = TenantContext(UUID(int=9))
    for other in (
        call,  # The task above it: nothing was given to that one.
        replace(worker, tenant=stranger),
        replace(worker, task=replace(task, id=room.ids(), parent_id=None)),
        replace(worker, task=replace(task, conversation_id=None)),
        replace(worker, task=replace(task, id=room.ids(), conversation_id=room.ids())),
    ):
        with pytest.raises(ToolError, match="No such document"):
            await reader.handler(other, asked)
    with pytest.raises(ToolError, match="characters"):
        await reader.handler(worker, {**asked, "offset": 50})
    with pytest.raises(ToolError, match="id of the document"):
        await reader.handler(worker, {"document": "x" * 36})
    with pytest.raises(ToolError, match="plain text"):
        await room.tool().handler(
            call, {"to": "coder", "request": "x", "documents": [{"name": "空", "text": " "}]}
        )
    assert len(room.documents.rows) == 1


async def test_a_document_with_outside_text_stays_marked(room: Room) -> None:
    call = replace(await room.running(PARTNER), trust="untrusted", tainted_by=("web:page",))
    await room.tool().handler(call, {"to": "runner", "request": PLAN})
    (task,) = await room.handed()
    (document,) = await room.documents.of_task(ME, task.id)
    reader = build_handoff_reader(tasks=room.tasks, documents=room.documents)
    page = await reader.handler(replace(call, task=task), {"document": str(document.id)})
    assert page.trust == "untrusted" and page.references == (f"task:{task.id}",)
    assert reader.verbatim and reader.action_class == "read"


async def test_handoff_refuses_strangers_itself_and_endless_chains(room: Room) -> None:
    call = await room.running(PARTNER)
    tool = room.tool()
    for name in ("审稿人", "研究伙伴", "所有人"):
        with pytest.raises(ToolError, match="Choose one of"):
            await tool.handler(call, {"to": name, "request": "x"})
    for n in range(RANGES["handoffs"].default):
        await tool.handler(call, {"to": "runner", "request": f"第 {n} 步"})
    with pytest.raises(ToolError, match="Too many"):
        await tool.handler(call, {"to": "coder", "request": "再来"})
    # The next bot in the chain shares the same allowance.
    task = (await room.handed())[0]
    passed = replace(call, bot=await room.member(RUNNER), task=task)
    with pytest.raises(ToolError, match="Too many"):
        await tool.handler(passed, {"to": "coder", "request": "再来"})
    alone = replace(call, task=replace(call.task, conversation_id=None))
    with pytest.raises(ToolError, match="group chat"):
        await tool.handler(alone, {"to": "runner", "request": "x"})


async def test_the_owner_sets_how_often_work_is_passed_on(room: Room) -> None:
    call, limits = await room.running(PARTNER), InMemoryRunLimitStore()
    await limits.save(ME, RunLimits(handoffs=1), room.clock.now())
    tool = room.tool(limits)
    await tool.handler(call, {"to": "runner", "request": "先跑"})
    with pytest.raises(ToolError, match="Too many"):
        await tool.handler(call, {"to": "coder", "request": "再来"})
    await limits.save(ME, RunLimits(handoffs=2, version=1), room.clock.now())
    await tool.handler(call, {"to": "coder", "request": "再来"})


async def test_outside_text_stays_untrusted_across_a_handoff(room: Room) -> None:
    call = replace(await room.running(PARTNER), trust="untrusted", tainted_by=("web:page",))
    await room.tool().handler(call, {"to": "runner", "request": "照网页做"})
    (task,) = await room.handed()
    assert task.untrusted_handoff and task.request_trust(ME.user_id) == "untrusted"


async def test_activity_explains_wakes_but_not_the_users_own_requests(room: Room) -> None:
    call = await room.running(PARTNER)
    task, key = call.task, UUID(int=1)
    assert activity_of(replace(task, created_by={"source": "learning.ask"}), {}) is None
    timed = activity_of(replace(task, trigger_id=key), {key: ("schedule", "每日晨报")})
    assert timed is not None and (timed.kind, timed.title) == ("schedule", "每日晨报")
    gone = activity_of(replace(task, trigger_id=key), {})
    assert gone is not None and gone.kind == "automation"
    note = {"source": "research.reminder", "message_id": str(key), "id": str(ME.user_id)}
    reminder = activity_of(replace(task, created_by=note), {})
    assert reminder is not None
    assert (reminder.kind, reminder.message_id, reminder.from_bot_id) == ("reminder", key, None)
    await room.tool().handler(call, {"to": "runner", "request": "复现"})
    handed = activity_of((await room.handed())[0], {})
    assert handed is not None and (handed.kind, handed.from_bot_id) == ("handoff", PARTNER)


async def test_roster_lists_only_the_others(room: Room) -> None:
    partner = await room.member(PARTNER)
    note = roster_note(partner, [partner, await room.member(RUNNER)])
    assert "实验员 (@runner)" in note and "研究伙伴" not in note
    assert roster_note(partner, [partner]) == ""
