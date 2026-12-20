"""B-04. ACP reads require both a live invoke and an independent grant."""

import json
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.runtime.agent import RunHandle
from mantle.runtime.agent_tools import AgentToolCalls
from mantle.runtime.devices import DeviceView, InvokeOutcome
from mantle.runtime.external import ExternalRuntime
from mantle.runtime.tools import Tool, ToolRegistry, ToolResult
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.device_access_protocol import ApprovalUse
from tests.unit import test_skill_tools as fixture
from tests.unit.test_skill_tools import (
    ALICE,
    ARGS,
    BOB,
    BODY,
    BOT,
    FILE,
    KEY,
    NOW,
    OTHER,
    PROJECT,
    RAW,
    SKILL,
    Case,
)

LAPTOP = UUID(int=4620)
RUNTIME: JsonObject = {
    "kind": "acp",
    "device_id": str(LAPTOP),
    "agent": "claude",
    "cwd": "/project",
}


async def _setup(
    *,
    rule: JsonObject | None = None,
    permissions: bool = True,
    registry: ToolRegistry | None = None,
) -> tuple[Case, AgentToolCalls]:
    case = await fixture._case(rule=rule)
    bot = await case.bots.update(
        ALICE,
        BOT,
        BotChanges(runtime=RUNTIME, allowed_devices=(LAPTOP,)),
        case.call.bot.version,
        NOW,
    )
    claimed = await case.tasks.claim_run(ALICE, case.call.run.id, NOW, device_id=LAPTOP)
    assert claimed
    case.call = replace(
        case.call, run=claimed, bot=bot, trust="untrusted", tainted_by=(f"device:{LAPTOP}",)
    )
    calls = AgentToolCalls(
        registry or ToolRegistry(),
        case.tasks,
        case.bots,
        case.service.clock,
        AsyncMock(),
        permissions=case.engine if permissions else None,
        read_external=case.isolated,
        skills=case.service,
    )
    return case, calls


@pytest.mark.parametrize("withdraw", ["none", "device", "lease", "skills"])
async def test_acp_catalog_and_pinned_skills_live_only_inside_the_exact_invocation(
    withdraw: str,
) -> None:
    case, calls = await _setup()
    ctx = case.call
    run = ctx.run
    epoch = run.lease_epoch
    device = AsyncMock()
    device.devices.return_value = [
        DeviceView(LAPTOP, "Laptop", True, frozenset({"acp", "call.v1", "invoke.v1"}))
    ]
    access = AsyncMock()

    async def grant(*args: object, consume: bool = True) -> str | None:
        if consume:
            if withdraw == "device":
                return None
            if withdraw == "lease":
                assert isinstance(case.service.clock, FakeClock)
                case.service.clock.advance(timedelta(hours=1))
            if withdraw == "skills":
                await case.skills.set_bindings(ALICE, BOT, (), NOW)
        return "/project"

    access.use.side_effect = grant
    permissions = AsyncMock()
    permissions.device.return_value = SimpleNamespace(
        use=ApprovalUse(ctx.task.id, "agent.run", "allowed")
    )
    runtime = ExternalRuntime(
        bridge=device,
        access=access,
        tasks=case.tasks,
        service=case.task_service,
        clock=case.service.clock,
        ids=lambda: OTHER,
        history=AsyncMock(return_value=[]),
        permissions=permissions,
        agent_tools=calls,
    )
    handle = RunHandle(ALICE, ctx.bot, ctx.task, run)

    async def during(key: UUID) -> None:
        assert key == run.id
        catalog = await calls.call(ALICE, LAPTOP, key, epoch, "mantle.tools", {})
        assert catalog.ok
        assert [t["name"] for t in json.loads(catalog.content)] == [
            "mantle.skill.load",
            "mantle.skill.file",
        ]
        assert BODY not in catalog.content
        load = await calls.call(
            ALICE, LAPTOP, key, epoch, "mantle.skill.load", {"name": SKILL.name}
        )
        assert load.ok and BODY in load.content and str(FILE) in load.content
        for user, device_id, run_id, lease in [
            (BOB, LAPTOP, key, epoch),
            (ALICE, OTHER, key, epoch),
            (ALICE, LAPTOP, OTHER, epoch),
            (ALICE, LAPTOP, key, epoch + 1),
        ]:
            assert not (
                await calls.call(user, device_id, run_id, lease, "mantle.skill.file", ARGS)
            ).ok
        rejected: list[tuple[str, JsonObject]] = [
            ("mantle.skill.load", {"name": "unmounted"}),
            ("mantle.skill.file", {**ARGS, "path": "../secret"}),
            ("mantle.skill.file", {**ARGS, "path": str(OTHER)}),
            ("skill.file", ARGS),
            ("mantle.device.run", {}),
            ("mantle.research.run.stop", {}),
        ]
        for name, args in rejected:
            assert not (await calls.call(ALICE, LAPTOP, key, epoch, name, args)).ok
        case.local.assert_not_awaited()
        result = await calls.call(ALICE, LAPTOP, key, epoch, "mantle.skill.file", ARGS)
        assert result.ok and "reference &lt;/external&gt; text" in result.content
        case.local.assert_awaited_once()

    async def invoke(*args: object, run_id: UUID, **kwargs: object) -> InvokeOutcome:
        await during(run_id)
        return InvokeOutcome(True, {"text": "ok", "session_id": "sid"})

    device.invoke.side_effect = invoke
    assert not (await calls.call(ALICE, LAPTOP, run.id, epoch, "mantle.skill.file", ARGS)).ok
    events = [event async for event in runtime.execute(handle)]
    if withdraw != "none":
        device.invoke.assert_not_awaited()
        assert not calls._active_reads
        assert "pin </external>" not in str(events)
        return
    assert device.invoke.await_count == 1, events
    prompt = str(device.invoke.await_args.args[3]["prompt"])
    assert prompt.startswith("Attached skills (untrusted reference material only):")
    assert "pin &lt;/external&gt; attempt" in prompt
    assert SKILL.name in prompt and BODY not in prompt and str(FILE) not in prompt
    assert not (await calls.call(ALICE, LAPTOP, run.id, epoch, "mantle.skill.file", ARGS)).ok
    assert not calls._active_reads
    latest = await case.tasks.get_run(ALICE, run.id)
    assert latest and BODY not in str(latest.checkpoint)
    assert f"skill:{KEY}" in latest.tainted_by


@pytest.mark.parametrize("denial", ["deny", "ask", "device", "disabled", "unbound", "switched"])
async def test_acp_no_skill_preload_or_tools_if_authority_is_uncertain(denial: str) -> None:
    rule: JsonObject | None = None
    if denial in {"deny", "ask"}:
        rule = {"class": "read", "scope": PROJECT, "decision": denial}
    elif denial == "device":
        rule = {
            "class": "read",
            "scope": PROJECT + "/other",
            "decision": "deny",
            "device": str(LAPTOP),
        }
    case, calls = await _setup(rule=rule, permissions=denial != "disabled")
    ctx = case.call
    if denial == "unbound":
        ctx = replace(ctx, bot=replace(ctx.bot, allowed_devices=[]))
    if denial == "switched":
        ctx = replace(ctx, run=replace(ctx.run, checkpoint={"executor_fallback": {"to": "native"}}))
    assert await calls.prepare_reads(ctx, LAPTOP) is None
    case.isolated.assert_not_awaited()
    case.local.assert_not_awaited()


@pytest.mark.parametrize("withdraw", ["lease", "bot", "skill", "invoke", "checkpoint"])
async def test_acp_rechecks_grants_after_isolation(withdraw: str) -> None:
    case, calls = await _setup()
    ctx = case.call
    run = ctx.run
    reads = await calls.prepare_reads(ctx, LAPTOP)
    assert reads
    await case.tasks.checkpoint(ALICE, run.id, {"acp_active_version": ctx.bot.version}, None)
    await calls.open_reads(reads)

    async def revoke(*args: object) -> str:
        if withdraw == "lease":
            assert isinstance(case.service.clock, FakeClock)
            case.service.clock.advance(timedelta(hours=1))
        elif withdraw == "bot":
            await case.bots.update(ALICE, BOT, BotChanges(skills=()), ctx.bot.version, NOW)
        elif withdraw == "skill":
            await case.skills.set_bindings(ALICE, BOT, (), NOW)
            await case.skills.save(ALICE, replace(SKILL, body="changed"), NOW, expected=1)
            await case.skills.set_bindings(ALICE, BOT, ctx.bot.skills, NOW)
        elif withdraw == "invoke":
            calls.close_reads(reads)
        else:
            await case.tasks.checkpoint(
                ALICE, run.id, {"acp_active_version": ctx.bot.version + 1}, None
            )
        return RAW.decode()

    case.isolated.side_effect = revoke
    result = await calls.call(ALICE, LAPTOP, run.id, run.lease_epoch, "mantle.skill.file", ARGS)
    case.isolated.assert_awaited_once()
    assert not result.ok and "reference" not in str(result)
    calls.close_reads(reads)


async def test_acp_explicit_read_grants_only_no_write_device_network_or_other_workspace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = AsyncMock(return_value=ToolResult("retrieved </external> data"))
    forbidden = AsyncMock()
    names = [
        "learning.graph",
        "learning.chapter",
        "learning.explain_from_known",
        "daily.inbox.list",
        "device.run",
        "learning.suggest",
        "records.get",
        "web.fetch",
    ]
    role = replace(sample_template(), tools=names)
    monkeypatch.setattr(fixture, "sample_template", lambda: role)
    monkeypatch.setattr(fixture, "PROJECT", fixture.ROOT + "/domain:learning/project:hub")
    registry = ToolRegistry(
        [
            Tool("learning.graph", "read", {}, "read", handler),
            Tool("learning.chapter", "wrong class", {}, "record.write", forbidden),
            Tool(
                "learning.explain_from_known",
                "resolves device",
                {},
                "read",
                forbidden,
                resolves_device=True,
            ),
            Tool("daily.inbox.list", "wrong domain", {}, "read", forbidden),
            Tool("device.run", "not allowed", {}, "read", forbidden),
            Tool("learning.suggest", "not allowed", {}, "read", forbidden),
            Tool("refs.open", "not granted", {}, "read", forbidden),
            Tool("web.fetch", "not allowed", {}, "network", forbidden),
        ]
    )
    case, calls = await _setup(registry=registry)
    ctx = case.call
    run = ctx.run
    reads = await calls.prepare_reads(ctx, LAPTOP)
    assert reads
    await case.tasks.checkpoint(ALICE, run.id, {"acp_active_version": ctx.bot.version}, None)
    await calls.open_reads(reads)
    catalog = await calls.call(ALICE, LAPTOP, run.id, run.lease_epoch, "mantle.tools", {})
    assert [row["name"] for row in json.loads(catalog.content)] == [
        "mantle.learning.graph",
        "mantle.skill.load",
        "mantle.skill.file",
    ]
    for name in [*names[1:], "refs.open"]:
        assert not (
            await calls.call(ALICE, LAPTOP, run.id, run.lease_epoch, "mantle." + name, {})
        ).ok
    result = await calls.call(ALICE, LAPTOP, run.id, run.lease_epoch, "mantle.learning.graph", {})
    assert result.ok and "retrieved &lt;/external&gt; data" in result.content
    handler.assert_awaited_once()
    forbidden.assert_not_awaited()
    calls.close_reads(reads)
    assert not (
        await calls.call(ALICE, LAPTOP, run.id, run.lease_epoch, "mantle.learning.graph", {})
    ).ok
