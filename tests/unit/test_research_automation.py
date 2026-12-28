"""What goes on by itself at the high level, and when a training is looked at (0026)."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from test_group_chat import CODER, ME, PARTNER, ROOT, RUNNER
from test_teamwork import Team3
from test_teamwork import room as room

from mantle.gateway.research_automation import due_look, place_of
from mantle.gateway.routes.research_automation import _reply
from mantle.research.automation import Automations, Look, Unplanned, night
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.conversations_protocol import ConversationChanges, ConversationDraft
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.research_automation_fakes import InMemoryAutomationStore
from mantle.substrate.research_automation_protocol import (
    AUTOMATION_SOURCE,
    AutoChange,
    Automation,
    AutomationConflict,
    EndedRun,
    InvalidAutomation,
    adoptable,
    looks_of,
)
from mantle.substrate.run_limits_fakes import InMemoryRunLimitStore
from mantle.substrate.run_limits_protocol import RunLimits
from mantle.substrate.tasks_protocol import Task

HUB = ROOT + "/domain:research/project:hub"
RUN = UUID(int=0xE1)
VARIANT = UUID(int=0xE2)


class Lab:
    """A project with a built-in bot and a Claude bot."""

    def __init__(self, room: Team3) -> None:
        self.room, self.budget = room, True
        self.store = InMemoryAutomationStore({(ME.user_id, b) for b in (PARTNER, RUNNER, CODER)})
        self.limits = InMemoryRunLimitStore()
        self.duties = InMemoryDutyStore({ME.user_id: {PARTNER, RUNNER, CODER}})
        self.service = Automations(
            self.store, room.bots, self.duties, room.conversations, room.tasks, self.limits,
            room.clock, room.ids, room.events.unit_of_work, self.allowed,
        )  # fmt: skip

    async def allowed(self, *_: object) -> bool:
        return self.budget

    async def change(self, bot: UUID, **changes: Any) -> None:
        now = await self.room.bots.get(ME, bot)
        assert now is not None
        await self.room.bots.update(ME, bot, BotChanges(**changes), now.version, self.now())

    def now(self) -> datetime:
        return self.room.clock.now()

    async def level(self, **said: Any) -> Automation:
        old = await self.store.get(ME)
        return await self.store.save(ME, replace(old, **said), self.now())

    def ended(self, n: int = 1, reason: str = "finished", ref: str = "edge/v1") -> EndedRun:
        run = EndedRun(UUID(int=0xE00 + n), VARIANT, ref, reason, self.now())
        self.store.runs.setdefault((ME.user_id, HUB), []).append(run)
        return run

    async def tick(self, zone: str = "UTC") -> int:
        return await self.service.tick(ME, HUB, zone)

    async def made(self) -> list[Task]:
        return [
            t for t in await self.room.rows() if t.created_by.get("source") == AUTOMATION_SOURCE
        ]


@pytest.fixture
async def lab(room: Team3) -> Lab:
    lab = Lab(room)
    for bot in (RUNNER, CODER):
        await lab.change(bot, projects=(HUB,))
    claude = {"kind": "acp", "device_id": str(UUID(int=9)), "agent": "claude", "cwd": "/w"}
    await lab.change(CODER, runtime=claude)
    return lab


async def test_a_run_nobody_waits_for_is_analysed_once(lab: Lab) -> None:
    lab.ended(9, ref="edge/before")
    lab.room.clock.advance(timedelta(minutes=1))
    assert await lab.tick() == 0  # Standard: as before.
    await lab.level(level="high")
    run = lab.ended()
    watched, stopped = lab.ended(2), lab.ended(3, "stopped_by_user")
    lab.store.attended.add(watched.id)
    assert await lab.tick() == 0  # Its last numbers may still be on their way.
    lab.room.clock.advance(timedelta(minutes=3))
    assert await lab.tick() == 1
    [task] = await lab.made()
    assert task.bot_id == RUNNER and task.scope_id == HUB and "edge/v1" in task.title
    assert str(run.id) in task.description and "result_summary" in task.description
    assert "由用户和你在对话里定" in task.description
    for other in (str(watched.id), str(stopped.id), "edge/before"):
        assert other not in task.description
    chat = await lab.room.conversations.get(ME, task.conversation_id or RUN)
    assert chat and chat.scope_id == HUB and chat.bot_ids == [RUNNER]
    message = await lab.room.conversations.get_message(ME, UUID(str(task.created_by["message_id"])))
    assert message and message.task_id == task.id and message.trust == "internal"
    assert await lab.tick() == 0
    # The next one goes into the same chat.
    lab.ended(4)
    lab.room.clock.advance(timedelta(minutes=3))
    assert await lab.tick() == 1
    assert {t.conversation_id for t in await lab.made()} == {chat.id}


async def test_limits_and_missing_bots(lab: Lab) -> None:
    await lab.level(level="high")
    lab.ended()
    lab.room.clock.advance(timedelta(minutes=3))
    lab.budget = False
    assert await lab.tick() == 0
    [work] = await lab.store.recent(ME, since=lab.now() - timedelta(days=1))
    assert work.outcome == "limited" and work.task_id is None
    lab.budget = True
    await lab.limits.save(ME, RunLimits(wakes=1), lab.now())
    for n in (2, 3):
        lab.ended(n)
        lab.room.clock.advance(timedelta(minutes=3))
        await lab.tick()
    assert len(await lab.made()) == 1  # The day's wake-ups are used up.
    # Nobody in the project: nothing is noted, so a bot that joins later hears of it.
    for bot in (RUNNER, CODER):
        await lab.change(bot, projects=())
    run = lab.ended(4)
    lab.room.clock.advance(timedelta(minutes=3))
    assert await lab.tick() == 0
    assert (ME.user_id, HUB, "analysis", str(run.id)) not in lab.store.work


async def test_the_night_check_is_for_claude_and_about_what_others_wrote(lab: Lab) -> None:
    await lab.level(level="high", zone="Asia/Shanghai")
    start = lab.now()  # 17:00 there.
    day = [
        AutoChange(RUNNER, "research.variant.update", "edge/v2", ("analysis",), start),
        AutoChange(CODER, "research.variant.update", "edge/own", ("analysis",), start),
        AutoChange(RUNNER, "research.doc.draft", "D-02", ("text",), start),
    ]
    lab.store.written[ME.user_id, HUB] = day
    run = lab.ended()
    lab.store.attended.add(run.id)
    lab.room.clock.advance(timedelta(hours=6, minutes=50))
    assert await lab.tick() == 0  # 23:50.
    lab.room.clock.advance(timedelta(minutes=11))
    assert await lab.tick() == 1
    [task] = await lab.made()
    assert task.bot_id == CODER and "2026-12-22" in task.title
    text = task.description
    assert (
        "edge/v2：分析（实验员）" in text and "D-02：正文（实验员）" in text and str(run.id) in text
    )
    assert "edge/own" not in text
    assert await lab.tick() == 0
    lab.room.clock.advance(timedelta(days=1))
    assert await lab.tick() == 0  # Nothing happened that day.
    rows = await lab.store.recent(ME, kind="review", since=start)
    assert [(r.key, r.outcome) for r in rows] == [("2026-12-23", "empty"), ("2026-12-22", "sent")]


async def test_automation_settings_read_one_roster_for_all_projects(lab: Lab) -> None:
    other = ROOT + "/domain:research/project:other"
    await lab.change(PARTNER, projects=(other, ROOT + "/domain:daily/project:hub"))
    with (
        patch.object(lab.room.bots, "list_bots", wraps=lab.room.bots.list_bots) as bots,
        patch.object(lab.duties, "assignments", wraps=lab.duties.assignments) as duties,
    ):
        reply = await _reply(lab.service, ME, Automation())
        bots.assert_awaited_once_with(ME)
        duties.assert_awaited_once_with(ME)
    assert [(p.scope_id, p.analyst_id, p.reviewer_id) for p in reply.projects] == [
        (HUB, RUNNER, CODER),
        (other, PARTNER, None),
    ]


async def test_the_owner_chooses_who(lab: Lab) -> None:
    said = await lab.level(level="high")
    team = await lab.service.team(ME, said, HUB)
    assert team.analyst and team.reviewer
    assert (team.analyst.id, team.reviewer.id) == (RUNNER, CODER)
    # The one whose role is running experiments comes before any other built-in bot.
    await lab.change(PARTNER, projects=(HUB,))
    rows = lab.room.bots._bots
    for key, value in rows.items():
        owner, bot = value if isinstance(value, tuple) else (None, value)
        if bot.id == PARTNER:
            changed = replace(bot, role="lab@1")
            rows[key] = (owner, changed) if isinstance(value, tuple) else changed
    team = await lab.service.team(ME, said, HUB)
    assert team.analyst and team.analyst.id == PARTNER
    await lab.change(PARTNER, projects=())
    said = await lab.level(analyst_id=CODER, reviewer_id=PARTNER)
    team = await lab.service.team(ME, said, HUB)
    # The partner is not in this project, so nobody checks there.
    assert team.analyst and team.analyst.id == CODER and team.reviewer is None


def test_which_day_a_night_check_is_about() -> None:
    now = datetime(2026, 12, 27, 16, 0, tzinfo=UTC)  # Midnight in Shanghai.
    about, start, end = night(now, "Asia/Shanghai", 0)
    assert (about, start, end) == (date(2026, 12, 27), now - timedelta(days=1), now)
    assert night(now - timedelta(seconds=1), "Asia/Shanghai", 0)[0] == date(2026, 12, 26)
    assert night(now, "Asia/Shanghai", 23 * 60)[0] == date(2026, 12, 27)
    # The day the clocks change is an hour shorter.
    about, start, end = night(datetime(2026, 3, 30, 5, tzinfo=UTC), "Europe/Berlin", 0)
    assert about == date(2026, 3, 29) and end - start == timedelta(hours=23)


async def test_trainings_are_looked_at_together_and_once(lab: Lab) -> None:
    looks = [
        Look(UUID(int=n), f"edge/v{n}", f"{n}:40", "到了设定的第 40 轮", "第 40/100 轮")
        for n in (1, 2)
    ]
    assert await lab.service.look(ME, HUB, looks) == 1  # At any level.
    [task] = await lab.made()
    assert task.bot_id == RUNNER and "2 个训练" in task.title
    assert "edge/v1：第 40/100 轮，到了设定的第 40 轮" in task.description
    assert "research.run.stop" in task.description and "高度自动化" not in task.description
    assert await lab.service.look(ME, HUB, looks) == 0
    assert await lab.service.look(ME, HUB, []) == 0


async def test_who_submitted_a_training_looks_at_it(lab: Lab) -> None:
    room = lab.room
    draft = ConversationDraft(room.ids(), "project", HUB, None, (CODER,))
    chat = await room.conversations.create(ME, draft, lab.now())
    by = {"kind": "sdk", "conversation_id": str(chat.id), "bot_id": str(CODER)}
    look = Look(RUN, "edge/v1", "a:40", "到了设定的第 40 轮", submitted_by=by)
    assert await lab.service.look(ME, HUB, [look]) == 1
    [task] = await lab.made()
    assert (task.bot_id, task.conversation_id) == (CODER, chat.id)
    # Another project's chat, an archived one or a broken id fall back to the analyst.
    changes = ConversationChanges(archived=True)
    await room.conversations.update(ME, chat.id, changes, chat.version, lab.now())
    for n, origin in enumerate((by, {**by, "conversation_id": "x"})):
        assert await lab.service.look(ME, HUB, [replace(look, key=f"b{n}", submitted_by=origin)])
    assert [t.bot_id for t in await lab.made()].count(RUNNER) == 2


def test_epochs_that_are_due() -> None:
    marks = (40, 55, 70)
    assert due_look(RUN, 39, 100, marks) == "" == due_look(RUN, None, 100, marks)
    assert due_look(RUN, 40, None, marks) == f"{RUN}:40"
    assert due_look(RUN, 60, 100, marks) == f"{RUN}:55"
    assert due_look(RUN, 70, 70, marks) == ""  # It is over by itself.
    assert (place_of(None, 9), place_of(3, None), place_of(3, 9)) == ("", "第 3 轮", "第 3/9 轮")
    assert looks_of([70, 40, 40, 0, "x", True], "5", marks) == (40, 70)
    assert looks_of([], "5", marks) == ()  # The script turned it off.
    assert looks_of(None, "55, 40,x,0", marks) == (40, 55)
    assert looks_of(None, None, marks) == marks


def test_what_counts_without_the_owner() -> None:
    change = {"variant_id": str(VARIANT), "version": 1}
    assert adoptable("research.variant.update", {**change, "analysis": "a", "result_summary": "b"})
    for more in ({}, {"decision": {"do": "drop"}}, {"analysis": "a", "status": "abandoned"}):
        assert not adoptable("research.variant.update", {**change, **more})
    assert adoptable("research.doc.draft", {"updates": "D-02", "text": "x"})
    assert not adoptable("research.doc.draft", {"text": "x"})
    for name in ("queue.submit", "queue.reorder", "finding.add", "finding.update", "idea.create",
                 "idea.update", "variant.derive", "baseline.register", "test_eval.request"):  # fmt: skip
        assert not adoptable("research." + name, {"x": 1})


async def test_settings_are_checked(lab: Lab) -> None:
    for bad in ({"review_at": 1440}, {"look_at": (55, 40)}, {"look_at": (0,)}, {"level": "x"},
                {"zone": "Mars/Base"}, {"analyst_id": RUN}):  # fmt: skip
        with pytest.raises(InvalidAutomation):
            await lab.level(**bad)
    first = await lab.level(level="high")
    lab.room.clock.advance(timedelta(hours=1))
    assert (await lab.level(look_at=(40, 55))).since == first.since
    assert (await lab.level(level="standard")).since == lab.now()
    with pytest.raises(AutomationConflict):
        await lab.store.save(ME, first, lab.now())


async def test_waiting_runs_nobody_planned_are_handed_to_one_bot_once(lab: Lab) -> None:
    rows = [Unplanned(UUID(int=0xF0 + n)) for n in range(3)]
    assert await lab.service.plan(ME, HUB, []) == 0
    assert await lab.service.plan(ME, HUB, rows[:2]) == 1  # At any level.
    assert await lab.service.plan(ME, HUB, rows[:2]) == 0
    [task] = await lab.made()
    assert task.bot_id == RUNNER and "2 个排队实验" in task.title
    assert "research.queue.plan" in task.description and "不用问用户" in task.description
    assert await lab.service.plan(ME, HUB, rows) == 1  # Only the one that came later.
    assert sorted(t.title for t in await lab.made()) == [
        "规划 1 个排队实验的资源",
        "规划 2 个排队实验的资源",
    ]


async def test_idle_cards_wake_the_analyst_but_not_again_and_again(lab: Lab) -> None:
    box = (UUID(int=0xE1), "服务器2 的 GPU 0、1")
    assert await lab.service.fill(ME, HUB, [], 3) == 0
    assert await lab.service.fill(ME, HUB, [box], 0) == 1
    assert await lab.service.fill(ME, HUB, [box], 0) == 0
    [task] = await lab.made()
    assert task.bot_id == RUNNER and "服务器2 的 GPU 0、1" in task.description
    assert "不要自己加进队列" in task.description
    assert await lab.service.fill(ME, HUB, [box], 2) == 1  # Runs have come to wait elsewhere.
    assert any(
        "还有 2 个实验在排队" in t.description and "ready_on" in t.description
        for t in await lab.made()
    )
    lab.room.clock.advance(timedelta(hours=7))
    assert await lab.service.fill(ME, HUB, [box], 2) == 1


async def test_without_a_bot_waiting_runs_stay_unnoted(lab: Lab) -> None:
    for bot in (RUNNER, CODER):
        await lab.change(bot, status="paused")
    row = Unplanned(UUID(int=0xF0))
    assert await lab.service.plan(ME, HUB, [row]) == 0
    await lab.change(RUNNER, status="active")
    assert await lab.service.plan(ME, HUB, [row]) == 1
