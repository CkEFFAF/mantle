"""Paid fallback is an explicit and pre-dispatch-only choice for learning duties."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from mantle_protocol import ResultPayload

from mantle.fabric.links import DeviceUnavailable
from mantle.gateway import duty_acp
from mantle.gateway.routes.duties import _reply
from mantle.runtime.duties import UnavailableBeforeDispatch
from mantle.runtime.protocol import DeviceOffline
from mantle.substrate.duties_protocol import DutyConflict
from sim.duty_agent import DutyAgent
from tests.unit.test_duty_acp import BOT, DEVICE, GRANT, OWNER, Scenario
from tests.unit.test_duty_acp import ME as DEVICE_OWNER
from tests.unit.test_duty_runner import ME
from tests.unit.test_duty_runner import duty as duty


@pytest.mark.parametrize("reason", ["device_offline", "agent_missing", "quota_exhausted"])
async def test_explicit_switch_persists_before_charge_and_retries_stay_native(duty, reason):
    runner, bot, pending, plan, model, device = duty
    local = replace(bot, runtime={"kind": "acp", "fallback": "native"})
    runner.bots = AsyncMock(get=AsyncMock(return_value=local))
    device.side_effect = UnavailableBeforeDispatch(reason)
    model.outputs = ["{}", '{"value":"ok"}']
    stream = model.stream

    async def check(ctx, call):
        running = await runner.tasks.get(ctx, call.task_id)
        assert running.status == "running" and running.executor["billable"]
        async for chunk in stream(ctx, call):
            yield chunk

    model.stream = check
    saved = await runner.execute(ME, pending, plan)
    device.assert_awaited_once()
    assert saved.status == "done" and saved.output == {"draft": "ok"}
    assert len(model.calls) == 2 and all(c.profile == "chat" for c in model.calls)
    assert _reply(saved).executor == {
        "kind": "native",
        "at": runner.clock.now().isoformat(),
        "attempt": 1,
        "fallback_from": "local_agent",
        "reason": reason,
        "billable": True,
    }
    assert "quoted" not in repr(saved.executor)


@pytest.mark.parametrize(
    ("failure", "fallback", "expected"),
    [
        (UnavailableBeforeDispatch("device_offline"), "wait", "waiting"),
        (UnavailableBeforeDispatch("agent_missing"), None, "waiting"),
        (DeviceOffline(), "native", "waiting"),
        (PermissionError(), "native", "failed"),
        (TimeoutError(), "native", "failed"),
    ],
)
async def test_default_or_post_dispatch_errors_never_switch(duty, failure, fallback, expected):
    runner, bot, pending, plan, model, device = duty
    runtime = {"kind": "acp"}
    if fallback:
        runtime["fallback"] = fallback
    runner.bots = AsyncMock(get=AsyncMock(return_value=replace(bot, runtime=runtime)))
    device.side_effect = failure
    saved = await runner.execute(ME, pending, plan)
    assert saved.status == expected and saved.executor is None
    assert not model.calls
    plan.write.assert_not_awaited()


async def test_lost_lease_before_switch_cannot_bill(duty):
    runner, bot, pending, plan, model, device = duty
    local = replace(bot, runtime={"kind": "acp", "fallback": "native"})
    runner.bots = AsyncMock(get=AsyncMock(return_value=local))

    async def expire(*args):
        runner.clock.advance(timedelta(hours=24))
        raise UnavailableBeforeDispatch("device_offline")

    device.side_effect = expire
    with pytest.raises(DutyConflict):
        await runner.execute(ME, pending, plan)
    assert not model.calls
    assert (await runner.tasks.get(ME, pending.id)).executor is None


async def test_after_an_attempt_even_bad_json_cannot_trigger_paid_retry(duty):
    runner, bot, pending, plan, model, device = duty
    local = replace(bot, runtime={"kind": "acp", "fallback": "native"})
    runner.bots = AsyncMock(get=AsyncMock(return_value=local))
    device.side_effect = [{}, UnavailableBeforeDispatch("agent_missing")]
    assert (await runner.execute(ME, pending, plan)).status == "waiting"
    assert not model.calls


@pytest.mark.parametrize(
    "kind,project,profile",
    [
        ("native", None, "quality"),
        ("native", f"user:{ME.user_id}/project:lab", "chat"),
        ("acp", f"user:{ME.user_id}/project:lab", None),
    ],
)
async def test_research_never_uses_acp_or_switches_its_bounded_profile(
    duty, kind, project, profile
):
    runner, bot, pending, plan, model, device = duty
    runtime = (
        {"kind": kind, "profile": "quality"}
        if kind == "native"
        else {"kind": kind, "fallback": "native"}
    )
    active = replace(bot, runtime=runtime, projects=[project] if project else [])
    runner.bots = AsyncMock(get=AsyncMock(return_value=active))
    model.outputs = ['{"value":"ok"}']
    bounded = replace(plan, project=project, max_output=512, budget=5000)
    result = await runner.execute(ME, pending, bounded)
    assert result.status == ("done" if profile else "failed")
    assert [c.profile for c in model.calls] == ([profile] if profile else [])
    assert all(not c.tools and c.max_output_tokens == 512 for c in model.calls)
    device.assert_not_awaited()


@pytest.fixture
async def configured(monkeypatch):
    scenario = Scenario(monkeypatch)
    scenario.bot = replace(
        scenario.bot, runtime={**scenario.bot.runtime, "fallback": "native"}, home_device=DEVICE
    )
    task = await scenario.create()
    await scenario.grant()
    enrolled = SimpleNamespace(
        owner_id=OWNER,
        cert_expires_at=scenario.clock.now() + timedelta(days=1),
        revoked_at=None,
        status="offline",
    )
    registry = Mock(get=AsyncMock(return_value=enrolled))
    monkeypatch.setattr(duty_acp, "PostgresDeviceRegistry", lambda db, events: registry)
    links = Mock(online=Mock(return_value=None), invoke=AsyncMock())
    scenario.app.state.device_links = links
    return scenario, task, enrolled, links


@pytest.mark.parametrize(
    "cause",
    ["foreign", "expired", "revoked", "permission", "folder", "allowlist", "lease", "settings"],
)
async def test_unavailable_device_still_requires_every_authorization(configured, cause):
    scenario, task, registered, links = configured
    if cause == "foreign":
        registered.owner_id = BOT
    elif cause == "expired":
        registered.cert_expires_at = scenario.clock.now()
    elif cause == "revoked":
        registered.revoked_at = scenario.clock.now()
    elif cause == "permission":
        scenario.bot = replace(scenario.bot, permission_mode={"preset": "ask_every_time"})
    elif cause == "folder":
        await scenario.access.revoke(DEVICE_OWNER, GRANT)
    elif cause == "allowlist":
        scenario.bot = replace(scenario.bot, allowed_devices=[BOT])
    elif cause == "lease":
        scenario.clock.advance(timedelta(hours=24))
    else:
        scenario.bot = replace(scenario.bot, runtime={**scenario.bot.runtime, "agent": ""})
    with pytest.raises((PermissionError, DutyConflict)):
        await scenario.run(task)
    links.invoke.assert_not_awaited()


async def test_preflight_only_explicitly_offline_or_missing_agent(configured):
    scenario, task, enrolled, links = configured
    with pytest.raises(UnavailableBeforeDispatch, match="device_offline"):
        await scenario.run(task)
    links.invoke.assert_not_awaited()
    enrolled.status = "online"
    links.online.return_value = DutyAgent(AsyncMock()).features | {"agents.v1"}
    links.invoke.return_value = ResultPayload(
        ok=True, data={"items": [{"adapter": "codex", "tier": "acp", "available": False}]}
    )
    with pytest.raises(UnavailableBeforeDispatch, match="agent_missing"):
        await scenario.run(task)
    assert links.invoke.await_args.args == (OWNER, DEVICE, "agent.catalog", {})


@pytest.mark.parametrize("state", ["exhausted", "available"])
async def test_a_used_up_plan_is_known_before_the_duty_is_sent(configured, state):
    scenario, task, enrolled, links = configured
    enrolled.status = "online"
    links.online.return_value = DutyAgent(AsyncMock()).features | {"agents.v1", "agent.quota.v1"}
    scenario.app.state.device_clock = scenario.clock

    async def answer(owner, device, op, args, **kwargs):
        if op == "agent.quota":
            pool = {"id": "codex", "state": state, "meters": []}
            return ResultPayload(ok=True, data={"supported": True, "pools": [pool]})
        if op == "agent.catalog":
            item = {"adapter": "codex", "tier": "acp", "available": True}
            return ResultPayload(ok=True, data={"items": [item]})
        raise DeviceUnavailable

    links.invoke.side_effect = answer
    with pytest.raises(DeviceOffline) as error:
        await scenario.run(task)
    assert isinstance(error.value, UnavailableBeforeDispatch) is (state == "exhausted")
    sent = [call.args[2] for call in links.invoke.await_args_list]
    assert sent == ["agent.catalog", "agent.quota", *["agent.run"][: state == "available"]]


@pytest.mark.parametrize(
    "cause", ["incomplete", "login", "disconnect", "revoked", "duplicates", "tier"]
)
async def test_catalog_failure_or_lost_grant_cannot_trigger_fallback(configured, cause):
    scenario, task, enrolled, links = configured
    enrolled.status = "online"
    links.online.return_value = DutyAgent(AsyncMock()).features | {"agents.v1"}
    item = {"adapter": "codex", "tier": "acp", "available": False}

    async def inventory(*args, **kwargs):
        if cause == "disconnect":
            raise DeviceUnavailable
        if cause == "revoked":
            await scenario.access.revoke(DEVICE_OWNER, GRANT)
        if cause == "login":
            item["auth_status"] = "needs_login"
        if cause == "tier":
            item["tier"] = "cli"
        if cause == "incomplete":
            item.pop("available")
        return ResultPayload(ok=True, data={"items": [item] * (2 if cause == "duplicates" else 1)})

    links.invoke.side_effect = inventory
    with pytest.raises((DeviceOffline, PermissionError)) as denial:
        await scenario.run(task)
    assert not isinstance(denial.value, UnavailableBeforeDispatch)


async def test_lost_connection_pins_local_agent_before_send(configured):
    scenario, task, _, _ = configured

    async def interrupt(*args):
        running = await scenario.tasks.get(DEVICE_OWNER, task.id)
        assert running.executor["kind"] == "local_agent"
        raise DeviceUnavailable

    scenario.app.state.device_links = DutyAgent(interrupt)
    with pytest.raises(DeviceOffline) as error:
        await scenario.run(task)
    assert not isinstance(error.value, UnavailableBeforeDispatch)
    assert not scenario.app.state.duty_turns
