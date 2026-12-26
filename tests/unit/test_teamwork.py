"""Several named bots do one thing together (0022)."""

from datetime import timedelta
from uuid import UUID

import pytest
from test_group_chat import CODER, ME, NAMES, PARTNER, RUNNER, Room

from mantle.runtime.group_chat import find_mentions
from mantle.runtime.teamwork import team_note, wants_team
from mantle.runtime.tools import ToolContext
from mantle.substrate.tasks_protocol import Task, TaskDraft, TaskFilter, TaskNotFound, Transition
from mantle.substrate.teams_protocol import LATE_AFTER, Team, team_of

ASK = "@研究伙伴 @实验员 @代码助手 把这批资料核对一遍，写成综述"


class Team3(Room):
    async def ask(self, text: str = ASK, **fields: object) -> tuple:
        message = await self.post(text, **fields)
        return await self.supervisor.handle(ME, self.chat, message)

    async def rows(self) -> list[Task]:
        return await self.tasks.list_tasks(ME, TaskFilter(), limit=200)

    async def team(self) -> Team:
        rows = await self.rows()
        found = team_of(rows, next(t for t in rows if "team" in t.created_by))
        assert found is not None
        return found

    async def begin(self, bot: UUID) -> ToolContext:
        """The bot's queued task starts, unless routing has started it."""
        self.clock.advance(timedelta(seconds=1))
        await self.tasks.start_next(ME, bot, self.ids(), self.clock.now(), user_limit=10)
        filters = TaskFilter(bot_id=bot, status="running")
        task = (await self.tasks.list_tasks(ME, filters))[0]
        run = (await self.tasks.runs(ME, task.id))[-1]
        return ToolContext(ME, await self.member(bot), task, run)

    async def end(self, task: Task, text: str = "", to: str = "done", **why: str) -> bool:
        """The task ends, and its durable job runs."""
        if text:
            await self.post(text, task.bot_id, task.id)
        self.clock.advance(timedelta(seconds=1))
        await self.tasks.transition(ME, task.id, Transition(to, **why), None, self.clock.now())
        return await self.replies().deliver(ME, task.id)

    async def give(self, call: ToolContext, to: str, request: str, **args: object) -> Task:
        self.clock.advance(timedelta(seconds=1))
        result = await self.tool().handler(call, {"to": to, "request": request, **args})
        assert result.ok
        return next(t for t in await self.handed() if t.title == request)

    async def split(self) -> tuple[ToolContext, Task, Task]:
        await self.ask()
        lead = await self.begin(PARTNER)
        first = await self.give(lead, "runner", "核对数据", report_back=False)
        second = await self.give(lead, "coder", "核对代码")
        return lead, first, second

    async def merges(self) -> list[Task]:
        rows = [t for t in await self.rows() if "results" in t.created_by]
        return sorted(rows, key=lambda t: (t.created_at, t.id))


@pytest.fixture
async def room() -> Team3:
    room = Team3()
    await room.open(PARTNER, RUNNER, CODER)
    return room


@pytest.mark.parametrize(
    ("text", "chosen", "expected"),
    [
        (ASK, None, True),
        ("@研究伙伴 @实验员 对一下 v3", None, True),
        ("@研究伙伴 @实验员 你们各自说说看法", None, False),
        ("@研究伙伴 @实验员 大家怎么看", None, False),
        ("@研究伙伴 @实验员 分别给出结论", None, False),
        ("@研究伙伴 @实验员 分别核对第一章和第二章，合成一份", None, True),
        ("@研究伙伴 @实验员 两种方案你们都投票", None, False),
        ("@所有人 汇报进度", None, False),
        ("@所有人 一起写综述", True, True),
        (ASK, False, False),
    ],
)
async def test_the_words_decide_unless_the_user_chose(
    room: Team3, text: str, chosen: bool | None, expected: bool
) -> None:
    provenance = {} if chosen is None else {"together": chosen}
    message = await room.post(text, provenance=provenance)
    asked = find_mentions(text, [await room.member(key) for key, _, _ in NAMES])
    assert wants_team(message, asked, text) is expected
    decisions = await room.supervisor.route(ME, room.chat, message)
    assert (len(decisions) == 1) is expected
    assert bool(decisions[0].team) is expected


async def test_the_first_named_bot_leads_and_only_it_starts(room: Team3) -> None:
    (decision,) = await room.ask("@代码助手 @研究伙伴 一起改好训练脚本")
    assert (decision.decision, decision.bot_id) == ("new_task", CODER)
    (task,) = await room.rows()
    assert task.created_by["team"] == [str(CODER), str(PARTNER)]
    team = await room.team()
    assert (team.lead, team.members, team.state) == (CODER, (CODER, PARTNER), "splitting")


async def test_the_lead_is_woken_once_with_every_result(room: Team3) -> None:
    lead, first, second = await room.split()
    # The lead hears about every part, whatever it asked for.
    assert "reply_task_id" in first.created_by and first.created_by["team"]
    assert not await room.end(lead.task, "分工：……")
    assert (await room.team()).state == "working" and not await room.merges()
    one, two = await room.begin(RUNNER), await room.begin(CODER)
    assert not await room.end(one.task, "数据没问题")
    assert not await room.merges()
    assert await room.end(two.task, "第 3 行有错")
    (merge,) = await room.merges()
    assert merge.bot_id == PARTNER and merge.created_by["results"] == [
        str(first.id),
        str(second.id),
    ]
    assert "数据没问题" in merge.description and "第 3 行有错" in merge.description
    assert merge.created_by["continues"] == str(lead.task.id)
    # The jobs may run again.
    for task in (first, second, lead.task):
        assert not await room.replies().deliver(ME, task.id)
    assert len(await room.merges()) == 1 and (await room.team()).state == "merging"
    last = await room.begin(PARTNER)
    assert not await room.end(last.task, "综述在此")
    team = await room.team()
    assert team.state == "done" and not team.open


async def test_nobody_is_woken_while_the_lead_still_does_its_own_part(room: Team3) -> None:
    lead, *_ = await room.split()
    one, two = await room.begin(RUNNER), await room.begin(CODER)
    assert not await room.end(one.task, "好") and not await room.end(two.task, "好")
    assert await room.end(lead.task, "我的部分也好了")
    assert len(await room.merges()) == 1


async def test_a_part_that_builds_on_another_is_handed_out_next(room: Team3) -> None:
    await room.ask()
    lead = await room.begin(PARTNER)
    await room.give(lead, "runner", "先核对")
    await room.end(lead.task)
    assert await room.end((await room.begin(RUNNER)).task, "核对好了")
    again = await room.begin(PARTNER)
    await room.give(again, "coder", "再成文")
    assert not await room.end(again.task, "交给代码助手成文")
    assert await room.end((await room.begin(CODER)).task, "成文")
    first, second = await room.merges()
    assert len(first.created_by["results"]) == len(second.created_by["results"]) == 1
    assert "成文" in second.description and "核对好了" not in second.description


async def test_what_a_member_passes_on_comes_back_to_it_before_the_lead(room: Team3) -> None:
    await room.ask()
    lead = await room.begin(PARTNER)
    part = await room.give(lead, "runner", "核对")
    await room.end(lead.task)
    member = await room.begin(RUNNER)
    await room.give(member, "coder", "帮我看代码")
    assert not await room.end(member.task, "先等代码助手")
    helper = await room.begin(CODER)
    # First the member hears back; the lead only gets what the member makes of it.
    assert await room.end(helper.task, "代码没错")
    assert not await room.merges()
    back = await room.begin(RUNNER)
    assert back.task.created_by["source"] == "bot_handoff_reply" and back.task.created_by["team"]
    assert await room.end(back.task, "全部核对完")
    (merge,) = await room.merges()
    assert merge.created_by["results"] == [str(part.id)]
    assert "全部核对完" in merge.description and "先等代码助手" not in merge.description


@pytest.mark.parametrize(("to", "words"), [("failed", "没有完成"), ("cancelled", "被用户停止")])
async def test_a_failed_or_stopped_part_is_for_the_lead_to_settle(
    room: Team3, to: str, words: str
) -> None:
    lead, *_ = await room.split()
    await room.end(lead.task)
    one, two = await room.begin(RUNNER), await room.begin(CODER)
    await room.end(one.task, "好")
    assert await room.end(two.task, to=to)
    (merge,) = await room.merges()
    assert words in merge.description and "好" in merge.description


async def test_an_offline_device_does_not_hold_the_team_for_ever(room: Team3) -> None:
    lead, first, second = await room.split()
    await room.end(lead.task)
    one, two = await room.begin(RUNNER), await room.begin(CODER)
    assert not await room.end(two.task, to="waiting", waiting_on="device", reason="offline")
    assert not await room.end(one.task, "数据没问题")
    assert not await room.merges()
    room.clock.advance(LATE_AFTER)
    assert await room.replies().deliver(ME, second.id)
    assert not await room.replies().deliver(ME, second.id)
    (merge,) = await room.merges()
    assert merge.created_by["results"] == [str(first.id)]
    assert merge.created_by["late"] == [str(second.id)]
    assert "设备离线" in merge.description
    await room.end((await room.begin(PARTNER)).task, "先给数据部分")
    # Back later: reported once more.
    await room.tasks.transition(ME, second.id, Transition("running"), None, room.clock.now())
    assert await room.end(second, "代码也没问题")
    assert (await room.merges())[-1].created_by["results"] == [str(second.id)]


async def test_a_question_to_the_user_is_waited_for(room: Team3) -> None:
    lead, *_ = await room.split()
    await room.end(lead.task)
    one, two = await room.begin(RUNNER), await room.begin(CODER)
    await room.end(one.task, "好")
    await room.end(two.task, to="waiting", waiting_on="user", reason="哪个版本？")
    room.clock.advance(LATE_AFTER * 3)
    assert not await room.replies().deliver(ME, two.task.id) and not await room.merges()
    # Words without a name answer it, though the lead is who such words go to otherwise.
    (answer,) = await room.supervisor.route(ME, room.chat, await room.post("v3"))
    assert (answer.decision, answer.task_id) == ("answer", two.task.id)


async def test_words_midway_go_to_the_lead_and_a_name_to_that_bot(room: Team3) -> None:
    lead, first, _ = await room.split()
    (while_splitting,) = await room.ask("重点看第三部分")
    assert (while_splitting.decision, while_splitting.task_id) == ("steer", lead.task.id)
    await room.end(lead.task)
    (named,) = await room.ask("@实验员 只看 v3")
    assert named.bot_id == RUNNER and named.team == ()
    (later,) = await room.ask("还要有图")
    root = (await room.team()).root.id
    assert (later.decision, later.bot_id, later.team_root) == ("new_task", PARTNER, root)
    extra = await room.begin(PARTNER)
    assert extra.task.created_by["root"] == str(root)
    one, two = await room.begin(RUNNER), await room.begin(CODER)
    assert one.task.id == first.id
    await room.end(one.task, "好")
    await room.end(two.task, "好")
    # The lead is still answering the user: one wake, afterwards.
    assert not await room.merges()
    assert await room.end(extra.task, "知道了") and len(await room.merges()) == 1


async def test_newer_work_of_the_user_is_not_taken_for_the_team(room: Team3) -> None:
    await room.split()
    draft = TaskDraft(room.ids(), CODER, "另一件事", {"kind": "user"}, conversation_id=room.chat.id)
    room.clock.advance(timedelta(seconds=1))
    await room.tasks.create(ME, draft, room.clock.now())
    message = await room.post("快一点")
    (decision,) = await room.supervisor.route(ME, room.chat, message)
    assert decision.team_root is None


async def test_what_follows_a_finished_team_is_a_new_round(room: Team3) -> None:
    lead, *_ = await room.split()
    root = lead.task.id
    await room.end(lead.task)
    for bot in (RUNNER, CODER):
        await room.end((await room.begin(bot)).task, "好")
    merge = await room.begin(PARTNER)
    await room.end(merge.task, "综述")
    (decision,) = await room.ask("第二节写短一点")
    assert (decision.bot_id, decision.continues) == (PARTNER, merge.task.id)
    assert decision.team == (PARTNER, RUNNER, CODER) and decision.team_root is None
    (task,) = [t for t in await room.rows() if t.title == "第二节写短一点"]
    found = team_of(await room.rows(), task)
    assert found is not None and found.root.id == task.id != root


async def test_stopping_the_team_wakes_nobody(room: Team3) -> None:
    lead, first, second = await room.split()
    await room.end(lead.task)
    one = await room.begin(RUNNER)
    await room.tasks.stop_team(ME, lead.task.id, room.clock.now())
    for task in (first, second):
        assert not await room.end(task, to="cancelled")
    assert not await room.replies().deliver(ME, one.task.id) and not await room.merges()
    team = await room.team()
    assert team.state == "stopped" and not team.open
    with pytest.raises(TaskNotFound):
        await room.tasks.stop_team(ME, room.ids(), room.clock.now())


async def test_everyone_is_told_what_their_place_is(room: Team3) -> None:
    lead, *_ = await room.split()
    members = [await room.member(key) for key, _, _ in NAMES]
    team, now = await room.team(), room.clock.now()

    def told(bot: UUID, team: Team, task: Task) -> str:
        return team_note(next(m for m in members if m.id == bot), team, task, members, now)

    alone = Team(team.root, (team.root,))
    assert "Hand out with bots.handoff" in told(PARTNER, alone, team.root)
    midway = told(PARTNER, team, team.root)
    assert "核对数据" in midway and "working" in midway
    assert "led by 研究伙伴" in told(RUNNER, team, team.parts[0])
    await room.end(lead.task)
    for bot in (RUNNER, CODER):
        await room.end((await room.begin(bot)).task, "好")
    team, (merge,) = await room.team(), await room.merges()
    assert "ONE finished result" in told(PARTNER, team, merge)
    assert "handed back" in told(PARTNER, team, merge)
    await room.tasks.stop_team(ME, team.root.id, now)
    assert told(PARTNER, await room.team(), merge) == ""


async def test_a_run_starts_with_the_note_for_its_bot(
    room: Team3, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Built-in and local agents both read it from the handle."""
    heard: dict[UUID, str] = {}

    async def listen(handle) -> None:  # noqa: ANN001
        heard[handle.bot.id] = handle.instructions

    async def nothing(*_: object) -> None: ...

    monkeypatch.setattr(room.supervisor, "_stream", listen)
    monkeypatch.setattr(room.supervisor, "_left_unread", nothing)
    lead, *_ = await room.split()
    member = await room.begin(RUNNER)
    for call in (lead, member):
        await room.supervisor._execute_run(ME, call.run)
    assert "You lead this team" in heard[PARTNER] and "led by 研究伙伴" in heard[RUNNER]
