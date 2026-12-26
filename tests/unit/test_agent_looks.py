"""A local agent uses the owner's other devices under the same rules as a built-in bot (0011 §4.2)."""

import asyncio
import base64
import json
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pydantic import JsonValue
from test_agent_tool_calls import ALICE, BOB, BOT, LAPTOP, START, _world

from mantle.runtime import agent_tools
from mantle.runtime.agent_questions import AgentQuestions
from mantle.runtime.agent_tools import AgentToolCalls
from mantle.runtime.devices import DeviceView, InvokeOutcome, build_device_tools
from mantle.runtime.long_results import AGENT_MORE, LongResults
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import Tool, ToolResult
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.device_access_protocol import FolderGrant
from mantle.substrate.tasks_protocol import Run

SERVER, SPARE = UUID(int=5121), UUID(int=5122)
CODE = "def train(epochs):\n    return epochs\n" * 600


class Bridge:
    def __init__(self) -> None:
        self.more: set[str] = set()
        self.calls: list[tuple[UUID, str, str]] = []
        self.online = True
        self.goes_on = False
        self.exit = 0
        self.args: dict[str, JsonValue] = {}

    async def devices(self, ctx: object) -> list[DeviceView]:
        if ctx != ALICE:
            return []
        names = {LAPTOP: "Laptop", SERVER: "GPU server", SPARE: "Spare"}
        can = frozenset({"invoke.v1", "acp", *self.more})
        return [DeviceView(k, v, self.online, can) for k, v in names.items()]

    async def invoke(
        self, ctx: object, device: UUID, op: str, args: Mapping[str, JsonValue], **_: Any
    ) -> InvokeOutcome:
        self.calls.append((device, op, str(args.get("path") or args.get("cwd"))))
        self.args = dict(args)
        if op == "shell.exec" and self.goes_on:
            so_far = {"duration_s": 120, "stdout_tail": "epoch 3", "stderr_tail": ""}
            return InvokeOutcome(True, {"background": True, "id": args["job_id"], **so_far})
        if op == "shell.exec":
            return InvokeOutcome(
                True,
                {"exit_code": self.exit, "duration_s": 1, "stdout_tail": CODE, "stderr_tail": ""},
            )
        if op == "files.write":
            return InvokeOutcome(True, {"path": args["path"]})
        if op == "agent.run":
            return InvokeOutcome(True, {"text": "Reviewed.", "stop_reason": "end_turn"})
        if op == "files.list":
            return InvokeOutcome(True, {"entries": [{"kind": "file", "size": 9, "name": "a.py"}]})
        data = base64.b64encode(CODE.encode()).decode()
        return InvokeOutcome(True, {"data": data, "eof": True, "offset": 0})


class Look:
    """One running agent session on the laptop, with the real device tools and policy."""

    calls: AgentToolCalls
    run: Run

    def __init__(self) -> None:
        self.bridge, self.questions = Bridge(), AgentQuestions()
        self.access = InMemoryDeviceAccessStore(lambda ctx, _: ctx == ALICE)
        self.reader = AsyncMock(return_value='{"facts":[]}')
        self.events: asyncio.Queue[Any] = asyncio.Queue()

    async def start(self) -> "Look":
        self.calls, _, run_id, self.tasks = await _world(
            self.reader, self.access, questions=self.questions
        )
        bots, clock, numbers = self.calls._bots, self.calls._clock, iter(range(7000, 7999))
        ids = lambda: UUID(int=next(numbers))  # noqa: E731
        engine = PermissionEngine(bots, bots._events, clock)  # type: ignore[attr-defined]
        gate = ToolPermissions(engine, self.access, clock, ids, 600)
        self.calls._permissions = gate
        registry = self.calls._registry
        for tool in build_device_tools(
            bridge=self.bridge,  # type: ignore[arg-type]
            access=self.access,
            clock=clock,
            ids=ids,
            permissions=gate,
        ):
            registry._tools[tool.name] = tool
        await self.update()
        run = await self.tasks.get_run(ALICE, run_id)
        assert run
        self.run = run
        self.questions.open(ALICE, run, self.events)
        return self

    async def update(self, **changes: Any) -> None:
        if changes:
            await self.calls._bots.update(ALICE, BOT, BotChanges(**changes), None, START)

    async def __call__(self, tool: str, ctx: Any = ALICE, **args: JsonValue) -> Any:
        return await self.calls.call(ctx, LAPTOP, self.run.id, 0, "mantle." + tool, args)

    async def grant(self, root: str) -> None:
        await self.access.grant(
            ALICE,
            FolderGrant(UUID(int=6100), SERVER, root, "files.read", None, None, START),
        )

    async def names(self) -> set[str]:
        found = await self("tools")
        return {tool["name"] for tool in json.loads(found.content)}


@pytest.fixture
async def look() -> Look:
    return await Look().start()


async def test_an_allowed_folder_is_read_word_for_word_and_marked_external(look: Look) -> None:
    await look.grant("/work")
    listed = await look("devices.list")
    assert listed.ok and str(SERVER) in listed.content
    folder = await look("device.ls", device="GPU server", path="/work")
    assert folder.ok and "a.py" in folder.content
    file = await look("device.read", device=str(SERVER), path="/work/a.py")
    assert file.ok and CODE in file.content and file.content.startswith("<external")
    look.reader.assert_not_awaited()
    assert look.bridge.calls == [
        (SERVER, "files.list", "/work"),
        (SERVER, "files.read", "/work/a.py"),
    ]


async def test_another_folder_waits_for_the_owner_and_opens_once(look: Look) -> None:
    await look.grant("/work")
    asked = {"device": str(SERVER), "path": "/etc/app.conf"}
    waiting = await look("device.read", **asked)
    assert waiting.ok and "Waiting for the owner" in waiting.content
    assert look.bridge.calls == [] and "train" not in waiting.content
    (review,) = await look.access.approvals(ALICE)
    assert (review.op, review.device_id, review.path) == ("files.read", SERVER, "/etc/app.conf")
    await look.access.decide(ALICE, review.id, True, False, UUID(int=6101), START)

    look.questions.close(ALICE, look.run, look.events)
    run = await _resumable(look)
    told = await look.calls.resume(ALICE, LAPTOP, run, review.id)
    assert told.ok and "Call device.read again" in told.content and "train" not in told.content
    assert look.bridge.calls == []  # Nothing read before the agent asks for it.

    look.questions.open(ALICE, look.run, look.events)
    other = await look("device.read", **{**asked, "path": "/etc/passwd"})
    assert "Waiting for the owner" in other.content and look.bridge.calls == []
    look.questions.close(ALICE, look.run, look.events)
    look.questions.open(ALICE, look.run, look.events)
    assert CODE in (await look("device.read", **asked)).content
    again = await look("device.read", **asked)
    assert "Waiting for the owner" in again.content and len(look.bridge.calls) == 1


async def _resumable(look: Look) -> Run:
    bot = await look.calls._bots.get(ALICE, BOT)
    assert bot
    await look.tasks.checkpoint(ALICE, look.run.id, {"acp_active_version": bot.version}, None)
    run = await look.tasks.get_run(ALICE, look.run.id)
    assert run
    return run


async def _approved(look: Look, tool: str, **args: JsonValue) -> Any:
    """Ask for the call, let the owner allow it once and resume, as the runtime does."""
    waiting = await look(tool, **args)
    assert waiting.ok and "Waiting for the owner" in waiting.content
    assert look.bridge.calls == []
    (review,) = await look.access.approvals(ALICE)
    assert review.device_id == SERVER
    await look.access.decide(ALICE, review.id, True, False, UUID(int=6101), START)
    look.questions.close(ALICE, look.run, look.events)
    run = await _resumable(look)
    told = await look.calls.resume(ALICE, LAPTOP, run, review.id)
    again = await look.calls.resume(ALICE, LAPTOP, run, review.id)
    assert not again.ok and len(look.bridge.calls) == 1  # One approval, one operation.
    return told


async def test_the_catalog_matches_a_built_in_bot_with_the_same_settings(look: Look) -> None:
    names = await look.names()
    for tool in ("write", "run", "agent", "copy", "ls", "read"):
        assert "mantle.device." + tool in names
    # The short names stay as they were: only the older tools have one.
    assert (
        "device.run" not in names
        and not (
            await look.calls.call(
                ALICE, LAPTOP, look.run.id, 0, "device.run", {"device": str(SERVER)}
            )
        ).ok
    )


async def test_a_file_is_written_once_after_the_owner_agrees(look: Look) -> None:
    await look.access.grant(
        ALICE, FolderGrant(UUID(int=6102), SERVER, "/work", "files.write", None, None, START)
    )
    args = {"device": str(SERVER), "path": "/work/a.py", "content": "secret = 1"}
    told = await _approved(look, "device.write", **args)
    assert told.ok and "Do not repeat" in told.content and "Wrote 10 bytes" in told.note
    assert "secret" not in told.content + told.note
    assert base64.b64decode(str(look.bridge.args["data"])) == b"secret = 1"
    assert [f["path"] for f in told.files] == ["/work/a.py"]


@pytest.mark.parametrize("code", [0, 1])
async def test_a_command_hands_its_output_over_without_saving_it(look: Look, code: int) -> None:
    look.bridge.exit = code
    asked = {"device": str(SERVER), "command": "pytest -q", "cwd": "/work"}
    too_long = await look("device.run", **asked, timeout_s=3600)
    assert not too_long.ok and "above 420" in too_long.error
    told = await _approved(look, "device.run", **asked)
    assert look.bridge.args["timeout_s"] == 420
    assert told.ok and "exit " + str(code) in told.note and told.note.startswith("<external")
    assert "def train" in told.note and "def train" not in told.content
    assert ("completed" in told.content) == (code == 0)


async def test_an_agent_starts_another_one_only_on_another_device(look: Look) -> None:
    asked = {"agent": "codex", "cwd": "/work", "prompt": "Review a.py"}
    for device in (str(LAPTOP), "Laptop", "GPU server", str(SERVER).upper() + " "):
        refused = await look("device.agent", device=device, **asked)
        assert not refused.ok and "another device" in refused.error
    told = await _approved(look, "device.agent", device=str(SERVER), **asked)
    assert told.ok and "Reviewed." in told.note
    # The one it started is on another device, where this run's tools do not answer.
    for tool in ("mantle.tools", "mantle.device.agent", "mantle.device.run"):
        assert not (await look.calls.call(ALICE, SERVER, look.run.id, 0, tool, asked)).ok


async def test_changes_follow_the_switches_the_policy_and_the_live_session(look: Look) -> None:
    asked = {"device": str(SERVER), "path": "/work/a.py", "content": "x"}
    assert not (await look("device.write", BOB, **asked)).ok
    rule = {"class": "files.write", "decision": "deny"}
    await look.update(permission_mode={"preset": "custom", "rules": [rule]})
    assert "does not allow" in (await look("device.write", **asked)).error
    bot = await look.calls._bots.get(ALICE, BOT)
    assert bot
    await look.update(
        permission_mode={"preset": "ask_for_risky", "rules": []},
        tools=(*bot.tools, "-device.write"),
    )
    assert "mantle.device.write" not in await look.names()
    assert not (await look("device.write", **asked)).ok
    look.questions.close(ALICE, look.run, look.events)
    run = await look("device.run", device=str(SERVER), command="ls", cwd="/work")
    assert not run.ok and run.error == "No active agent session"
    assert look.bridge.calls == [] and await look.access.approvals(ALICE) == []


async def test_reads_outside_the_bots_reach_are_refused(look: Look) -> None:
    await look.grant("/")
    asked = {"device": str(SERVER), "path": "/work/a.py"}
    assert not (await look("device.read", BOB, **asked)).ok
    assert not (await look("device.read", device=str(UUID(int=1)), path="/work/a.py")).ok
    look.bridge.online = False
    assert "offline" in (await look("device.read", **asked)).error
    look.bridge.online = True
    look.questions.close(ALICE, look.run, look.events)
    assert not (await look("device.read", **asked)).ok
    assert look.bridge.calls == []


async def test_a_switched_off_tool_and_a_denied_read_stay_closed(look: Look) -> None:
    await look.grant("/")
    asked = {"device": str(SERVER), "path": "/work/a.py"}
    rule = {"class": "read", "device": str(SERVER), "decision": "deny"}
    await look.update(permission_mode={"preset": "custom", "rules": [rule]})
    assert "does not allow" in (await look("device.read", **asked)).error
    bot = await look.calls._bots.get(ALICE, BOT)
    assert bot
    await look.update(tools=(*bot.tools, "-device.read"))
    assert not {"device.read", "mantle.device.read"} & await look.names()
    assert not (await look("device.read", **asked)).ok
    assert look.bridge.calls == []


async def test_a_bot_limited_to_some_devices_reads_only_those(look: Look) -> None:
    await look.grant("/")
    await look.update(home_device=LAPTOP, allowed_devices=(LAPTOP, SPARE))
    await _resumable(look)
    refused = await look("device.read", device=str(SERVER), path="/work/a.py")
    assert not refused.ok and look.bridge.calls == []


@pytest.fixture
async def held(look: Look, monkeypatch: pytest.MonkeyPatch) -> Look:
    """The agent's turn holds on for the owner."""
    monkeypatch.setattr(agent_tools, "APPROVAL_POLL_S", 0.001)
    look.calls._approval_wait = 5.0
    return look


async def _asked(look: Look, tool: str, **args: JsonValue) -> tuple[asyncio.Task[Any], Any]:
    waiting = asyncio.create_task(look(tool, **args))
    async with asyncio.timeout(3):
        card = await look.events.get()
    assert card.kind == "question" and card.data["live"] is True and not waiting.done()
    (review,) = await look.access.approvals(ALICE)
    assert card.data["approval_id"] == str(review.id) and look.bridge.calls == []
    return waiting, review


WRITE: dict[str, JsonValue] = {"device": str(SERVER), "path": "/work/a.py", "content": "x = 1"}


async def test_a_quick_answer_lets_the_agent_go_on_in_the_same_turn(held: Look) -> None:
    waiting, review = await _asked(held, "device.write", **WRITE)
    busy = await held("device.run", device=str(SERVER), command="ls", cwd="/work")
    assert not busy.ok  # One call at a time, also while it waits.
    await held.access.decide(ALICE, review.id, True, False, UUID(int=6101), START)
    done = await waiting
    assert done.ok and "Wrote 5 bytes" in done.content
    assert held.bridge.calls == [(SERVER, "files.write", "/work/a.py")]
    assert held.questions.active(ALICE, held.run)  # The turn was never paused.
    # The approval covered one write. The next one asks again.
    waiting, _ = await _asked_again(held, **WRITE)
    waiting.cancel()


async def _asked_again(look: Look, **args: JsonValue) -> tuple[asyncio.Task[Any], Any]:
    look.bridge.calls.clear()
    files = await look.events.get()
    assert files.data["files"][0]["path"] == "/work/a.py"
    return await _asked(look, "device.write", **args)


async def test_a_refusal_goes_back_to_the_agent_and_is_not_asked_twice(held: Look) -> None:
    waiting, review = await _asked(held, "device.write", **WRITE)
    await held.access.decide(ALICE, review.id, False, False, UUID(int=6101), START)
    told = await waiting
    assert not told.ok and "did not allow" in told.error
    assert "did not allow" in (await held("device.write", **WRITE)).error
    assert held.events.empty() and held.bridge.calls == []
    assert held.questions.active(ALICE, held.run)


async def test_a_late_answer_pauses_the_turn_and_resumes_it_as_before(held: Look) -> None:
    held.calls._approval_wait = 0.02
    waiting, review = await _asked(held, "device.write", **WRITE)
    told = await waiting
    assert told.ok and "This turn is paused" in told.content
    paused = held.events.get_nowait()
    assert paused.approval_id == review.id and held.bridge.calls == []
    await held.access.decide(ALICE, review.id, True, False, UUID(int=6101), START)
    held.questions.close(ALICE, held.run, held.events)
    result = await held.calls.resume(ALICE, LAPTOP, await _resumable(held), review.id)
    assert result.ok and held.bridge.calls == [(SERVER, "files.write", "/work/a.py")]


@pytest.mark.parametrize("change", ["closed", "bot"])
async def test_an_answer_counts_only_while_the_session_lives(held: Look, change: str) -> None:
    waiting, review = await _asked(held, "device.write", **WRITE)
    if change == "closed":
        held.questions.close(ALICE, held.run, held.events)
    else:
        await held.update(name="Renamed")
    told = await waiting
    assert not told.ok and "no longer running" in told.error
    await held.access.decide(ALICE, review.id, True, False, UUID(int=6101), START)
    assert held.bridge.calls == []


async def test_starting_another_agent_always_pauses(held: Look) -> None:
    told = await held("device.agent", device=str(SERVER), agent="codex", cwd="/work", prompt="Go")
    assert told.ok and "This turn is paused" in told.content
    assert held.events.get_nowait().approval_id and held.events.empty()


async def _admin(look: Look, decision: str | None) -> None:
    rules: list[JsonValue] = (
        [{"class": "device.admin", "device": str(SERVER), "decision": decision}] if decision else []
    )
    await look.update(permission_mode={"preset": "full_trust", "rules": rules})
    look.access._bots = look.calls._bots  # type: ignore[assignment]


async def test_administrator_rights_are_used_only_where_the_owner_gave_them(look: Look) -> None:
    asked: dict[str, JsonValue] = {"device": str(SERVER), "command": "rm /var/x", "cwd": "/"}
    look.bridge.more = {"admin.v1"}
    await _admin(look, "deny")
    refused = await look("device.run", **asked, admin=True)
    assert not refused.ok and "管理员权限" in refused.error and look.bridge.calls == []
    assert "administrator: not allowed" in (await look("devices.list")).content
    # Everything else stays with full trust, and says nothing about rights.
    assert (await look("device.run", **asked)).ok and "admin" not in look.bridge.args


async def test_an_undecided_right_is_asked_for_once_in_a_task(look: Look) -> None:
    """Like a phone: the question comes up where it is needed, and no is no until the task ends."""
    asked: dict[str, JsonValue] = {"device": str(SERVER), "command": "rm /var/x", "cwd": "/"}
    look.bridge.more = {"admin.v1"}
    await _admin(look, None)
    assert "and the owner is asked" in (await look("devices.list")).content
    waiting = await look("device.run", **asked, admin=True)
    assert "Waiting for the owner" in waiting.content and look.bridge.calls == []
    (review,) = await look.access.approvals(ALICE)
    assert review.review and review.review.elevate == "device.admin"
    await look.access.decide(ALICE, review.id, False, False, UUID(int=6102), START)
    look.questions.close(ALICE, look.run, look.events)
    look.questions.open(ALICE, look.run, look.events)
    again = await look("device.run", **{**asked, "command": "rm /var/y"}, admin=True)
    assert not again.ok and "did not allow it" in again.error
    assert await look.access.approvals(ALICE) == [] and look.bridge.calls == []
    assert (await look("device.run", **asked)).ok


@pytest.mark.parametrize(
    ("found", "told"),
    [
        ({"own": False, "stored": True, "problem": None}, "is on there"),
        ({"own": False, "stored": False, "problem": None}, "Waiting for the owner"),
        ({"own": False, "stored": True, "problem": "refused"}, "Waiting for the owner"),
        ({"own": False, "stored": True, "problem": "missing"}, "not installed"),
        ({"own": False, "stored": True, "problem": "unreachable"}, "cannot reach"),
        ({"own": True, "stored": False, "problem": "refused"}, "set by hand"),
        (None, "did not answer"),
    ],
)
async def test_the_sdk_is_asked_for_only_when_a_yes_would_help(
    look: Look, monkeypatch: pytest.MonkeyPatch, found: dict[str, JsonValue] | None, told: str
) -> None:
    asked = await look("device.sdk", device=str(SERVER))
    assert not asked.ok and "must be updated" in asked.error
    look.bridge.more = {"client.sdk.v1"}

    async def invoke(ctx: object, device: UUID, op: str, args: object, **_: Any) -> InvokeOutcome:
        assert (device, op, args) == (SERVER, "client.sdk", {})
        return InvokeOutcome(found is not None, found)

    monkeypatch.setattr(look.bridge, "invoke", invoke)
    answer = await look("device.sdk", device=str(SERVER))
    assert told in (answer.content if answer.ok else answer.error)
    pending = await look.access.approvals(ALICE)
    assert len(pending) == ("Waiting" in told)
    if pending:
        assert pending[0].review and pending[0].review.elevate == "client.sdk"
        assert "May Coder use the experiment SDK on GPU server?" == pending[0].review.summary


async def test_an_allowed_command_runs_as_administrator_without_a_question(look: Look) -> None:
    asked: dict[str, JsonValue] = {"device": str(SERVER), "command": "rm /var/x", "cwd": "/"}
    await _admin(look, "allow")
    old = await look("device.run", **asked, admin=True)
    assert not old.ok and "must be updated" in old.error
    look.bridge.more = {"admin.v1"}
    assert "administrator: allowed" in (await look("devices.list")).content
    assert "exit 0" in (await look("device.run", **asked, admin=True)).content
    assert look.bridge.args["admin"] is True and await look.access.approvals(ALICE) == []


async def test_administrator_rights_can_need_a_yes_each_time(look: Look) -> None:
    look.bridge.more = {"admin.v1"}
    await _admin(look, "ask")
    asked: dict[str, JsonValue] = {"device": str(SERVER), "command": "rm /var/x", "cwd": "/"}
    waiting = await look("device.run", **asked, admin=True)
    assert "Waiting for the owner" in waiting.content and look.bridge.calls == []
    (review,) = await look.access.approvals(ALICE)
    assert review.review and "run as administrator `rm /var/x`" in review.review.summary


REPORT = "".join(f"line {n}: recall {n / 7:.3f}\n" for n in range(900))


async def test_an_agent_reads_on_in_what_was_too_long(look: Look) -> None:
    assert "mantle.result.more" not in await look.names()
    assert not (await look("result.more", id="r1", offset=0)).ok
    long = LongResults("rabc-", AGENT_MORE)
    look.questions.open(ALICE, look.run, look.events, long)
    assert "mantle.result.more" in await look.names()
    chats = look.calls._conversations = AsyncMock()
    chats.get_message.return_value = SimpleNamespace(status="complete")
    shown = long.give(REPORT, (f"message:{UUID(int=9)}",))
    assert 'mantle.result.more {"id":"rabc-1"' in shown and "line 0:" in shown
    offset = int(shown.partition('"offset":')[2].partition("}")[0])
    part = await look("result.more", id="rabc-1", offset=offset)
    assert (
        part.ok and part.content.startswith("<external") and REPORT[offset:][:2000] in part.content
    )
    assert not (await look("result.more", id="rabc-1", offset=0, ctx=BOB)).ok
    assert not (await look("result.more", id="other", offset=0)).ok
    for gone in (None, SimpleNamespace(status="redacted")):
        chats.get_message.return_value = gone
        refused = await look("result.more", id="rabc-1", offset=offset)
        assert not refused.ok and "line" not in str(refused.error)
    look.questions.close(ALICE, look.run, look.events)
    assert not (await look("result.more", id="rabc-1", offset=offset)).ok


async def test_long_records_reach_an_agent_as_they_are(look: Look) -> None:
    async def read(call: object, args: object) -> ToolResult:
        return ToolResult(REPORT, trust="untrusted", references=("task:1",))

    tool = Tool("bots.list", "Long", {"type": "object"}, "read", read)
    look.calls._registry._tools["bots.list"] = tool
    look.reader.side_effect = lambda ctx, text, refs, question: text
    look.questions.open(ALICE, look.run, look.events, LongResults("r1-", AGENT_MORE))
    found = await look("bots.list")
    assert found.ok, found
    assert "line 0:" in found.content and "line 899:" in found.content
    assert "mantle.result.more" in found.content and len(found.content) < 8_000
