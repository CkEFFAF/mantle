"""Device placement is independent of the paid fallback choice."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from mantle.core.executor import may_launch
from mantle.core.protocol import JsonObject
from mantle.gateway import duty_acp
from mantle.runtime.agent import RunHandle
from mantle.runtime.devices import DeviceView, InvokeOutcome
from mantle.runtime.external import ExternalRuntime
from mantle.substrate.device_access_protocol import ApprovalUse
from sim.duty_agent import DutyAgent
from tests.unit.test_acp_skill_tools import LAPTOP, RUNTIME, _setup
from tests.unit.test_duty_acp import DEVICE, OWNER, RESULTS, Scenario

OTHER = UUID(int=8110)


async def _chat(
    *, home: UUID | None, allowed: list[UUID], online: bool, runtime: JsonObject
) -> tuple[ExternalRuntime, RunHandle, AsyncMock, AsyncMock]:
    case, _ = await _setup()
    ctx = case.call
    body = replace(ctx.bot, runtime=runtime, home_device=home, allowed_devices=allowed)
    bridge = AsyncMock()
    bridge.devices.return_value = [
        DeviceView(LAPTOP, "Laptop", online, frozenset({"acp", "call.v1", "invoke.v1"}))
    ]
    bridge.invoke.return_value = InvokeOutcome(True, {"text": "done"})
    access = AsyncMock()
    access.use.return_value = RUNTIME["cwd"]
    policy = AsyncMock()
    policy.device.return_value = SimpleNamespace(
        use=ApprovalUse(ctx.task.id, "agent.run", "approved")
    )
    probe = AsyncMock(return_value=True)
    external = ExternalRuntime(
        bridge=bridge,
        access=access,
        tasks=case.tasks,
        service=case.task_service,
        clock=case.service.clock,
        ids=lambda: OTHER,
        history=AsyncMock(return_value=[]),
        permissions=policy,
        confirm_absence=probe,
    )
    return external, RunHandle(ctx.tenant, body, ctx.task, ctx.run), bridge, probe


@pytest.mark.parametrize("fallback", ["wait", "native"])
@pytest.mark.parametrize("online", [True, False])
@pytest.mark.parametrize("wrong", ["home", "list"])
async def test_chat_rejects_out_of_placement_before_inventory_or_launch(
    fallback: str, online: bool, wrong: str
) -> None:

    external, handle, device, probe = await _chat(
        home=OTHER if wrong == "home" else LAPTOP,
        allowed=[] if wrong == "home" else [OTHER],
        online=online,
        runtime={**RUNTIME, "fallback": fallback},
    )
    native = Mock()
    events = [event async for event in external.execute(handle, native=native)]
    assert events[0].data["code"] == "forbidden"
    device.devices.assert_not_awaited()
    probe.assert_not_awaited()
    device.invoke.assert_not_awaited()
    native.execute.assert_not_called()


@pytest.mark.parametrize("old", [False, True])
async def test_exact_home_or_old_unbound_wait_still_launches_without_billing(old: bool) -> None:
    external, handle, device, probe = await _chat(
        home=None if old else LAPTOP, allowed=[], online=True, runtime=RUNTIME
    )
    native = Mock()
    events = [event async for event in external.execute(handle, native=native)]
    assert events
    device.invoke.assert_awaited_once()
    probe.assert_not_awaited()
    native.execute.assert_not_called()


def test_legacy_agent_never_inherits_explicit_executor_or_paid_fallback_rights() -> None:
    assert may_launch(RUNTIME, LAPTOP, None, [])
    assert not may_launch({**RUNTIME, "kind": "local_agent"}, LAPTOP, None, [])
    assert not may_launch({**RUNTIME, "fallback": "native"}, LAPTOP, None, [])
    assert not may_launch(RUNTIME, OTHER, None, [])
    assert not may_launch(RUNTIME, LAPTOP, OTHER, [])
    assert not may_launch(RUNTIME, LAPTOP, LAPTOP, [OTHER])
    assert may_launch(RUNTIME, LAPTOP, OTHER, [LAPTOP])


@pytest.mark.parametrize("fallback", ["wait", "native"])
@pytest.mark.parametrize("wrong", ["home", "list"])
async def test_duty_rejects_mismatched_device_before_lookup(
    monkeypatch: pytest.MonkeyPatch, fallback: str, wrong: str
) -> None:
    s = Scenario(monkeypatch)
    await s.grant()
    s.bot = replace(
        s.bot,
        runtime={**s.bot.runtime, "fallback": fallback},
        home_device=OTHER if wrong == "home" else DEVICE,
        allowed_devices=[] if wrong == "home" else [OTHER],
    )
    links = Mock()
    s.app.state.device_links = links
    task = await s.create()
    with pytest.raises(PermissionError):
        await s.run(task)
    links.online.assert_not_called()
    links.invoke.assert_not_called()


async def test_duty_rechecks_device_placement_on_tools_and_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = Scenario(monkeypatch)
    await s.grant()
    s.bot = replace(s.bot, home_device=DEVICE)
    task = await s.create()

    async def script(run: UUID, epoch: int) -> JsonObject:
        s.bot = replace(s.bot, home_device=OTHER)
        response = await duty_acp.dispatch_duty_call(
            s.app, OWNER, DEVICE, run, epoch, "mantle.tools", {}
        )
        assert response and not response.ok
        return RESULTS["learning.outline"]

    s.app.state.device_links = DutyAgent(script)
    with pytest.raises(PermissionError):
        await s.run(task)
    assert not s.app.state.duty_turns
