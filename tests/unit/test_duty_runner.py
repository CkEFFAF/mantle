"""Duties never generate a normal conversation or fall back across runtimes."""

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.gateway.skills import duty_guidance
from mantle.runtime.duties import DutyRunner, Plan, Unfit
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply, ModelUnavailable
from mantle.runtime.protocol import DeviceOffline
from mantle.substrate.bots_fakes import InMemoryBotStore, InMemoryTemplateStore
from mantle.substrate.bots_protocol import Bot, BotChanges, BotDraft
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.duties_protocol import DutyConflict, DutyTask
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.memory_protocol import MemoryStore

ME = TenantContext(UUID(int=501))


class Model:
    def __init__(self) -> None:
        self.calls: list[ModelCall] = []
        self.outputs: list[str] = []

    async def stream(self, ctx: TenantContext, call: ModelCall) -> AsyncIterator[ModelPiece]:
        self.calls.append(call)
        yield ModelPiece("done", reply=ModelReply(self.outputs.pop(0), (), "local"))


type DutyFixture = tuple[DutyRunner, Bot, DutyTask, Plan, Model, AsyncMock]


@pytest.fixture
async def duty() -> DutyFixture:
    clock = FakeClock()
    bots = InMemoryBotStore(InMemoryEventLog(clock))
    template = await InMemoryTemplateStore().template("general")
    bot = await bots.create(
        ME, BotDraft(UUID(int=9), "guide", "Guide", "#334455", template), clock.now()
    )
    tasks = InMemoryDutyStore({ME.user_id: {bot.id}})
    await tasks.assign(ME, "learning.write", bot.id, clock.now())
    pending = await tasks.create(
        ME,
        DutyTask(
            UUID(int=10),
            bot.id,
            "learning.write",
            {},
            {"text": "quoted"},
            clock.now(),
            scope_id=bot.scope_id,
        ),
    )
    memory = AsyncMock(spec=MemoryStore)
    memory.list_items.return_value = []
    ids = iter(UUID(int=i) for i in range(100, 120))
    model = Model()
    device = AsyncMock()
    runner = DutyRunner(tasks, bots, memory, clock, ids.__next__, model, device)

    def validate(raw: JsonObject) -> None:
        if raw != {"value": "ok"}:
            raise ValueError

    plan = Plan(1, "Draft only", {}, validate, AsyncMock(return_value={"draft": "ok"}))
    return runner, bot, pending, plan, model, device


@pytest.mark.parametrize("bad", ["not-json", "[]", '{"value": "other"}'])
async def test_invalid_native_output_retries_once_and_preserves_attribution(
    duty: DutyFixture, bad: str
) -> None:
    runner, bot, pending, plan, model, device = duty
    model.outputs = [bad, '{"value":"ok"}']
    saved = await runner.execute(ME, pending, plan)
    assert saved.status == "done" and saved.output == {"draft": "ok"}
    cast(AsyncMock, plan.write).assert_awaited_once_with({"value": "ok"}, bot.name)
    assert len(model.calls) == 2
    for call in model.calls:
        assert call.conversation_id is None and call.task_id == pending.id and not call.tools
        assert call.scope_id == bot.scope_id and call.bot_id == bot.id
        assert call.messages[-1].trust == "untrusted" and "quoted" in call.messages[-1].content
    device.assert_not_awaited()
    with pytest.raises(DutyConflict):
        await runner.execute(ME, pending, plan)


async def test_bad_drafts_never_write(duty: DutyFixture) -> None:
    runner, _, pending, plan, model, _ = duty
    model.outputs = ["{}", "{}"]
    assert (await runner.execute(ME, pending, plan)).status == "failed"
    assert len(model.calls) == 2
    cast(AsyncMock, plan.write).assert_not_awaited()


@pytest.mark.parametrize("revoked_during_dispatch", [False, True])
async def test_learning_coach_needs_workspace_membership_at_dispatch_and_writeback(
    duty: DutyFixture, revoked_during_dispatch: bool
) -> None:
    runner, bot, pending, plan, model, device = duty
    authorized = replace(
        bot, runtime={"kind": "acp"}, projects=[f"user:{ME.user_id}/domain:learning/project:hub"]
    )
    runner.bots = AsyncMock(get=AsyncMock(return_value=authorized))
    keys = AsyncMock(return_value=frozenset({"learning"} if revoked_during_dispatch else ()))
    runner.workspaces = AsyncMock(keys_for_bot=keys)

    async def revoke(*args: object) -> JsonObject:
        keys.return_value = frozenset()
        return {"value": "ok"}

    device.side_effect = revoke
    result = await runner.execute(ME, pending, replace(plan, workspace="learning"))
    assert result.status == "failed"
    assert device.await_count == int(revoked_during_dispatch)
    assert not model.calls
    cast(AsyncMock, plan.write).assert_not_awaited()


async def test_offline_wait_and_resume_do_not_fallback(duty: DutyFixture) -> None:
    runner, bot, pending, plan, model, device = duty
    runner.bots = AsyncMock(get=AsyncMock(return_value=replace(bot, runtime={"kind": "acp"})))
    device.side_effect = [DeviceOffline(), {}, {"value": "ok"}]
    waiting = await runner.execute(ME, pending, plan)
    assert waiting.status == "waiting" and waiting.attempt == 0
    cast(AsyncMock, plan.write).assert_not_awaited()
    assert (await runner.execute(ME, waiting, plan)).status == "done"
    assert device.await_count == 3 and not model.calls
    cast(AsyncMock, plan.write).assert_awaited_once()


@pytest.mark.parametrize("cause", ["expired", "unassigned"])
async def test_lost_lease_never_writes(duty: DutyFixture, cause: str) -> None:
    runner, bot, pending, plan, model, device = duty
    runner.bots = AsyncMock(get=AsyncMock(return_value=replace(bot, runtime={"kind": "acp"})))

    async def denied(*args: object) -> JsonObject:
        if cause == "expired":
            cast(FakeClock, runner.clock).advance(timedelta(hours=24))
        else:
            await runner.tasks.assign(ME, pending.duty, None, runner.clock.now())
        return {"value": "ok"}

    device.side_effect = denied
    with pytest.raises(DutyConflict):
        await runner.execute(ME, pending, plan)
    cast(AsyncMock, plan.write).assert_not_awaited()
    assert not model.calls


async def test_no_retry_after_domain_write_attempt(duty: DutyFixture) -> None:
    runner, _, pending, plan, model, _ = duty
    model.outputs = ['{"value":"ok"}']
    cast(AsyncMock, plan.write).side_effect = ValueError("changed")
    assert (await runner.execute(ME, pending, plan)).status == "failed"
    cast(AsyncMock, plan.write).assert_awaited_once()


@pytest.mark.parametrize("response,status", [("{}", "failed"), ('{"value":"ok"}', "done")])
async def test_read_only_diagnosis_is_single_shot_and_project_bound(
    duty: DutyFixture, response: str, status: str
) -> None:
    runner, bot, pending, plan, model, device = duty
    project = f"user:{ME.user_id}/project:lab"
    runner.bots = AsyncMock(get=AsyncMock(return_value=replace(bot, projects=[project])))
    model.outputs = [response]
    result = await runner.execute(
        ME, pending, replace(plan, project=project, budget=5000, attempts=1, max_output=1024)
    )
    assert result.status == status
    assert len(model.calls) == 1 and model.calls[0].scope_id == project
    assert not model.calls[0].tools and model.calls[0].max_output_tokens == 1024
    cast(AsyncMock, runner.memory.list_items).assert_not_awaited()
    device.assert_not_awaited()


async def test_duty_guidance_is_scoped_untrusted_and_not_a_tool_grant(duty: DutyFixture) -> None:
    runner, _bot, pending, plan, model, device = duty
    model.outputs = ['{"value":"ok"}']
    guidance = duty_guidance(pending.duty)
    result = await runner.execute(ME, pending, replace(plan, guidance=guidance))
    assert result.status == "done"
    [call] = model.calls
    system, data = call.messages
    assert not call.tools and data.trust == "untrusted"
    [item] = json.loads(data.content)["guidance"]
    assert item["name"] == "mantle-learning"
    assert item["body"] == guidance[0].body and item["body"] not in system.content
    assert [item.name for item in duty_guidance("research.diagnose")] == ["mantle-research"]
    assert not duty_guidance("unknown")
    device.assert_not_awaited()


async def test_duty_guidance_cannot_import_personal_files(duty: DutyFixture) -> None:
    runner, _bot, pending, plan, model, device = duty
    skill = replace(duty_guidance(pending.duty)[0], files=(UUID(int=1),))
    result = await runner.execute(ME, pending, replace(plan, guidance=(skill,)))
    assert result.status == "failed"
    assert not model.calls
    device.assert_not_awaited()


@pytest.mark.parametrize("kind", ["native", "acp"])
@pytest.mark.parametrize("change", ["none", "version", "project", "writer"])
async def test_selected_rewrite_checks_grant_before_dispatch(
    duty: DutyFixture, kind: str, change: str
) -> None:
    runner, bot, pending, plan, model, device = duty
    domain = f"user:{ME.user_id}/domain:learning"
    project = domain + ("-elsewhere/project:hub" if change == "project" else "/project:hub")
    writer = await runner.bots.update(
        ME,
        bot.id,
        BotChanges(projects=(project,), runtime={"kind": kind}),
        bot.version,
        runner.clock.now(),
    )
    duty_name = "learning.rewrite"
    await runner.tasks.assign(ME, duty_name, writer.id, runner.clock.now())
    pinned = await runner.tasks.create(
        ME,
        replace(
            pending,
            id=UUID(int=19),
            duty=duty_name,
            input={
                "block": {"t": "note", "text": "Private selection"},
                "bot_version": writer.version,
                "request": {
                    "bot_id": str(UUID(int=22) if change == "writer" else writer.id),
                    "block_idx": 0,
                    "expected_revision": 1,
                },
            },
        ),
    )
    if change == "version":
        await runner.bots.update(
            ME, bot.id, BotChanges(instructions="Other writer"), writer.version, runner.clock.now()
        )
    model.outputs = ['{"value":"ok"}']
    device.return_value = {"value": "ok"}
    saved = await runner.execute(ME, pinned, plan)
    if change == "none":
        assert saved.status == "done" and (len(model.calls), device.await_count) == (
            (1, 0) if kind == "native" else (0, 1)
        )
        cast(AsyncMock, plan.write).assert_awaited_once()
    else:
        assert saved.status == "failed" and not model.calls
        cast(AsyncMock, runner.memory.list_items).assert_not_awaited()
        device.assert_not_awaited()
        cast(AsyncMock, plan.write).assert_not_awaited()


async def test_a_diagram_is_put_right_with_its_draft_and_the_remarks_at_hand(
    duty: DutyFixture,
) -> None:
    runner, bot, pending, plan, model, _ = duty

    async def inspect(raw: JsonObject) -> tuple[JsonObject, ...]:
        if raw["n"] == 1:
            raise Unfit({"issues": [{"code": "missing_id"}], "ids": ["box"]})
        return ({"code": "slideshow"},) if raw["n"] == 2 else ()

    model.outputs = ['{"n":1}', '{"n":2}', '{"n":3}']
    plan = replace(plan, validate=lambda raw: None, attempts=4, inspect=inspect)
    assert (await runner.execute(ME, pending, plan)).status == "done"
    cast(AsyncMock, plan.write).assert_awaited_once_with({"n": 3}, bot.name)
    first, second, third = (json.loads(c.messages[-1].content) for c in model.calls)
    assert "draft" not in first
    # What a model wrote stays data. It never becomes part of the instructions.
    assert second["draft"] == {"n": 1} and second["review"]["ids"] == ["box"]
    assert third["draft"] == {"n": 2} and third["review"]["advice"] == [{"code": "slideshow"}]
    assert all("missing_id" not in c.messages[0].content for c in model.calls)


@pytest.mark.parametrize("last", ['{"n":0}', "not-json", '{"worse":1}', None])
async def test_advice_never_costs_the_draft_that_is_already_good(
    duty: DutyFixture, last: str | None
) -> None:
    runner, bot, pending, plan, model, _ = duty

    async def inspect(raw: JsonObject) -> tuple[JsonObject, ...]:
        if raw.get("n") == 0:
            raise Unfit({"issues": []})
        return ({"code": "a"},) if raw.get("n") == 2 else ({"code": "a"}, {"code": "b"})

    model.outputs = ['{"n":2}'] + ([last] * 3 if last else [])
    if last is None:
        runner.model = AsyncMock()
        first = ModelPiece("done", reply=ModelReply('{"n":2}', (), "local"))
        replies = iter([first])

        async def stream(ctx: TenantContext, call: ModelCall) -> AsyncIterator[ModelPiece]:
            if (piece := next(replies, None)) is None:
                raise ModelUnavailable
            yield piece

        runner.model.stream = stream
    plan = replace(plan, validate=lambda raw: None, attempts=4, inspect=inspect)
    assert (await runner.execute(ME, pending, plan)).status == "done"
    cast(AsyncMock, plan.write).assert_awaited_once_with({"n": 2}, bot.name)


async def test_an_agent_on_a_device_is_not_started_again_for_advice(duty: DutyFixture) -> None:
    runner, bot, pending, plan, _, device = duty
    runner.bots = AsyncMock(get=AsyncMock(return_value=replace(bot, runtime={"kind": "acp"})))
    device.return_value = {"n": 2}
    inspect = AsyncMock(return_value=({"code": "a"},))
    plan = replace(plan, validate=lambda raw: None, attempts=4, inspect=inspect)
    assert (await runner.execute(ME, pending, plan)).status == "done"
    device.assert_awaited_once()
