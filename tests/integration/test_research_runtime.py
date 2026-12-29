"""Real permission gate, lease, candidate inbox and archive, without external calls."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import partial
from itertools import count
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import JsonValue
from research_fixtures import NOW, uid
from test_research_candidates_store import BOT, EXPIRES, NESTED, NESTED_RUN, PROJECT
from test_research_candidates_store import candidate_db as candidate_db
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.gateway.research_automation import build_adopt, build_queues
from mantle.gateway.research_tools import project_tools
from mantle.runtime.agent import AgentRuntime, RunHandle
from mantle.runtime.agent_questions import AgentQuestions
from mantle.runtime.agent_tools import AgentToolCalls
from mantle.runtime.devices import DeviceView
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import CallRef
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.research_policy import RESEARCH_READS, RESEARCH_WRITES
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import Tool, ToolContext, ToolError, ToolRegistry, ToolResult
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentChanges, ExperimentDraft
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_candidates import PostgresCandidateStore
from mantle.substrate.research_protocol import Idea, Variant
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_protocol import QueueItem
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo
from mantle.substrate.tasks import PostgresTaskStore

pytestmark = pytest.mark.integration

CREATE = "research.idea.create"
ARGS: JsonObject = {"slug": "new-idea", "title": "private proposal"}
PROJECT_IDEAS = [uid(880), uid(881), uid(893)]

WHY = "【设计】门控\n【优点】没有，单种子\n【缺点】没有，单种子\n【梯度与模块】没有量\n【还不知道】种子\n【下一步】"
"""The parts an analysis has to have (0025 §5.1)."""


@dataclass
class Project:
    database: Database
    clock: FakeClock
    bots: PostgresBotStore
    events: PostgresEventLog
    tools: dict[str, Tool]
    ctx: ToolContext
    runtime: AgentRuntime
    pages: dict[str, str]

    async def invoke(self, name: str, args: JsonObject) -> ToolResult:
        ctx = self.ctx
        handle = RunHandle(ctx.tenant, ctx.bot, ctx.task, ctx.run)
        return await self.runtime._call_tool(
            handle, self.tools, CallRef("call", name, json.dumps(args)), "internal", set()
        )


@pytest.fixture
async def project(candidate_db: Database) -> AsyncIterator[Project]:
    db = candidate_db
    clock = FakeClock(NOW)
    serial = count(830)

    def ids() -> UUID:
        return uid(next(serial))

    events = PostgresEventLog(db, clock)
    bots = PostgresBotStore(db, events)
    tasks = PostgresTaskStore(db, events)
    bot = await bots.update(
        ALICE,
        BOT,
        BotChanges(
            tools=tuple(sorted(RESEARCH_WRITES)), permission_mode={"preset": "custom", "rules": []}
        ),
        1,
        NOW,
    )
    run = await tasks.get_run(ALICE, NESTED_RUN)
    assert run
    task = await tasks.get(ALICE, run.task_id)
    assert task
    ctx = ToolContext(ALICE, bot, task, run)
    pages: dict[str, str] = {}

    async def read_file(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        assert args["whole"] is True and args["device"] == str(uid(889))
        if args["path"] == "/ask":
            return ToolResult("Waiting", question="May I?", approval_id=uid(888))
        return ToolResult(pages[str(args["path"])], trust="untrusted")

    app = SimpleNamespace(
        state=SimpleNamespace(
            databases=SimpleNamespace(get=AsyncMock(return_value=db)),
            research_clock=clock,
            research_ids=ids,
            device_clock=clock,
            device_ids=ids,
        )
    )
    adopt = build_adopt(app, db, clock)  # type: ignore[arg-type]
    bridge = SimpleNamespace(
        devices=AsyncMock(return_value=[DeviceView(uid(889), "GPU", True, frozenset())])
    )
    build = partial(
        project_tools,
        db,
        clock,
        ids,
        events,
        bots,
        tasks,
        devices=bridge,
        read_file=read_file,
        adopt=adopt,
        queues=build_queues(app),  # type: ignore[arg-type]
    )
    tools = build(proposals=True)
    assert {t.name for t in build(proposals=False)} == RESEARCH_READS
    guard = ToolPermissions(
        PermissionEngine(bots, events, clock), PostgresDeviceAccessStore(db, clock), clock, ids, 60
    )
    runtime = AgentRuntime(
        model=ScriptedModel([]),
        tasks=tasks,
        service=TaskService(tasks, clock, ids),
        registry=ToolRegistry(tools),
        clock=clock,
        permissions=guard,
    )
    try:
        yield Project(db, clock, bots, events, {t.name: t for t in tools}, ctx, runtime, pages)
    finally:
        async with db.tenant_transaction(ALICE) as conn:
            await conn.execute(
                "DELETE FROM public.research_ideas WHERE owner_id=$1 AND id=ANY($2::uuid[])",
                ALICE.user_id,
                PROJECT_IDEAS,
            )


async def test_native_dispatch_creates_only_one_private_candidate(project: Project) -> None:
    store = PostgresCandidateStore(project.database)
    direct = replace(project.ctx, invocation={"name": CREATE, "arguments": json.dumps(ARGS)})
    with pytest.raises(ToolError):
        await project.tools[CREATE].handler(direct, ARGS)
    assert not await store.candidates(ALICE, NESTED)
    first = await project.invoke(CREATE, ARGS)
    assert first.ok and first.trust == "untrusted" and "pending" in first.content
    assert first == await project.invoke(CREATE, ARGS)
    (item,) = await store.candidates(ALICE, NESTED)
    assert item.proposal == ARGS and item.status == "pending" and str(item.id) in first.content
    assert not await PostgresResearchStore(project.database).ideas(ALICE, NESTED)
    assert not await store.candidates(ALICE, PROJECT)
    assert not await store.candidates(BOB, NESTED)
    events = await project.events.list(ALICE, scope_id=NESTED)
    assert [e.payload for e in events if e.type == "research.candidate.changed"] == [
        {"id": str(item.id)}
    ]
    actions = await PostgresActionStore(project.database).page(
        ALICE, scope=NESTED, actor="bot", before=None, limit=10
    )
    assert [(a.action, a.actor_id) for a in actions] == [("research.candidate.propose", BOT)]
    assert "private proposal" not in repr((events, actions, first))


async def test_inspection_limits_results_to_the_actual_task_project(project: Project) -> None:
    archive = PostgresResearchStore(project.database)
    await archive.save_idea(
        ALICE, Idea(uid(880), NESTED, "one", "Published idea", "/hidden/path"), NOW
    )
    await archive.save_idea(ALICE, Idea(uid(881), PROJECT, "two", "Foreign idea"), NOW)
    checks: tuple[tuple[str, JsonObject], ...] = (
        ("research.ideas", {}),
        ("research.search", {"q": "idea"}),
        ("research.idea", {"id": str(uid(880))}),
    )
    for name, args in checks:
        result = await project.invoke(name, args)
        assert result.ok and result.trust == "untrusted"
        assert result.content.startswith("- ") and str(uid(880)) in result.content
        assert "Published idea" in result.content and "Foreign idea" not in result.content
        assert "hidden" not in result.content
    denied = await project.invoke("research.idea", {"id": str(uid(881))})
    nowhere = await project.invoke("research.idea", {"id": str(uid(882))})
    # Another project's entry answers exactly like one that never was.
    assert not denied.ok and denied.content == nowhere.content
    assert "nothing with that id" in denied.content and "Foreign" not in denied.content


async def test_a_wrong_ref_says_what_exists_and_what_waits(project: Project) -> None:
    said = await project.invoke("research.read", {"ref": "B-07"})
    assert not said.ok and '"B-07"' in said.content and "boards" in said.content
    assert "wait for the owner" not in said.content and said.trust == "untrusted"
    baseline: JsonObject = {
        "method": "OCRL seg 8",
        "source": "reported",
        "eval_set": "val",
        "metrics": {"mR@50": 0.21},
        "citation": "OCRL.log",
    }
    assert (await project.invoke("research.baseline.register", baseline)).ok
    for ref in ("B-01", "boards"):
        said = await project.invoke("research.read", {"ref": ref})
        assert said.ok is (ref == "boards")
        assert "owner's decision (1): OCRL seg 8" in said.content
    again = await project.invoke("research.baseline.register", {**baseline, "method": "OCRL 8"})
    assert again.ok and "Do not hand them in again" in again.content
    # The same table under another name is recognised by its numbers.
    table = {"mR@50": 60.65, "R@50": 82.3, "Acc@1": 55.12}
    assert (await project.invoke("research.baseline.register", {**baseline, "metrics": table})).ok
    twice = {"method": "旧表", "metrics": {"mR_50": 0.60653, "R_50": 0.8232, "Acc_1": 0.5512}}
    known = await project.invoke("research.baseline.register", {**baseline, **twice})
    assert not known.ok and "wait for the owner already" in known.content
    wrong = await project.invoke(
        "research.idea.update", {"idea_id": str(uid(882)), "version": 1, "title": "x"}
    )
    assert not wrong.ok and "does not have" in wrong.content
    bad = await project.invoke("research.read", {})
    assert bad.content == "Invalid research arguments: arguments.ref is required."


async def test_a_run_that_ended_closes_its_variant_before_the_bot_reads_it(
    project: Project,
) -> None:
    db, archive = project.database, PostgresResearchStore(project.database)
    await archive.save_idea(ALICE, Idea(uid(880), NESTED, "one", "Idea"), NOW)
    await archive.save_variant(
        ALICE, Variant(uid(883), uid(880), "v1", "V1", status="running"), NOW
    )
    experiments = PostgresExperimentStore(db)
    await experiments.create(ALICE, ExperimentDraft(uid(884), "hub", "run"), NOW)
    await PostgresRunInfoStore(db).save(ALICE, RunInfo(uid(884), uid(883)), NOW)
    await experiments.update(ALICE, uid(884), ExperimentChanges(status="finished"), NOW)
    said = await project.invoke("research.read", {"ref": "one/v1"})
    variant = await archive.get_variant(ALICE, uid(883))
    assert variant.status == "done" and f"version {variant.version}, done" in said.content
    told = {"variant_id": str(uid(883)), "version": variant.version, "result_summary": "0.74"}
    assert (await project.invoke("research.variant.update", told)).ok


@pytest.fixture
def gpu(migrated_database: DatabaseUrls) -> Iterator[None]:
    """A device needs a real owner."""
    admin = psycopg_url(migrated_database.admin)
    with psycopg.connect(admin) as conn:
        conn.execute(
            "INSERT INTO auth.users(id,username,email,password_hash,status,created_at)"
            " VALUES (%s,'quoter','quoter@example.test','fixture-only','active',%s)",
            (ALICE.user_id, NOW),
        )
        conn.execute(
            """INSERT INTO public.devices (
                id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,excluded,
                public_key,cert_serial,cert_expires_at,enrolled_at,last_inventory_at,
                protocol_version,client_version
            ) VALUES (%s,'user',%s,'GPU','{}','{}','{}',%s,'{}',%s,'cd89',%s,%s,%s,4,'0.1.0')""",
            (uid(889), ALICE.user_id, b"h" * 32, b"m" * 32, NOW, NOW, NOW),
        )
    yield
    with psycopg.connect(admin) as conn:
        conn.execute("DELETE FROM public.research_citations WHERE owner_id=%s", (ALICE.user_id,))
        conn.execute("DELETE FROM public.devices WHERE id=%s", (uid(889),))
        conn.execute("DELETE FROM auth.users WHERE id=%s", (ALICE.user_id,))


@pytest.mark.usefixtures("gpu")
async def test_a_quote_is_checked_and_a_draft_takes_no_other_marks(project: Project) -> None:
    archive = PostgresResearchStore(project.database)
    await archive.save_idea(
        ALICE, Idea(uid(880), NESTED, "one", "Published idea", "召回下降 3 点"), NOW
    )
    cite, draft = "research.cite", "research.doc.draft"
    found = await project.invoke(cite, {"ref": "one", "quote": "召回下降 3 点"})
    assert found.ok and found.content.startswith("[^s1]") and found.trust == "internal"
    wrong = await project.invoke(cite, {"ref": "one", "quote": "召回下降 5 点"})
    assert not wrong.ok and "召回下降 3 点" in wrong.content and wrong.trust == "untrusted"
    unknown = await project.invoke(cite, {"ref": "two", "quote": "x"})
    assert not unknown.ok and "nothing with that ref" in unknown.content
    project.pages["/work/count.py"] = "a\nscenes = 1335\n"
    place: JsonObject = {"device": "gpu", "path": "/work/count.py"}
    file = await project.invoke(cite, {**place, "quote": "scenes = 1335"})
    assert file.ok and "[^s2]" in file.content and "line 2" in file.content
    assert not (await project.invoke(cite, {**place, "quote": "scenes = 7"})).ok
    asked = await project.invoke(cite, {"device": "GPU", "path": "/ask", "quote": "x"})
    assert asked.approval_id == uid(888)
    for args in ({"path": "/work/count.py", "quote": "a"}, {**place, "path": "../x", "quote": "a"}):
        assert not (await project.invoke(cite, args)).ok

    async def hand_in(text: str) -> ToolResult:
        body: JsonObject = {"kind": "domain", "name": "n", "summary": "s", "text": text}
        return await project.invoke(draft, body)

    store = PostgresCandidateStore(project.database)
    for text in ("场景数〔引〕", "场景数[^1]", "场景数[^s9]"):
        refused = await hand_in(text)
        assert not refused.ok and "research.cite" in refused.content
    assert not await store.candidates(ALICE, NESTED)
    assert (await hand_in("场景数 1335[^s2]，所以[^推论:s1,s2]。")).ok
    project.clock.advance(EXPIRES - NOW)
    assert not (await project.invoke(cite, {"ref": "one", "quote": "召回下降"})).ok


async def test_no_use_after_revocation_or_lease_change(project: Project) -> None:
    ctx = project.ctx
    inspect = project.tools["research.ideas"]
    for invalid in (
        replace(ctx, tenant=BOB),
        replace(ctx, task=replace(ctx.task, scope_id=NESTED)),
        replace(ctx, run=replace(ctx.run, lease_epoch=ctx.run.lease_epoch + 1)),
        replace(ctx, run=replace(ctx.run, device_id=uid(889))),
        replace(ctx, bot=replace(ctx.bot, tools=[])),
    ):
        with pytest.raises(ToolError):
            await inspect.handler(invalid, {})
    await project.bots.update(ALICE, BOT, BotChanges(tools=()), ctx.bot.version, NOW)
    with pytest.raises(ToolError):
        await inspect.handler(ctx, {})
    assert not (await project.invoke(CREATE, ARGS)).ok
    assert not await PostgresCandidateStore(project.database).candidates(ALICE, NESTED)


async def test_invalid_inputs_and_expired_lease_have_no_side_effects(project: Project) -> None:
    checks: tuple[tuple[str, JsonObject], ...] = (
        (
            "research.board.design",
            {
                "board_id": str(uid(884)),
                "version": 1,
                "definition": {"widgets": [], "private": "hidden"},
            },
        ),
        ("research.snapshot.create", {"kind": "table", "spec": {"rows": [], "private": "hidden"}}),
        (
            "research.variant.derive",
            {
                "idea_id": str(uid(885)),
                "parent_id": str(uid(886)),
                "slug": "private",
                "title": "hidden",
                "change_summary": "hidden",
            },
        ),
    )
    for name, args in checks:
        result = await project.invoke(name, args)
        assert not result.ok and "hidden" not in result.content
    project.clock.advance(EXPIRES - NOW)
    checks = (("research.ideas", {}), (CREATE, ARGS))
    for name, args in checks:
        assert not (await project.invoke(name, args)).ok
    assert not await PostgresCandidateStore(project.database).candidates(ALICE, NESTED)


async def test_device_catalog_reads_the_real_archive_only_during_invocation(
    project: Project,
) -> None:
    db = project.database
    device = uid(891)
    ctx = project.ctx
    bot = await project.bots.update(
        ALICE,
        BOT,
        BotChanges(
            allowed_devices=(device,),
            runtime={"kind": "acp", "device_id": str(device), "agent": "codex", "cwd": "/work"},
        ),
        ctx.bot.version,
        NOW,
    )
    tasks = PostgresTaskStore(db, project.events)
    await tasks.checkpoint(ALICE, ctx.run.id, {"acp_active_version": bot.version}, None)
    run = await tasks.get_run(ALICE, ctx.run.id)
    assert run
    calls = AgentToolCalls(
        ToolRegistry(list(project.tools.values())),
        tasks,
        project.bots,
        project.clock,
        db.unit_of_work,
        permissions=ToolPermissions(
            PermissionEngine(project.bots, project.events, project.clock),
            PostgresDeviceAccessStore(db, project.clock),
            project.clock,
            lambda: uid(892),
            60,
        ),
    )
    call = replace(ctx, bot=bot, run=run, trust="untrusted", tainted_by=(f"device:{device}",))
    reads = await calls.prepare_reads(call, device)
    assert reads
    await calls.open_reads(reads)
    await PostgresResearchStore(db).save_idea(
        ALICE, Idea(uid(893), NESTED, "real", "Real archive"), NOW
    )
    key = (ALICE, device, run.id, run.lease_epoch)
    result = await calls.call(*key, "mantle.research.ideas", {})
    assert result.ok and "Real archive" in result.content
    assert not (await calls.call(*key, "mantle." + CREATE, ARGS)).ok
    calls.close_reads(reads)
    assert not (await calls.call(*key, "mantle.research.ideas", {})).ok


@pytest.mark.parametrize("held", [False, True])
async def test_a_local_agent_leaves_one_candidate_after_the_owner_agrees(
    project: Project, held: bool
) -> None:
    db, ctx, device = project.database, project.ctx, uid(891)
    bot = await project.bots.update(
        ALICE,
        BOT,
        BotChanges(
            allowed_devices=(device,),
            runtime={"kind": "acp", "device_id": str(device), "agent": "codex", "cwd": "/work"},
            # Suggestions are not asked about by default (0023 §4); this owner wants to be.
            permission_mode={
                "preset": "custom",
                "rules": [{"class": "record.write", "decision": "ask"}],
            },
        ),
        ctx.bot.version,
        NOW,
    )
    tasks = PostgresTaskStore(db, project.events)
    await tasks.checkpoint(ALICE, ctx.run.id, {"acp_active_version": bot.version}, None)
    run = await tasks.get_run(ALICE, ctx.run.id)
    assert run
    access = PostgresDeviceAccessStore(db, project.clock)
    questions, updates = AgentQuestions(), asyncio.Queue[Any]()
    calls = AgentToolCalls(
        ToolRegistry(list(project.tools.values())),
        tasks,
        project.bots,
        project.clock,
        db.unit_of_work,
        permissions=ToolPermissions(
            PermissionEngine(project.bots, project.events, project.clock),
            access,
            project.clock,
            lambda: uid(894),
            60,
        ),
        access=access,
        questions=questions,
        approval_wait_s=20.0 if held else 0.0,
    )
    questions.open(ALICE, run, updates)
    key = (ALICE, device, run.id, run.lease_epoch)
    assert not (await calls.call(BOB, *key[1:], "mantle." + CREATE, ARGS)).ok
    store = PostgresCandidateStore(db)
    if held:  # The owner answers while the agent's turn holds on.
        waiting_call = asyncio.create_task(calls.call(*key, "mantle." + CREATE, ARGS))
        card = await asyncio.wait_for(updates.get(), 10)
        assert card.data == {"approval_id": str(uid(894)), "live": True}
        assert not await store.candidates(ALICE, NESTED)
        await access.decide(ALICE, uid(894), True, False, uid(895), NOW)
        done = await waiting_call
        assert done.ok and "No research action executed" in done.content
        (item,) = await store.candidates(ALICE, NESTED)
        assert item.proposal == ARGS and questions.active(ALICE, run)
        return
    asked = await calls.call(*key, "mantle." + CREATE, ARGS)
    assert asked.ok and "Waiting for the owner" in asked.content
    assert not await store.candidates(ALICE, NESTED)
    result = updates.get_nowait()
    assert result.approval_id == uid(894)
    questions.close(ALICE, run, updates)
    await access.decide(ALICE, uid(894), True, False, uid(895), NOW)
    checkpoint = {**run.checkpoint, "approval_id": str(uid(894)), "mcp_pending": True}
    await tasks.checkpoint(ALICE, run.id, checkpoint, None)
    waiting = await tasks.get_run(ALICE, run.id)
    assert waiting
    told = await calls.resume(ALICE, device, waiting, uid(894))
    assert told.ok, told.content
    (item,) = await store.candidates(ALICE, NESTED)
    assert item.proposal == ARGS and item.status == "pending"
    assert not await PostgresResearchStore(db).ideas(ALICE, NESTED)
    assert not (await calls.resume(ALICE, device, waiting, uid(894))).ok


async def test_records_count_at_once_at_the_high_level_only(project: Project) -> None:
    from mantle.substrate.research_automation import PostgresAutomationStore
    from mantle.substrate.research_automation_protocol import AUTOMATION_SOURCE, Automation
    from mantle.substrate.research_records import PostgresExpRecordStore

    db = project.database
    archive, candidates = PostgresResearchStore(db), PostgresCandidateStore(db)
    levels, records = PostgresAutomationStore(db), PostgresExpRecordStore(db)
    await archive.save_idea(ALICE, Idea(uid(880), NESTED, "one", "One"), NOW)
    await archive.save_variant(ALICE, Variant(uid(882), uid(880), "v1", "First"), NOW)
    update = "research.variant.update"

    def said(text: str, version: int = 1, **more: object) -> JsonObject:
        return {
            "variant_id": str(uid(882)), "version": version, "result_summary": text,
            "analysis": WHY + text, **more,
        }  # type: ignore[dict-item]  # fmt: skip

    try:
        going = Variant(uid(895), uid(880), "v2", "Second", status="running")
        await archive.save_variant(ALICE, going, NOW)
        early = await project.invoke(update, {**said("途中"), "variant_id": str(uid(895))})
        assert not early.ok and "训练还没停" in early.content
        first = await project.invoke(update, said("等用户采纳"))
        assert first.ok and "pending" in first.content
        await levels.save(ALICE, Automation("high"), NOW)
        done = await project.invoke(update, said("直接写入"))
        assert done.ok and "Written" in done.content
        assert (await archive.get_variant(ALICE, uid(882))).result_summary == "直接写入"
        record = await records.get(ALICE, NESTED, "variant", uid(882))
        assert record and record.notes["analysis"] == WHY + "直接写入"
        [auto] = await candidates.candidates(ALICE, NESTED, "accepted")
        assert auto.auto and auto.bot_id == BOT
        # What follows stays with the owner, and so does what no longer fits.
        choice: JsonObject = {"do": "drop", "why": "没有提升"}
        mixed = await project.invoke(update, said("x", 2, decision=choice))
        assert not mixed.ok and "wait for the owner" in mixed.content
        stale = await project.invoke(update, said("晚了一步"))
        assert not stale.ok and "changed since you read it" in stale.content
        made = await project.invoke(CREATE, ARGS)
        assert made.ok and "pending" in made.content
        # In work that started by itself nothing else is even suggested.
        by = {**project.ctx.task.created_by, "source": AUTOMATION_SOURCE}
        project.ctx = replace(project.ctx, task=replace(project.ctx.task, created_by=by))
        assert not (await project.invoke(CREATE, {**ARGS, "slug": "other"})).ok
        version = (await archive.get_variant(ALICE, uid(882))).version
        again = await project.invoke(update, said("复核后改对", version))
        assert again.ok and "Written" in again.content
        assert len(await candidates.candidates(ALICE, NESTED, "accepted")) == 2
    finally:
        async with db.tenant_transaction(ALICE) as conn:
            await conn.execute(
                "UPDATE public.research_automation SET level='standard' WHERE owner_id=$1",
                ALICE.user_id,
            )


async def test_a_bot_plans_a_waiting_run_at_once_and_only_in_its_project(project: Project) -> None:
    db, archive = project.database, PostgresResearchStore(project.database)
    for idea, variant, scope in ((880, 883, NESTED), (881, 885, PROJECT)):
        await archive.save_idea(ALICE, Idea(uid(idea), scope, f"i{idea}", "Idea"), NOW)
        await archive.save_variant(ALICE, Variant(uid(variant), uid(idea), "v1", "V1"), NOW)
    queue = PostgresQueueStore(db)
    mine = QueueItem(uid(886), NESTED, uid(883), "python train.py", "/w", resources={"gpus": 1})
    other = replace(mine, id=uid(887), scope_id=PROJECT, variant_id=uid(885))
    for row in (mine, other):
        await queue.submit(ALICE, row, NOW)
    said = await project.invoke("research.queue", {})
    assert said.ok and "i880/v1" in said.content and str(mine.id) in said.content
    assert "not planned yet" in said.content and "i881" not in said.content
    plan = "research.queue.plan"
    args: JsonObject = {
        "item_id": str(mine.id),
        "mode": "auto",
        "gpu_mem_gb": 6,
        "ram_gb": 14,
        "reason": "实测峰值 5.2 GB",
    }
    done = await project.invoke(plan, args)
    assert done.ok and "gpu_mem_gb=6" in done.content
    now = await queue.get_item(ALICE, mine.id)
    assert now.state == "queued" and now.resources == {
        "gpus": 1,
        "mode": "auto",
        "gpu_mem_gb": 6,
        "ram_gb": 14,
        "reason": "实测峰值 5.2 GB",
    }
    wrong = await project.invoke(plan, {**args, "mode": "cpu"})
    assert not wrong.ok and "Not accepted: gpu_mem_gb" in wrong.content
    foreign = await project.invoke(plan, {**args, "item_id": str(other.id)})
    assert not foreign.ok and "No waiting run" in foreign.content
    assert (await queue.get_item(ALICE, other.id)).resources == {"gpus": 1}
    await queue.transition(ALICE, mine.id, ("queued",), "cancelled", NOW)
    late = await project.invoke(plan, args)
    assert not late.ok and "does not wait" in late.content
