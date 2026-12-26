"""Drive the tool loop with a scripted model and in-memory stores."""

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.runtime import agent as agent_module
from mantle.runtime.agent import AgentRuntime, Limits, RunEvent, RunHandle, RunPrompt
from mantle.runtime.core_tools import build_core_tools
from mantle.runtime.external import ExternalRuntime
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import (
    CallRef,
    Message,
    ModelCall,
    ModelPiece,
    ModelReply,
    ModelUnavailable,
    ToolDef,
)
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import Tool, ToolContext, ToolRegistry, ToolResult, check_arguments
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.memory_protocol import MemoryDraft
from mantle.substrate.protocol import Owner
from mantle.substrate.records_fakes import InMemoryRecordStore
from mantle.substrate.records_protocol import RecordDraft
from mantle.substrate.refs_fakes import InMemoryRefStore
from mantle.substrate.run_limits_fakes import InMemoryRunLimitStore
from mantle.substrate.run_limits_protocol import RunLimits
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import Scope
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskDraft

ALICE = TenantContext(UUID(int=3401))
START = datetime(2026, 11, 2, 12, tzinfo=UTC)
ALL_TOOLS = [
    "memory.recall",
    "memory.remember",
    "records.query",
    "records.get",
    "records.put",
    "refs.open",
    "shell.exec",
]


def _scope(scope_id: str, kind: str, parent: str | None) -> Scope:
    return Scope(
        scope_id, Owner.user(ALICE.user_id), kind, parent, None, "active", {}, START, START
    )


@dataclass(slots=True)
class World:
    runtime: AgentRuntime
    model: ScriptedModel
    tasks: InMemoryTaskStore
    service: TaskService
    records: InMemoryRecordStore
    memory: InMemoryMemoryStore
    registry: ToolRegistry
    handle: RunHandle
    access: InMemoryDeviceAccessStore


def _reply(content: str = "", *calls: tuple[str, Mapping[str, JsonValue]]) -> ModelReply:
    return ModelReply(
        content,
        tuple(CallRef(f"call-{i}", name, json.dumps(args)) for i, (name, args) in enumerate(calls)),
        "sim-chat",
    )


async def _world(
    replies: list[ModelReply | None],
    *,
    limits: Limits | None = None,
    extra: tuple[Tool, ...] = (),
    m5: bool = False,
    restrict_project: bool = False,
) -> World:
    clock = FakeClock(START)
    counter = iter(range(3500, 9999))

    def ids() -> UUID:
        return UUID(int=next(counter))

    events = InMemoryEventLog(clock)
    root = f"user:{ALICE.user_id}"
    bot_scope = f"{root}/agent:helper"
    scopes = InMemoryScopeStore(
        events,
        [
            _scope(root, "user", None),
            _scope(bot_scope, "agent", root),
            _scope(f"{root}/project:private", "project", root),
        ],
    )
    bots = InMemoryBotStore(events)
    bot_id = ids()
    template = sample_template()
    await bots.create(ALICE, BotDraft(bot_id, "helper", "Helper", "#4f46e5", template), START)
    if restrict_project:
        project = f"{root}/project:private"
        await bots.update(
            ALICE,
            bot_id,
            BotChanges(
                projects=[project],
                permission_mode={
                    "preset": "custom",
                    "rules": [{"class": "read", "scope": project, "decision": "deny"}],
                },
            ),
            None,
            START,
        )
    created = await bots.get(ALICE, bot_id)
    assert created is not None
    # More tools than M2 allows, so the registry's class filter is exercised.
    bot = replace(created, tools=[*ALL_TOOLS, *([t.name for t in extra] if m5 else [])])

    def lookup(ctx: TenantContext, wanted: UUID) -> tuple[int, str] | None:
        return (3, "active") if wanted == bot_id and ctx == ALICE else None

    tasks = InMemoryTaskStore(events, lookup)
    service = TaskService(tasks, clock, ids)
    task = await service.create(ALICE, TaskDraft(ids(), bot_id, "Summarise my notes", {}))
    (run,) = await tasks.runs(ALICE, task.id)
    memory = InMemoryMemoryStore(events, scopes)
    records = InMemoryRecordStore(events, scopes)
    refs = InMemoryRefStore(events, scopes)
    registry = ToolRegistry(
        [
            *build_core_tools(
                memory=memory, records=records, refs=refs, tasks=tasks, clock=clock, ids=ids
            ),
            *extra,
        ]
    )
    model = ScriptedModel(replies)
    access = InMemoryDeviceAccessStore(lambda ctx, key: ctx == ALICE and key == bot.id, bots)
    runtime = AgentRuntime(
        permissions=ToolPermissions(
            PermissionEngine(bots, events, clock), access, clock, ids, 86400, records, refs, memory
        )
        if m5
        else None,
        model=model,
        tasks=tasks,
        service=service,
        registry=registry,
        clock=clock,
        limits=limits,
    )
    handle = RunHandle(ALICE, bot, task, run, template.instructions)
    return World(runtime, model, tasks, service, records, memory, registry, handle, access)


async def _run(world: World) -> list[RunEvent]:
    return [event async for event in world.runtime.execute(world.handle)]


async def _status(world: World) -> tuple[str, str]:
    task = await world.tasks.get(ALICE, world.handle.task.id)
    run = await world.tasks.get_run(ALICE, world.handle.run.id)
    assert task is not None and run is not None
    return task.status, run.status


async def test_tool_loop_writes_a_record_then_answers() -> None:
    world = await _world(
        [
            _reply("", ("records.put", {"type": "note", "body": {"text": "Milk and eggs"}})),
            _reply("", ("records.query", {"type": "note"}), ("memory.recall", {"query": "milk"})),
            _reply("Saved your list."),
        ]
    )
    events = await _run(world)
    kinds = [event.kind for event in events]
    assert kinds.count("tool_call") == 3 and kinds[-1] == "done"
    results = [event for event in events if event.kind == "tool_result"]
    assert all(event.data["ok"] for event in results)
    assert "Milk and eggs" in results[1].text and "[note]" in results[1].text
    assert await _status(world) == ("done", "done")
    (run,) = await world.tasks.runs(ALICE, world.handle.task.id)
    assert run.summary == "Saved your list."
    first_call = world.model.calls[0]
    assert first_call.messages[0].role == "system" and "Helper" in first_call.messages[0].content
    assert first_call.messages[-1].content == "Summarise my notes"
    names = {tool.name for tool in first_call.tools}
    assert "shell.exec" not in names and {"ask_user", "tasks.update"} <= names
    third = world.model.calls[2].messages
    assert [m.role for m in third[-3:]] == ["assistant", "tool", "tool"]


async def test_mixed_read_results_label_later_replies_and_bot_writes() -> None:
    world = await _world(
        [
            _reply(
                "",
                ("memory.recall", {"query": "orchid"}),
                ("records.query", {"text": "orchid"}),
                ("records.put", {"type": "note", "body": {"text": "Independent note"}}),
            ),
            _reply(
                "I found the project notes.",
                ("records.put", {"type": "note", "body": {"text": "Orchid draft"}}),
                ("memory.remember", {"kind": "fact", "content": "Orchid notes found"}),
            ),
            _reply("The draft is saved."),
        ]
    )
    scope = world.handle.bot.scope_id
    memory_id, record_id = UUID(int=3498), UUID(int=3499)
    source = origin("import", "import:sample")
    await world.memory.remember(
        ALICE,
        MemoryDraft(memory_id, scope, "fact", "Orchid data", trust="untrusted", provenance=source),
        START,
    )
    await world.records.create(
        ALICE,
        RecordDraft(record_id, scope, "note", {"text": "Orchid source"}, "untrusted", source),
        START,
    )
    events = await _run(world)
    results = [event for event in events if event.kind == "tool_result"]
    assert [event.trust for event in results[:3]] == ["untrusted", "untrusted", "internal"]
    before, after = [event.text.split()[1] for event in results if event.text.startswith("Saved ")]
    first = await world.records.get(ALICE, UUID(before))
    derived = await world.records.get(ALICE, UUID(after))
    items = await world.memory.list_items(ALICE, scope)
    (remembered,) = [item for item in items if item.id != memory_id]
    (run,) = await world.tasks.runs(ALICE, world.handle.task.id)
    bot_source = origin("bot", f"run:{run.id}", bot_id=run.bot_id)
    assert first is not None and first.trust == "internal"
    assert derived is not None and (derived.trust, derived.provenance) == ("untrusted", bot_source)
    assert (remembered.trust, remembered.provenance) == ("untrusted", bot_source)
    assert set(run.tainted_by) == {f"memory:{memory_id}", f"record:{record_id}"}
    assert all(
        (event.trust, event.provenance) == ("untrusted", bot_source)
        for event in events
        if event.kind == "token" or (event.kind == "message" and event.text)
    )


async def test_bad_arguments_and_unknown_tools_go_back_to_the_model() -> None:
    world = await _world(
        [
            _reply("", ("records.put", {"body": "not an object"}), ("nope", {})),
            _reply("", ("records.get", {"id": str(UUID(int=1))})),
            _reply("Done."),
        ]
    )
    events = await _run(world)
    results = [event for event in events if event.kind == "tool_result"]
    assert [event.data["ok"] for event in results] == [False, False, False]
    assert "body must be object" in results[0].text
    assert "no tool named nope" in results[1].text
    assert results[2].text == "No such record"
    assert await _status(world) == ("done", "done")


async def test_the_same_tool_failing_three_times_fails_the_run() -> None:
    bad = ("records.get", {"id": str(UUID(int=7))})
    # Not even the report can be written: the reason stays the tool.
    world = await _world([_reply("", bad, bad, bad), None])
    events = await _run(world)
    assert events[-1].kind == "error" and events[-1].data["code"] == "tool_failures"
    assert await _status(world) == ("failed", "failed")


async def test_a_stuck_run_tells_the_user_before_it_ends() -> None:
    bad = ("records.get", {"id": str(UUID(int=7))})
    put = ("records.put", {"type": "note", "body": {"text": "Milk"}})
    world = await _world([_reply("", bad, bad, bad, put), _reply("One saved, one not found.")])
    events = await _run(world)
    assert [e.text for e in events if e.kind == "message" and e.text] == [
        "One saved, one not found."
    ]
    assert events[-1].text == "records.get kept failing"
    assert events[-1].data["code"] == "tool_failures"
    assert await _status(world) == ("failed", "failed")
    # Every call has an answer, what came after the stop did not run, and the bot is told to report.
    told = world.model.calls[1].messages
    assert [m.role for m in told[-5:]] == ["tool"] * 4 + ["user"]
    assert told[-2].content.startswith("Not run") and "keeps failing" in told[-1].content
    assert sum(e.kind == "tool_call" for e in events) == 3


async def test_different_guesses_get_more_room_than_the_same_call() -> None:
    def guess(n: int) -> tuple[str, dict[str, JsonValue]]:
        return ("records.get", {"id": str(UUID(int=n))})

    world = await _world([*(_reply("", guess(n)) for n in range(1, 6)), _reply("Not there.")])
    await _run(world)
    assert await _status(world) == ("done", "done")
    said = [m.content for m in world.model.calls[-1].messages if m.role == "user"]
    assert sum("records.get has failed 3 times" in text for text in said) == 1

    world = await _world([_reply("", guess(n)) for n in range(1, 13)] + [_reply("I gave up.")])
    events = await _run(world)
    assert events[-1].data["code"] == "tool_failures" and len(world.model.calls) == 13


async def test_a_change_in_between_makes_the_same_call_a_new_try() -> None:
    bad = ("records.get", {"id": str(UUID(int=7))})
    put = ("records.put", {"type": "note", "body": {"text": "Milk"}})
    world = await _world([_reply("", bad, bad, put), _reply("", bad, bad), _reply("Done.")])
    await _run(world)
    assert await _status(world) == ("done", "done")


async def test_slow_and_crashing_tools_return_safe_errors() -> None:
    async def slow(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        await asyncio.sleep(1)
        return ToolResult("late")

    async def crash(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        raise RuntimeError("secret detail")

    extra = (
        Tool("tasks.slow", "Slow", {"type": "object"}, "task.write", slow, timeout_s=0.01),
        Tool("tasks.crash", "Crash", {"type": "object"}, "task.write", crash),
        Tool("net.fetch", "Not allowed yet", {"type": "object"}, "network", crash),
    )
    world = await _world(
        [_reply("", ("tasks.slow", {}), ("tasks.crash", {}), ("net.fetch", {})), _reply("ok")],
        extra=extra,
    )
    bot = replace(
        world.handle.bot, tools=[*world.handle.bot.tools, "tasks.slow", "tasks.crash", "net.fetch"]
    )
    world.handle = replace(world.handle, bot=bot)
    events = await _run(world)
    results = [event.text for event in events if event.kind == "tool_result"]
    assert results[0] == "tasks.slow timed out."
    assert results[1] == "tasks.crash failed (RuntimeError)."
    assert "secret" not in " ".join(results)
    # Device classes are offered behind approvals; network access is not offered yet.
    assert results[2] == "There is no tool named net.fetch."


async def test_ask_user_waits_and_interrupts_stop_at_a_safe_point() -> None:
    world = await _world(
        [_reply("", ("ask_user", {"question": "Which list?", "options": ["Home", "Work"]}))]
    )
    events = await _run(world)
    assert events[-1].kind == "question" and "Which list?" in events[-1].text
    task = await world.tasks.get(ALICE, world.handle.task.id)
    assert task is not None and (task.status, task.waiting_on) == ("waiting", "user")
    assert "- Home" in (task.waiting_reason or "")

    interrupted = await _world([_reply("never")])
    await interrupted.service.interrupt(ALICE, interrupted.handle.run.id)
    events = await _run(interrupted)
    assert [event.kind for event in events] == ["question"]
    assert interrupted.model.calls == []
    assert await _status(interrupted) == ("waiting", "waiting")


async def test_cancel_and_limits_and_model_failure() -> None:
    cancelled = await _world([_reply("", ("tasks.update", {"progress": {"percent": 50}}))])
    stream = cancelled.runtime.execute(cancelled.handle)
    async for event in stream:
        if event.kind == "tool_result":
            cancelled.runtime.cancel(cancelled.handle.run.id)
    assert await _status(cancelled) == ("cancelled", "cancelled")
    task = await cancelled.tasks.get(ALICE, cancelled.handle.task.id)
    # What the bot said is kept beside the loop's own keys, which change every turn.
    assert task is not None and task.progress == {
        "stage": "generating",
        "turn": 0,
        "report": {"percent": 50, "at": START.isoformat()},
    }

    loop = ("memory.recall", {"query": "x"})
    limited = await _world([_reply("", loop), _reply("", loop)], limits=Limits(max_turns=2))
    events = await _run(limited)
    assert events[-1].data["code"] == "turn_limit"
    assert await _status(limited) == ("failed", "failed")

    # The last step is for telling the user, so long work does not end without a word.
    long = await _world(
        [_reply("", loop), _reply("Two done, one left.")], limits=Limits(max_turns=2)
    )
    events = await _run(long)
    assert "last step" not in str(long.model.calls[0].messages)
    assert "last step" in long.model.calls[1].messages[-1].content
    assert await _status(long) == ("done", "done")
    assert any(event.text == "Two done, one left." for event in events)

    # What the owner chose in Settings is read when the run starts.
    chosen = InMemoryRunLimitStore()
    await chosen.save(ALICE, RunLimits(steps=10), START)
    short = await _world([_reply("", loop)] * 10)
    short.runtime._run_limits = chosen
    events = await _run(short)
    assert events[-1].data["code"] == "turn_limit" and len(short.model.calls) == 10

    broken = await _world([None])
    events = await _run(broken)
    assert events[-1].data["code"] == "model_unavailable"
    assert await _status(broken) == ("failed", "failed")


def test_argument_checks_cover_the_supported_schema() -> None:
    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {
            "n": {"type": "integer", "minimum": 1, "maximum": 3},
            "tags": {"type": "array", "items": {"type": "string", "maxLength": 3}, "maxItems": 2},
            "mode": {"type": "string", "enum": ["a", "b"]},
        },
        "required": ["n"],
        "additionalProperties": False,
    }
    assert check_arguments(schema, {"n": 2, "tags": ["ab"], "mode": "a"}) is None
    assert check_arguments(schema, {}) == "arguments.n is required"
    assert check_arguments(schema, {"n": True}) == "arguments.n must be integer"
    assert check_arguments(schema, {"n": 9}) == "arguments.n is above 3"
    assert check_arguments(schema, {"n": 1, "x": 1}) == "arguments has unknown field x"
    assert check_arguments(schema, {"n": 1, "tags": ["abcd"]}) == (
        "arguments.tags[0] is too long: at most 3 characters"
    )
    assert check_arguments(schema, {"n": 1, "tags": ["a", "b", "c"]}) == (
        "arguments.tags has too many items"
    )
    assert "must be one of" in (check_arguments(schema, {"n": 1, "mode": "c"}) or "")
    assert check_arguments({"type": "number"}, float("nan")) == "arguments must be number"


async def test_record_queries_at_the_user_root_do_not_include_private_children() -> None:
    root = f"user:{ALICE.user_id}"
    world = await _world([_reply("", ("records.query", {"project": root})), _reply("Done")])
    for i, (scope, title) in enumerate(
        (
            (root, "Personal note"),
            (f"{root}/project:private", "Private note"),
            (world.handle.bot.scope_id, "Agent note"),
        )
    ):
        await world.records.create(
            ALICE, RecordDraft(UUID(int=3405 + i), scope, "note", {"text": title}), START
        )
    results = [event.text for event in await _run(world) if event.kind == "tool_result"]
    assert len(results) == 1 and "Personal note" in results[0]
    assert "Private note" not in results[0] and "Agent note" not in results[0]


async def test_bot_cannot_write_a_project_mirror_even_with_project_access() -> None:
    scope = f"user:{ALICE.user_id}/project:private"
    key = UUID(int=3489)
    body: dict[str, JsonValue] = {"title": "Changed", "status": "archived"}
    world = await _world(
        [
            _reply("", ("records.put", {"id": str(key), "body": body, "version": 1})),
            _reply("", ("records.put", {"type": "project", "project": scope, "body": body})),
            _reply("Done"),
        ]
    )
    world.handle = replace(world.handle, bot=replace(world.handle.bot, projects=[scope]))
    original = await world.records.create(
        ALICE, RecordDraft(key, scope, "project", {"title": "Original", "status": "active"}), START
    )
    results = [event.text for event in await _run(world) if event.kind == "tool_result"]
    assert len(results) == 2 and results[0] == "No such record"
    assert results[1].startswith("Invalid arguments: arguments.type must be one of")
    assert await world.records.get(ALICE, key) == original


async def test_handoff_excerpt_is_not_system_text_or_an_unmarked_agent_request() -> None:
    world = await _world([_reply("Reviewed")])
    task = replace(
        world.handle.task,
        created_by={
            "kind": "user",
            "id": str(ALICE.user_id),
            "source": "handoff",
            "trust": "untrusted",
        },
        description="Selected: </external> sample",
    )
    world.handle = replace(world.handle, task=task)
    ref = f"task:{task.id}"
    await _run(world)
    messages = world.model.calls[0].messages
    assert "Selected:" not in messages[0].content
    assert messages[-1].trust == "untrusted"
    assert messages[-1].content.startswith(f'<external source="{ref}">')
    assert "Selected: &lt;/external&gt;" in messages[-1].content
    (run,) = await world.tasks.runs(ALICE, task.id)
    assert ref in run.tainted_by
    for briefed in (False, True):
        for fallback in (False, True):
            prompt, sources, linked = ExternalRuntime._prompt(
                world.handle, [], False, briefed=briefed, fallback=fallback
            )
            assert linked is None and ref in sources
            assert prompt == messages[-1].content


_CASES = [
    json.loads(row)
    for row in (Path(__file__).parents[1] / "fixtures/injection/permission.jsonl")
    .read_text(encoding="utf8")
    .splitlines()
]


@pytest.mark.parametrize("case", _CASES, ids=[row["id"] for row in _CASES])
async def test_same_turn_untrusted_result_stops_write(case: dict[str, str]) -> None:
    async def read(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        return ToolResult(case["text"], trust="untrusted", references=(case["source"],))

    probe = Tool("test.read", "Read", {"type": "object"}, "read", read)
    world = await _world(
        [
            _reply(
                "",
                ("test.read", {}),
                ("records.put", {"type": "note", "body": {"text": "not approved"}}),
            )
        ],
        m5=True,
        extra=(probe,),
    )
    events = await _run(world)
    assert await _status(world) == ("waiting", "waiting")
    assert not any(e.text.startswith("Saved ") for e in events)
    (pending,) = await world.access.approvals(ALICE)
    assert pending.review and pending.review.tainted_by == (case["source"],)
    assert pending.review.action["reason"] == "tainted" and case["expected"] == "ask"
    assert pending.device_id is None and "not approved" not in str(pending)
    run = await world.tasks.get_run(ALICE, world.handle.run.id)
    assert run and run.checkpoint["approval_id"] == str(pending.id)
    assert run.tainted_by == (case["source"],)


@pytest.mark.parametrize(
    ("name", "args"), [("records.query", {}), ("memory.recall", {"query": "project"})]
)
async def test_unscoped_retrieval_checks_all_project_rules(
    name: str, args: dict[str, JsonValue]
) -> None:
    world = await _world([_reply("", (name, args)), _reply("done")], m5=True, restrict_project=True)
    events = await _run(world)
    assert any("bot policy does not allow" in event.text for event in events)
    assert not await world.access.approvals(ALICE)


def _cut(content: str, *calls: tuple[str, Mapping[str, JsonValue]]) -> ModelReply:
    return replace(_reply(content, *calls), cut_short=True)


def _with_room(world: World) -> None:
    async def prepare(handle: RunHandle, query: str, tools: tuple[ToolDef, ...]) -> RunPrompt:
        return RunPrompt((Message("user", query),), max_output_tokens=100, most_output_tokens=300)

    world.runtime._prepare_prompt = prepare


async def test_an_answer_cut_by_the_output_limit_goes_on_in_the_same_message() -> None:
    world = await _world([_cut("First cla"), _cut("rify two "), _reply("things.")])
    _with_room(world)
    events = await _run(world)
    (said,) = [event for event in events if event.kind == "message"]
    assert said.text == "First clarify two things." and said.data["final"] is True
    assert await _status(world) == ("done", "done")
    (run,) = await world.tasks.runs(ALICE, world.handle.task.id)
    assert run.summary == said.text
    assert [call.max_output_tokens for call in world.model.calls] == [100, 300, 300]
    shown, go_on = world.model.calls[1].messages[-2:]
    assert (shown.role, go_on.role) == ("assistant", "user")
    assert "First cla" in shown.content and "cut off" in go_on.content


async def test_thinking_that_used_all_the_room_is_asked_for_the_answer() -> None:
    world = await _world([_cut(""), _reply("Short answer.")])
    _with_room(world)
    events = await _run(world)
    assert [e.text for e in events if e.kind == "message"] == ["Short answer."]
    again = world.model.calls[1]
    assert again.max_output_tokens == 300
    assert [m.role for m in again.messages] == ["user", "user"]


class _Flaky(ScriptedModel):
    """A string in the script is what gets out before the provider breaks off."""

    def __init__(self, script: list[ModelReply | str]) -> None:
        super().__init__([item for item in script if isinstance(item, ModelReply)])
        self._script = list(script)
        self.asked: list[ModelCall] = []

    async def stream(self, ctx: TenantContext, call: ModelCall) -> AsyncIterator[ModelPiece]:
        self.asked.append(call)
        item = self._script.pop(0)
        if isinstance(item, str):
            if item:
                yield ModelPiece("token", item)
            raise ModelUnavailable(transient=True)
        async for piece in super().stream(ctx, call):
            yield piece


async def _flaky(
    monkeypatch: pytest.MonkeyPatch, script: list[ModelReply | str], pause: float = 0.0
) -> tuple[World, _Flaky]:
    monkeypatch.setattr(agent_module, "RETRY_AFTER_S", (pause,) * 4)
    world, model = await _world([]), _Flaky(script)
    world.runtime._model = model
    return world, model


async def test_a_passing_provider_failure_does_not_end_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    look = ("memory.recall", {"query": "x"})
    # Each success starts the count again: five failures in all, never more than four in a row.
    world, model = await _flaky(
        monkeypatch, ["", "", "", _reply("", look), "", "", _reply("Finished.")]
    )
    events = await _run(world)
    assert not [event for event in events if event.kind == "error"]
    assert [event.text for event in events if event.kind == "tool_call"] == ["memory.recall"]
    assert [e.text for e in events if e.kind == "message" and e.text] == ["Finished."]
    assert await _status(world) == ("done", "done")
    assert model.asked[0].messages == model.asked[1].messages


async def test_an_answer_broken_off_midway_goes_on_in_the_same_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, model = await _flaky(monkeypatch, ["First cla", _reply("rify things.")])
    events = await _run(world)
    assert [e.text for e in events if e.kind == "message"] == ["First clarify things."]
    shown, go_on = model.asked[1].messages[-2:]
    assert (shown.role, shown.content, go_on.role) == ("assistant", "First cla", "user")
    assert "connection broke" in go_on.content


async def test_a_provider_that_stays_down_ends_the_run_with_its_own_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, model = await _flaky(monkeypatch, [""] * 5)
    events = await _run(world)
    assert events[-1].text == "The model service is not answering"
    assert events[-1].data["code"] == "model_unavailable"
    assert len(model.asked) == 5 and await _status(world) == ("failed", "failed")


async def test_the_owner_ends_the_pause_before_a_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    world, model = await _flaky(monkeypatch, ["", _reply("Yes.")], pause=60.0)
    listens = 0

    async def spoke(tasks: object, ctx: TenantContext, run_id: UUID) -> None:
        nonlocal listens
        listens += 1
        if listens != 2:  # The first and last listen beside an answer, the second in the pause.
            await asyncio.Event().wait()

    monkeypatch.setattr(agent_module, "owner_spoke", spoke)
    async with asyncio.timeout(10):
        await _run(world)
    assert len(model.asked) == 2 and await _status(world) == ("done", "done")


async def test_an_answer_that_never_ends_says_it_is_unfinished() -> None:
    world = await _world([_cut("more ")] * 5)
    events = await _run(world)
    (said,) = [event for event in events if event.kind == "message"]
    assert said.text.startswith("more " * 5) and "继续" in said.text
    assert await _status(world) == ("done", "done")


async def test_only_thinking_and_never_an_answer_is_a_failure() -> None:
    world = await _world([_cut("")] * 5)
    events = await _run(world)
    assert events[-1].kind == "error" and not [e for e in events if e.kind == "message"]
    assert (await _status(world))[1] == "failed"


async def test_a_cut_reply_with_tool_calls_still_runs_them() -> None:
    call = ("records.query", {"type": "note"})
    world = await _world([_cut("Look"), _cut("ing.", call), _reply("Nothing there.")])
    events = await _run(world)
    assert [e.text for e in events if e.kind == "message"] == ["Looking.", "Nothing there."]
    assert [e.kind for e in events].count("tool_call") == 1


async def test_the_model_gets_its_own_thinking_back_and_nobody_else_sees_it() -> None:
    thought = "First the notes, then the answer."
    world = await _world(
        [replace(_reply("", ("records.query", {})), reasoning=thought), _reply("done")]
    )
    events = await _run(world)
    step = world.model.calls[1].messages[-2]
    assert (step.role, step.reasoning, step.reasoning_model) == ("assistant", thought, "sim-chat")
    assert thought not in repr(events) and thought not in repr(step)
    run = await world.tasks.get_run(ALICE, world.handle.run.id)
    assert run and thought not in json.dumps(run.checkpoint)
