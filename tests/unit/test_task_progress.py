"""How far a task is, as its bot reports it, and the reminder to report (0021)."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from test_agent_runtime import _reply
from test_agent_runtime import _world as native_world
from test_agent_tool_calls import ALICE, LAPTOP, START
from test_agent_tool_calls import _world as agent_world
from test_file_changes import _send
from test_local_agent_bots import _world as device_world

from mantle.gateway.routes.tasks import progress_reply
from mantle.runtime.agent_questions import AgentQuestions
from mantle.runtime.progress import (
    MAX_STEPS,
    NOTE,
    REMIND_AFTER,
    REMINDER,
    planned,
    reminder_due,
    report_of,
    reported,
)
from mantle.runtime.tools import Tool, ToolContext, ToolResult

STEPS = [{"title": "读数据", "state": "done"}, {"title": "改正文", "state": "doing"}]


def test_a_report_keeps_what_the_bot_did_not_say_again() -> None:
    first = reported({"stage": "generating"}, {"steps": STEPS, "minutes_left": 12}, START)  # type: ignore[dict-item]
    assert first["stage"] == "generating"
    found = report_of(first)
    assert found is not None
    assert (found.percent, found.now, len(found.steps)) == (50, "改正文", 2)
    assert (found.due, found.at) == (START + timedelta(minutes=12), START)
    later = START + timedelta(minutes=3)
    found = report_of(reported(first, {"stage": "核对第 5 节", "next": "重新提交"}, later))
    assert found is not None
    assert (found.now, found.next, found.due) == ("核对第 5 节", "重新提交", START + timedelta(minutes=12))  # fmt: skip
    assert found.at == later and len(found.steps) == 2
    # New steps replace the words and the number that belonged to the old ones.
    done = [{**step, "state": "done"} for step in STEPS]
    said = reported(first, {"percent": 10, "stage": "x"}, START)
    found = report_of(reported(said, {"steps": done}, later))  # type: ignore[dict-item]
    assert found is not None and (found.percent, found.now) == (100, None)


def test_other_shapes_are_read_as_far_as_they_make_sense() -> None:
    assert report_of({}) is None and report_of({"stage": "generating", "turn": 3}) is None
    job = report_of({"completed": 3, "total": 4})
    assert job is not None and (job.percent, job.steps) == (75, ())
    broken = report_of({"report": {"steps": [{"title": "x", "state": "odd"}, 3], "due": "soon", "at": START.isoformat()}})  # fmt: skip
    assert broken is not None and (broken.steps, broken.due, broken.percent) == ((), None, None)


def test_a_plan_becomes_steps_only_when_it_says_how_far_it_is() -> None:
    states = ["completed", "in_progress", "pending"]
    progress = planned({"duty_executor": {}}, ["a", "b", "c"], states, START)
    assert progress is not None and "duty_executor" in progress
    found = report_of(progress)
    assert found is not None and [s.state for s in found.steps] == ["done", "doing", "todo"]
    assert planned(progress, ["a", "b", "c"], states, START) is None
    # An older device client does not send the states: nothing is claimed.
    assert planned({}, ["a", "b"], [], START) is None and planned({}, [], [], START) is None
    many = planned({}, ["x"] * 40, ["pending"] * 40, START)
    found = report_of(many or {})
    assert found is not None and len(found.steps) == MAX_STEPS


def test_a_reminder_waits_for_silence() -> None:
    late = START + REMIND_AFTER
    assert not reminder_due({}, None, None, late)
    assert not reminder_due({}, START, None, late - timedelta(seconds=1))
    assert reminder_due({}, START, None, late)
    assert not reminder_due({}, START, late, late)
    said = reported({}, {"percent": 1}, START + timedelta(minutes=1))
    assert not reminder_due(said, START, None, late)


@pytest.mark.parametrize("reports", [False, True])
async def test_a_built_in_bot_is_reminded_once_per_interval(reports: bool) -> None:
    async def slow(call: ToolContext, args: object) -> ToolResult:
        world.runtime._clock.advance(REMIND_AFTER / 2)  # type: ignore[attr-defined]
        return ToolResult("ok")

    read = Tool("memory.slow", "Slow", {"type": "object"}, "read", slow)
    step = (
        ("tasks.update", {"progress": {"steps": STEPS, "minutes_left": 3}})
        if reports
        else ("memory.slow", {})
    )
    world = await native_world(
        [
            _reply("", ("memory.slow", {})),
            _reply("", step),
            _reply("", ("memory.slow", {})),
            _reply("done"),
        ],  # type: ignore[arg-type]
        extra=(read,),
    )
    world.handle = replace(
        world.handle, bot=replace(world.handle.bot, tools=[*world.handle.bot.tools, "memory.slow"])
    )
    async for _ in world.runtime.execute(world.handle):
        pass
    said = [sum(m.content == REMINDER for m in call.messages) for call in world.model.calls]
    assert said == ([0, 0, 0, 0] if reports else [0, 0, 1, 1])


async def test_a_local_agent_is_reminded_with_a_tool_result() -> None:
    questions, gate = AgentQuestions(), AsyncMock()
    gate.before.return_value = None
    calls, _, run_id, tasks = await agent_world(questions=questions, permissions=gate)
    run = await tasks.get_run(ALICE, run_id)
    assert run
    questions.open(ALICE, run, asyncio.Queue())

    async def recall() -> str:
        answer = await calls.call(ALICE, LAPTOP, run_id, 0, "mantle.records.query", {"text": "x"})
        assert answer.ok, answer
        return answer.content

    assert REMINDER not in await recall()
    calls._clock.advance(REMIND_AFTER)  # type: ignore[attr-defined]
    assert (await recall()).endswith(REMINDER) and REMINDER not in await recall()
    given = {"progress": {"steps": STEPS, "minutes_left": 8}}
    answer = await calls.call(ALICE, LAPTOP, run_id, 0, "mantle.tasks.update", given)  # type: ignore[arg-type]
    assert answer.ok and REMINDER not in answer.content
    calls._clock.advance(REMIND_AFTER - timedelta(seconds=1))  # type: ignore[attr-defined]
    assert REMINDER not in await recall()
    for wrong in ({"steps": [{"title": "x", "state": "half"}]}, {"minutes_left": -1}):
        answer = await calls.call(
            ALICE,
            LAPTOP,
            run_id,
            0,
            "mantle.tasks.update",
            {"progress": wrong},  # type: ignore[dict-item]
        )
        assert not answer.ok


async def test_a_local_agents_own_plan_shows_as_steps() -> None:
    world = await device_world()
    plan = {"acp": "plan", "entries": ["读数据", "改正文"], "states": ["completed", "in_progress"]}
    world.device.reports = [plan, {**plan, "states": 3}, {"acp": "plan", "entries": ["old"]}]
    await _send(world, "改草稿")
    (task,) = world.tasks._tasks.values()
    reply = progress_reply(task[1])
    assert reply is not None and [(s.title, s.state) for s in reply.steps] == [
        ("读数据", "done"),
        ("改正文", "doing"),
    ]
    assert not any(NOTE in str(p["prompt"]) for p in world.device.prompts)


async def test_telling_how_far_it_is_never_needs_an_answer() -> None:
    world = await native_world([], m5=True)
    gate = world.runtime._permissions
    tool = world.registry.get("tasks.update")
    assert gate is not None and tool is not None
    call = ToolContext(
        world.handle.tenant,
        world.handle.bot,
        world.handle.task,
        world.handle.run,
        "untrusted",
        tainted_by=(f"device:{UUID(int=1)}",),  # fmt: skip
    )
    assert await gate.before(call, tool, {"progress": {"percent": 5}}) is None
    asked = await gate.before(call, tool, {"title": "别的名字", "progress": {"percent": 5}})
    assert asked is not None and asked.approval_id is not None
