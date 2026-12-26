"""B-04. ACP reads require both a live invoke and an independent grant."""

import asyncio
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
from mantle.runtime.agent_questions import AgentQuestions
from mantle.runtime.agent_tools import AgentToolCalls
from mantle.runtime.devices import DeviceView, InvokeOutcome
from mantle.runtime.external import ExternalRuntime
from mantle.runtime.progress import NOTE as PROGRESS_NOTE
from mantle.runtime.research_tools import RESEARCH_READS, RESEARCH_WRITES, build_research_tools
from mantle.runtime.tools import Tool, ToolRegistry, ToolResult
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.device_access_protocol import ApprovalUse
from tests.unit import test_skill_tools as fixture
from tests.unit.test_research_tools import EXAMPLES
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
    assert f"{PROGRESS_NOTE}\n\nsummarize" in prompt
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


@pytest.mark.parametrize("scope", ["research", "legacy", "learning", "denied", "unbound"])
async def test_acp_only_offers_granted_research_inspection_on_current_project(
    monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    role = replace(sample_template(), tools=[*sorted(RESEARCH_WRITES), "research.ideas"])
    monkeypatch.setattr(fixture, "sample_template", lambda: role)
    rule: JsonObject | None = None
    expected: set[str] = set()
    if scope == "legacy":
        monkeypatch.setattr(fixture, "PROJECT", fixture.ROOT + "/project:old")
        expected = {"research.ideas"}
    if scope == "learning":
        monkeypatch.setattr(fixture, "PROJECT", fixture.ROOT + "/domain:learning/project:hub")
    if scope == "denied":
        rule = {"class": "read", "scope": PROJECT + "/doc:private", "decision": "deny"}
    if scope == "research":
        expected = set(RESEARCH_READS)
    read = AsyncMock(return_value="Inspect </external> text")
    propose = AsyncMock()
    case, calls = await _setup(
        registry=ToolRegistry(build_research_tools(read, propose)), rule=rule
    )
    run = case.call.run
    key = (ALICE, LAPTOP, run.id, run.lease_epoch)
    await case.tasks.checkpoint(ALICE, run.id, {"acp_active_version": case.call.bot.version}, None)
    reads = await calls.prepare_reads(case.call, LAPTOP)
    assert reads
    if scope != "unbound":
        await calls.open_reads(reads)
    catalog = await calls.call(*key, "mantle.tools", {})
    assert catalog.ok
    assert {row["name"] for row in json.loads(catalog.content) if "research." in row["name"]} == {
        "mantle." + name for name in expected
    }
    for name in EXAMPLES:
        assert not (await calls.call(*key, name, EXAMPLES[name])).ok
        result = await calls.call(*key, "mantle." + name, EXAMPLES[name])
        assert result.ok == (name in expected)
        if result.ok:
            assert "Inspect &lt;/external&gt; text" in result.content
            assert read.await_args is not None
            context, method, project, params = read.await_args.args
            assert (context.trust, context.tainted_by) == ("untrusted", (f"device:{LAPTOP}",))
            assert (method, project, params) == (name, fixture.PROJECT, EXAMPLES[name])
    assert not (
        await calls.call(*key, "mantle.research.ideas", {"project": PROJECT + "/doc:private"})
    ).ok
    assert read.await_count == len(expected)
    propose.assert_not_awaited()
    calls.close_reads(reads)
    assert not (await calls.call(*key, "mantle.research.ideas", {})).ok


@pytest.mark.parametrize("action", ["bot", "lease", "close"])
async def test_acp_research_drops_results_after_revocation(action: str) -> None:
    read = AsyncMock()
    case, calls = await _setup(registry=ToolRegistry(build_research_tools(read)))
    run = case.call.run
    await case.tasks.checkpoint(ALICE, run.id, {"acp_active_version": case.call.bot.version}, None)
    reads = await calls.prepare_reads(case.call, LAPTOP)
    assert reads
    await calls.open_reads(reads)

    async def drop(*args: object) -> str:
        if action == "bot":
            await case.bots.update(ALICE, BOT, BotChanges(projects=()), case.call.bot.version, NOW)
        if action == "lease":
            assert isinstance(case.service.clock, FakeClock)
            case.service.clock.advance(timedelta(hours=1))
        if action == "close":
            calls.close_reads(reads)
        return "unavailable result"

    read.side_effect = drop
    result = await calls.call(ALICE, LAPTOP, run.id, run.lease_epoch, "mantle.research.ideas", {})
    read.assert_awaited_once()
    assert not result.ok and "unavailable result" not in str(result)
    calls.close_reads(reads)


@pytest.mark.parametrize("prefix", ["", "mantle."])
async def test_bound_acp_bare_and_prefixed_tools_require_same_capability(
    monkeypatch: pytest.MonkeyPatch, prefix: str
) -> None:
    role = replace(sample_template(), tools=["records.search"])
    monkeypatch.setattr(fixture, "sample_template", lambda: role)
    denied = AsyncMock()
    query = AsyncMock(return_value=ToolResult("record"))
    registry = ToolRegistry(
        [
            Tool("memory.recall", "recall", {}, "read", denied),
            Tool("memory.remember", "remember", {}, "memory.write", denied),
            Tool("experiments.best", "best", {}, "read", denied),
            Tool("records.put", "put", {}, "record.write", denied),
            Tool("records.query", "query", {}, "read", query),
            Tool("device.copy", "copy", {}, "files.write", denied, resolves_device=True),
        ]
    )
    case, calls = await _setup(registry=registry)
    run = case.call.run
    key = (ALICE, LAPTOP, run.id, run.lease_epoch)
    calls.questions = AgentQuestions()
    calls.questions.open(ALICE, run, asyncio.Queue())
    assert not (await calls.call(*key, prefix + "records.query", {})).ok
    await case.tasks.checkpoint(ALICE, run.id, {"acp_active_version": case.call.bot.version}, None)
    catalog = await calls.call(*key, "mantle.tools", {})
    assert {row["name"] for row in json.loads(catalog.content)} == {
        "records.query",
        "mantle.records.query",
        "files.share",
        "mantle.files.share",
        "mantle.device.copy",
    }
    for name in (
        "memory.recall",
        "memory.remember",
        "experiments.best",
        "records.put",
        "files.share",
    ):
        params: JsonObject = (
            {"from_device": str(OTHER), "to_device": str(LAPTOP)} if name == "files.share" else {}
        )
        assert not (await calls.call(*key, prefix + name, params)).ok
    assert not (await calls.call(*key, "device.copy", {})).ok
    denied.assert_not_awaited()
    assert (await calls.call(*key, prefix + "records.query", {})).ok
    query.assert_awaited_once()
    await case.bots.update(ALICE, BOT, BotChanges(status="paused"), case.call.bot.version, NOW)
    assert not (await calls.call(*key, prefix + "records.query", {})).ok
    query.assert_awaited_once()


async def test_legacy_private_observation_cannot_be_redirected_to_project() -> None:
    candidate = AsyncMock()
    registry = ToolRegistry([Tool("memory.remember", "remember", {}, "memory.write", candidate)])
    case, _ = await _setup(registry=registry)
    legacy = await case.bots.update(
        ALICE, BOT, BotChanges(allowed_devices=()), case.call.bot.version, NOW
    )
    calls = AgentToolCalls(registry, case.tasks, case.bots, case.service.clock, AsyncMock())
    run = case.call.run
    assert "memory.remember" in {t["name"] for t in calls.catalog(legacy)}
    assert not (
        await calls.call(
            ALICE, LAPTOP, run.id, run.lease_epoch, "memory.remember", {"project": PROJECT}
        )
    ).ok
    candidate.assert_not_awaited()
    for enabled in (True, False):
        modern = AgentToolCalls(
            registry,
            case.tasks,
            case.bots,
            case.service.clock,
            AsyncMock(),
            permissions=case.engine if enabled else None,
            skills=case.service if not enabled else None,
        )
        assert not modern.catalog(legacy)
        assert not (
            await modern.call(ALICE, LAPTOP, run.id, run.lease_epoch, "memory.remember", {})
        ).ok
    candidate.assert_not_awaited()
