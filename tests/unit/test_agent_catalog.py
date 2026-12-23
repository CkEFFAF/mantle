"""A local agent gets the tools of a built-in bot with the same settings (0011 §4.2)."""

import asyncio
import json
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from mantle.runtime.agent_questions import AgentQuestions
from mantle.runtime.agent_tools import MAX_CONTENT
from mantle.runtime.core_tools import build_core_tools
from mantle.runtime.daily_tools import build_daily_tools
from mantle.runtime.devices import build_device_tools
from mantle.runtime.experiment_tools import build_experiment_tools
from mantle.runtime.handoffs import build_handoff_reader, build_handoff_tool
from mantle.runtime.learning_tools import build_learning_tools
from mantle.runtime.paper_tools import build_paper_tools
from mantle.runtime.platform_tools import build_platform_tools
from mantle.runtime.research_policy import RESEARCH_WRITES
from mantle.runtime.research_tools import build_research_tools
from mantle.runtime.tools import Tool, ToolRegistry
from mantle.substrate.bots_fakes import sample_template
from tests.unit import test_skill_tools as fixture
from tests.unit.test_acp_skill_tools import LAPTOP, _setup
from tests.unit.test_skill_tools import ALICE, NOW, ROOT


def _everything() -> list[Tool]:
    """Every tool the gateway registers for bots, with the services left out."""
    some: Any = AsyncMock()
    return [
        *build_core_tools(memory=some, records=some, refs=some, tasks=some, clock=some, ids=some),
        build_handoff_tool(
            tasks=some, bots=some, conversations=some, ids=some, clock=some, documents=some,
            transaction=some,
        ),
        build_handoff_reader(tasks=some, documents=some),
        *build_device_tools(bridge=some, access=some, clock=some, ids=some, permissions=some,
                             notes=some, facts=some),
        *build_daily_tools(
            submit=some, ids=some, collections=some, planner=some, captures=some, zone_of=some,
            now=some,
        ),
        *build_learning_tools(
            suggest=some, graph_text=some, chapter_text=some, write_section=some,
            write_question=some, suggest_edit=some, write_visual=some, explain_from_known=some,
        ),
        *build_paper_tools(some, propose=some, translate=some, untranslated=some),
        *build_research_tools(some, some),
        *build_experiment_tools(some, analysis=True),
        *build_platform_tools(some),
    ]  # fmt: skip


@pytest.mark.parametrize("area", ["research", "learning", "daily"])
async def test_both_kinds_of_bot_get_the_same_tools(
    monkeypatch: pytest.MonkeyPatch, area: str
) -> None:
    role = replace(
        sample_template(),
        tools=["records.query", "records.get", "records.put", "refs.open", *RESEARCH_WRITES,
               "memory.recall", "memory.remember", "-device.copy"],
    )  # fmt: skip
    monkeypatch.setattr(fixture, "sample_template", lambda: role)
    monkeypatch.setattr(fixture, "PROJECT", f"{ROOT}/domain:{area}/project:hub")
    registry = ToolRegistry(_everything())
    case, calls = await _setup(registry=registry)
    call = case.call
    built_in = replace(call, trust="internal", tainted_by=(), bot=replace(
        call.bot, runtime={"kind": "native"}
    ))  # fmt: skip
    native = await registry.available_for(
        ALICE, built_in.bot, context=built_in, now=NOW, permissions=True
    )
    wanted = {tool.name for tool in native}
    await case.tasks.checkpoint(ALICE, call.run.id, {"acp_active_version": call.bot.version}, None)
    calls.questions = AgentQuestions()
    calls.questions.open(ALICE, call.run, asyncio.Queue())
    reads = await calls.prepare_reads(call, LAPTOP)
    assert reads
    await calls.open_reads(reads)
    result = await calls.call(ALICE, LAPTOP, call.run.id, call.run.lease_epoch, "mantle.tools", {})
    assert result.ok and len(result.content.encode()) <= MAX_CONTENT
    rows = [row["name"] for row in json.loads(result.content)]
    assert len(rows) == len(set(rows))
    names = {row.removeprefix("mantle.") for row in rows if row.startswith("mantle.")}
    missing = wanted - names
    assert missing == {"ask_user"}  # This task has no chat to ask in.
    assert any(name.startswith(area) for name in names)
    assert names - wanted == {"skill.load", "skill.file"}
    assert "device.copy" not in names and "device.run" in names
