"""A bot written from a description: what the model may decide, and what happens when it fails."""

import json
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.runtime.bot_builder import BotPlan, Choice, PlanUnusable, plan_bot
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import ModelReply, ModelUnavailable

ME = TenantContext(UUID(int=6201))
ROLES = [Choice(id="research", name="研究员"), Choice(id="general", name="通用")]
SPACES = [Choice(id="research", name="科研")]
GOOD = {
    "name": "审稿人",
    "summary": "投稿前先挑一遍毛病",
    "template": "research",
    "instructions": "你负责在投稿前审阅论文。",
    "style": "直说问题",
    "workspace": "research",
    "starters": ["看看第三节"],
    "questions": [],
    "tools": ["shell"],
}


def _reply(value: object) -> ModelReply:
    return ModelReply(value if isinstance(value, str) else json.dumps(value), (), "sim")


async def _plan(model: ScriptedModel, **more: object) -> BotPlan:
    return await plan_bot(
        model, ME, "帮我审稿", templates=ROLES, workspaces=SPACES, taken=["研究伙伴"], **more
    )


async def test_a_description_becomes_a_plan() -> None:
    model = ScriptedModel([_reply("```json\n" + json.dumps(GOOD) + "\n```")])
    plan = await _plan(model)
    assert (plan.name, plan.template, plan.workspace) == ("审稿人", "research", "research")
    assert "tools" not in plan.model_dump()  # The role decides the tools, never the model.
    (call,) = model.calls
    assert call.response_format == "json_object"
    asked = call.messages[1].content
    assert "帮我审稿" in asked and "研究伙伴" in asked and "- general：通用" in asked


async def test_feedback_revises_the_plan_on_screen() -> None:
    model = ScriptedModel([_reply(GOOD | {"name": "严格审稿人", "workspace": "nowhere"})])
    plan = await _plan(model, current=BotPlan.model_validate(GOOD), feedback="再严格一点")
    assert plan.name == "严格审稿人" and plan.workspace is None
    asked = model.calls[0].messages[1].content
    assert "再严格一点" in asked and "投稿前先挑一遍毛病" in asked


async def test_an_unusable_answer_is_asked_again_once() -> None:
    model = ScriptedModel([_reply(GOOD | {"template": "root"}), _reply(GOOD)])
    assert (await _plan(model)).template == "research"
    assert len(model.calls[1].messages) == 4
    with pytest.raises(PlanUnusable):
        await _plan(ScriptedModel([_reply("好的"), _reply({"name": ""})]))


async def test_no_model_is_not_a_bad_answer() -> None:
    with pytest.raises(ModelUnavailable):
        await _plan(ScriptedModel([None]))
    with pytest.raises(ModelUnavailable):
        await _plan(ScriptedModel([_reply("")]))
