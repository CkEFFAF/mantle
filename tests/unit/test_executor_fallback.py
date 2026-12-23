"""Only a fresh and explicitly opted-in local turn may start a billed model (0011 §4)."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent import AgentRuntime, RunEvent, RunHandle
from mantle.runtime.devices import DeviceOffline, DeviceView, InvokeOutcome
from mantle.runtime.external import ExternalRuntime, RuntimeSelector
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import ModelReply
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import ToolRegistry
from mantle.substrate.agents_fakes import InMemoryAgentStore
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.device_access_protocol import FolderGrant
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskDraft, Transition

ALICE = TenantContext(UUID(int=1001))
BOT = UUID(int=1002)
LAPTOP = UUID(int=1003)
START = datetime(2026, 12, 19, tzinfo=UTC)
RUNTIME: JsonObject = {
    "kind": "acp",
    "agent": "claude",
    "cwd": "/home/me/project",
    "device_id": str(LAPTOP),
}


@dataclass
class Case:
    handle: RunHandle
    runtime: RuntimeSelector
    model: ScriptedModel
    tasks: InMemoryTaskStore
    device: AsyncMock
    probe: AsyncMock
    used_up: AsyncMock
    background: AsyncMock
    access: InMemoryDeviceAccessStore

    async def run(self) -> list[RunEvent]:
        return [event async for event in self.runtime.execute(self.handle)]


async def _case(
    *,
    online: bool = False,
    bound: bool = True,
    grant: bool = True,
    mode: str = "allow",
    external: bool = True,
    policy: bool = True,
    spec: JsonObject | None = None,
    ledger: InMemoryAgentStore | None = None,
) -> Case:
    clock = FakeClock(START)
    seq = iter(range(1, 999))

    def ids() -> UUID:
        return UUID(int=next(seq))

    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    await bots.create(ALICE, BotDraft(BOT, "helper", "Helper", "#4f46e5", sample_template()), START)
    runtime: JsonObject = {**RUNTIME, "fallback": "native"} if spec is None else spec
    bot = await bots.update(
        ALICE,
        BOT,
        BotChanges(
            runtime=runtime,
            allowed_devices=(LAPTOP,) if bound else (),
            permission_mode={
                "preset": "custom",
                "rules": [{"class": "agent.elevate", "decision": mode}],
            },
        ),
        None,
        START,
    )
    access = InMemoryDeviceAccessStore(lambda ctx, key: ctx == ALICE and key in {LAPTOP, BOT}, bots)
    if grant:
        await access.grant(
            ALICE, FolderGrant(ids(), LAPTOP, "/home/me", "agent", None, None, START)
        )
    device = AsyncMock()
    device.devices.return_value = [
        DeviceView(LAPTOP, "Laptop", online, frozenset({"invoke.v1", "agents.v1", "acp"}))
    ]
    probe = AsyncMock(return_value=True)
    used_up = AsyncMock(return_value=False)
    background = AsyncMock(return_value=[])
    tasks = InMemoryTaskStore(events, lambda ctx, key: (2, "active") if key == BOT else None)
    service = TaskService(tasks, clock, ids)
    task = await service.create(ALICE, TaskDraft(ids(), BOT, "review", {}, conversation_id=ids()))
    (run,) = await tasks.runs(ALICE, task.id)
    permissions = (
        ToolPermissions(PermissionEngine(bots, events, clock), access, clock, ids, 60)
        if policy
        else None
    )
    model = ScriptedModel([ModelReply("answer", (), "sim")])
    native = AgentRuntime(
        model=model,
        tasks=tasks,
        service=service,
        registry=ToolRegistry(),
        clock=clock,
        permissions=permissions,
    )
    local = (
        ExternalRuntime(
            bridge=device,
            tasks=tasks,
            service=service,
            clock=clock,
            ids=ids,
            history=AsyncMock(return_value=[]),
            access=access,
            permissions=permissions,
            confirm_absence=probe,
            used_up=used_up,
            background=background,
            ledger=ledger,
        )
        if external
        else None
    )
    return Case(
        RunHandle(ALICE, bot, task, run),
        RuntimeSelector(native, local),
        model,
        tasks,
        device,
        probe,
        used_up,
        background,
        access,
    )


@pytest.mark.parametrize(("online", "reason"), [(False, "device_offline"), (True, "agent_missing")])
async def test_explicit_switch_notices_precede_model_and_persist(online: bool, reason: str) -> None:
    case = await _case(online=online)
    events = case.runtime.execute(case.handle)
    notice = await anext(events)
    assert notice.kind == "message" and "可能产生费用" in notice.text
    assert not case.model.calls and not case.device.invoke.await_count
    case.probe.assert_awaited_once_with(ALICE, LAPTOP, "claude", not online)
    task = await case.tasks.get(ALICE, case.handle.task.id)
    assert task and task.progress["executor_fallback"] == {
        "from": "local_agent",
        "to": "native",
        "reason": reason,
        "may_charge": True,
        "bot_version": case.handle.bot.version,
    }
    rest = [event async for event in events]
    assert rest[-1].kind == "done"
    (call,) = case.model.calls
    assert call.profile == "chat" and not case.device.invoke.await_count
    run = await case.tasks.get_run(ALICE, case.handle.run.id)
    assert run and run.checkpoint["executor_fallback"] == task.progress["executor_fallback"]
    final = await case.tasks.get(ALICE, case.handle.task.id)
    assert (
        final
        and final.status == "done"
        and final.progress["executor_fallback"] == task.progress["executor_fallback"]
    )


@pytest.mark.parametrize("spec", [RUNTIME, {**RUNTIME, "fallback": "wait"}])
async def test_wait_by_default_or_when_opted_out(spec: JsonObject) -> None:
    case = await _case(spec=spec)
    events = await case.run()
    assert events[0].data.get("wait_on") == "device" and not case.model.calls
    case.probe.assert_not_awaited()


async def test_home_device_does_not_override_an_explicit_allowlist() -> None:
    case = await _case()
    bot = replace(case.handle.bot, home_device=LAPTOP, allowed_devices=(UUID(int=4321),))
    case.handle = replace(case.handle, bot=bot)
    await case.run()
    assert not case.model.calls and not case.device.invoke.await_count
    case.probe.assert_not_awaited()


@pytest.mark.parametrize("reason", ["bound", "grant", "deny", "external", "policy"])
async def test_invalid_or_missing_authority_does_not_fall_back(reason: str) -> None:
    case = await _case(
        bound=reason != "bound",
        grant=reason != "grant",
        external=reason != "external",
        policy=reason != "policy",
        mode="deny" if reason == "deny" else "allow",
    )
    await case.run()
    assert not case.model.calls and not case.device.invoke.await_count
    case.probe.assert_not_awaited()


@pytest.mark.parametrize(
    "checkpoint",
    [
        {"acp_session": "resume"},
        {"acp_active_version": 2},
        {"acp_pending_session": "pending"},
        {"completed_tools": ["done"]},
        {"in_flight_tool": "records.put"},
        {"mcp_completed": "ok"},
        {"approval_id": str(UUID(int=31))},
    ],
)
async def test_resuming_local_work_never_transfers_to_paid_model(checkpoint: JsonObject) -> None:
    case = await _case()
    case.handle = replace(case.handle, run=replace(case.handle.run, checkpoint=checkpoint))
    await case.run()
    assert not case.model.calls and not case.device.invoke.await_count
    case.probe.assert_not_awaited()


@pytest.mark.parametrize("failure", [DeviceOffline, TimeoutError, PermissionError])
async def test_inventory_error_does_not_imply_missing(failure: type[Exception]) -> None:
    case = await _case(online=True)
    case.probe.side_effect = failure
    await case.run()
    assert not case.model.calls and not case.device.invoke.await_count


async def test_agent_missing_on_wait_does_not_invoke_or_charge() -> None:
    ledger = InMemoryAgentStore(lambda ctx, d: d == LAPTOP, lambda ctx, s: True)
    case = await _case(online=True, ledger=ledger, spec=RUNTIME)
    events = await case.run()
    assert events[0].data.get("wait_on") == "device"
    assert not case.model.calls and not case.device.invoke.await_count


async def test_device_loss_after_dispatch_cannot_fall_back() -> None:
    case = await _case(online=True, policy=False)
    case.device.invoke.side_effect = DeviceOffline
    events = await case.run()
    assert case.device.invoke.await_count and not case.model.calls
    assert events[-1].data == {"wait_on": "device"}
    case.probe.assert_not_awaited()


async def test_probe_cannot_bypass_revoked_authorization() -> None:
    case = await _case()

    async def revoke(*args: object) -> bool:
        (grant,) = await case.access.grants(ALICE, LAPTOP)
        await case.access.revoke(ALICE, grant.id)
        return True

    case.probe.side_effect = revoke
    await case.run()
    case.probe.assert_awaited_once()
    assert not case.model.calls


async def test_native_executor_uses_configured_profile() -> None:
    case = await _case(spec={"kind": "native", "profile": "quality"})
    await case.run()
    (call,) = case.model.calls
    assert call.profile == "quality"
    case.probe.assert_not_awaited()


async def test_existing_acp_session_in_same_conversation_prevents_switch() -> None:
    case = await _case()
    service = TaskService(case.tasks, FakeClock(START), lambda: UUID(int=3001))
    sibling = await service.create(
        ALICE,
        TaskDraft(
            UUID(int=3000),
            BOT,
            "prior turn",
            {},
            conversation_id=case.handle.task.conversation_id,
        ),
    )
    (prior,) = await case.tasks.runs(ALICE, sibling.id)
    await case.tasks.checkpoint(
        ALICE,
        prior.id,
        {"acp_session": "earlier", "acp_bot_version": case.handle.bot.version},
        None,
    )
    await case.run()
    case.probe.assert_not_awaited()
    assert not case.model.calls and not case.device.invoke.await_count


async def test_switch_does_not_restart_acp_after_a_native_interruption() -> None:
    case = await _case()
    running = case.runtime.execute(case.handle)
    notice = await anext(running)
    assert notice.kind == "message" and not case.model.calls
    await running.aclose()
    saved = await case.tasks.get_run(ALICE, case.handle.run.id)
    assert saved and "executor_fallback" in saved.checkpoint
    case.handle = replace(case.handle, run=saved)
    case.device.devices.return_value = [
        DeviceView(LAPTOP, "Laptop", True, frozenset({"acp", "invoke.v1"}))
    ]
    events = await case.run()
    assert events[-1].kind == "done" and len(case.model.calls) == 1
    assert not case.device.invoke.await_count
    case.probe.assert_awaited_once()


@pytest.mark.parametrize("grant", [True, False])
async def test_a_bot_that_asks_before_each_start_still_hands_over(grant: bool) -> None:
    """The approval is for starting the agent on the device, which does not happen here."""
    case = await _case(mode="ask", grant=grant)
    events = await case.run()
    assert "设备离线" in events[0].text and events[-1].kind == "done"
    assert len(case.model.calls) == 1 and not case.device.invoke.await_count
    assert not await case.access.approvals(ALICE)


async def test_a_used_up_plan_hands_over_before_anything_starts() -> None:
    case = await _case(online=True, mode="ask")
    case.probe.return_value = False  # The agent is there.
    case.used_up.return_value = True
    events = await case.run()
    assert "额度已用完" in events[0].text and "可能产生费用" in events[0].text
    assert events[-1].kind == "done" and len(case.model.calls) == 1
    case.used_up.assert_awaited_once_with(ALICE, LAPTOP, "claude", RUNTIME["cwd"])
    assert not case.device.invoke.await_count and not await case.access.approvals(ALICE)
    task = await case.tasks.get(ALICE, case.handle.task.id)
    assert task and isinstance(marker := task.progress["executor_fallback"], dict)
    assert marker["reason"] == "quota_exhausted"


@pytest.mark.parametrize("why", ["quota_left", "waits", "started", "denied", "revoked"])
async def test_a_used_up_plan_moves_only_untouched_work_the_owner_allowed(why: str) -> None:
    case = await _case(
        online=True,
        spec={**RUNTIME, "fallback": "wait"} if why == "waits" else None,
        mode="deny" if why == "denied" else "allow",
    )
    case.probe.return_value = False

    async def answer(*args: object) -> bool:
        if why == "revoked":
            (grant,) = await case.access.grants(ALICE, LAPTOP)
            await case.access.revoke(ALICE, grant.id)
        return why != "quota_left"

    case.used_up.side_effect = answer
    if why == "started":
        run = replace(case.handle.run, checkpoint={"acp_active_version": 2})
        case.handle = replace(case.handle, run=run)
    await case.run()
    assert not case.model.calls
    assert case.used_up.await_count == (why in ("quota_left", "revoked"))


async def _earlier(case: Case, *, ended: bool, native: bool = False, key: int = 3000) -> None:
    clock = FakeClock(START)
    service = TaskService(case.tasks, clock, lambda: UUID(int=key + 1))
    chat = case.handle.task.conversation_id
    task = await service.create(
        ALICE, TaskDraft(UUID(int=key), BOT, "earlier", {}, conversation_id=chat)
    )
    (run,) = await case.tasks.runs(ALICE, task.id)
    held: JsonObject = {"executor_fallback": {"to": "native"}}
    session: JsonObject = {"acp_session": "earlier", "acp_bot_version": case.handle.bot.version}
    await case.tasks.checkpoint(
        ALICE, run.id, held if native else session, held if native else None
    )
    if ended:
        await service.move(ALICE, task.id, Transition("done"))


async def test_a_new_message_hands_over_after_the_agents_finished_turns() -> None:
    case = await _case()
    await _earlier(case, ended=True)
    events = await case.run()
    assert events[-1].kind == "done" and len(case.model.calls) == 1


@pytest.mark.parametrize("native", [True, False])
async def test_the_agent_is_told_what_was_said_in_its_place(native: bool) -> None:
    case = await _case(online=True, policy=False)
    await _earlier(case, ended=True)
    if native:
        await _earlier(case, ended=True, native=True, key=3100)
    case.device.invoke.return_value = InvokeOutcome(True, {"text": "back"})
    await case.run()
    (call,) = case.background.await_args_list
    assert call.args == (ALICE, case.handle.task, native)
