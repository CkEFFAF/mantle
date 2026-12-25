"""A scripted device never gets a general tool session, even with an active duty lease."""

import json
from dataclasses import replace
from datetime import timedelta
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastapi import FastAPI
from mantle_protocol import CallResultPayload

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.gateway import duty_acp
from mantle.learning.duties import DUTIES, validate_output
from mantle.runtime.protocol import DeviceOffline
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.database import Database
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.device_access_protocol import FolderGrant
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.duties_protocol import OPINION, DutyConflict, DutyTask
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.learning_protocol import InvalidLearning
from sim.duty_agent import DutyAgent

OWNER, DEVICE, BOT, CHAPTER, BOOK, NODE, SECTION, SOURCE, GRANT = (
    UUID(int=i) for i in range(1, 10)
)
ME = TenantContext(OWNER)
TARGET: JsonObject = {"chapter_id": str(CHAPTER)}
PARAGRAPH: JsonObject = {
    "t": "p",
    "s": [
        {
            "sid": "s_ab",
            "text": "Compare neighbors.",
            "cite": {"kind": "source", "source_id": str(SOURCE), "quote": "adjacent pairs"},
        }
    ],
}
SNAPSHOT: JsonObject = {
    **TARGET,
    "chapter_idx": 0,
    "book_id": str(BOOK),
    "idx": 0,
    "nodes": [
        {"id": str(NODE), "label": "sort", "known_state": "none"},
        {"id": str(UUID(int=10)), "label": "comparison", "known_state": "confirmed"},
        {"id": str(UUID(int=11)), "label": "unknown", "known_state": "inferred"},
    ],
    "links": [
        {"id": "one", "src": str(NODE), "text": "test", "dst": str(UUID(int=10)), "verified": True},
        {
            "id": "two",
            "src": str(NODE),
            "text": "test",
            "dst": str(UUID(int=10)),
            "verified": False,
        },
        {
            "id": "three",
            "src": str(NODE),
            "text": "test",
            "dst": str(UUID(int=11)),
            "verified": True,
        },
    ],
    "sources": [{"id": str(SOURCE), "text": "Compare adjacent pairs."}],
}
RESULTS: dict[str, JsonObject] = {
    "learning.outline": {
        **TARGET,
        "parts": [{"kind": "pre", "heading": "Sorting", "labels": ["sort"]}],
    },
    "learning.write": {**TARGET, "title": "Adjacent pairs", "idx": 0, "blocks": [PARAGRAPH]},
    "learning.check": {
        "section_id": str(SECTION),
        "issues": [
            {
                "sid": "s_ab",
                "kind": "other",
                "quote": "neighbors",
                "why": "Ambiguous",
                "suggestion": "adjacent pairs",
            }
        ],
    },
    "learning.questions": {
        "book_id": str(BOOK),
        "chapter_idx": 0,
        "type": "single",
        "body": {"q": "Pick", "options": ["A", "B"]},
        "answer": {"index": 0},
    },
}


class Scenario:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = FastAPI()
        self.clock = FakeClock()
        self.db = Mock(spec=Database)
        self.tasks = InMemoryDutyStore({OWNER: {BOT}})
        self.access = InMemoryDeviceAccessStore(lambda ctx, key: ctx == ME and key in {BOT, DEVICE})
        self.bot = Bot(
            BOT,
            "writer",
            "Writer",
            "blue",
            "writer",
            "",
            f"user:{OWNER}",
            [],
            [],
            [],
            {
                "preset": "custom",
                "rules": [{"class": "agent.elevate", "decision": "allow", "device": str(DEVICE)}],
            },
            {},
            {},
            [],
            1,
            "normal",
            "active",
            1,
            self.clock.now(),
            self.clock.now(),
            runtime={"kind": "acp", "device_id": str(DEVICE), "agent": "codex", "cwd": "/course"},
        )
        ids = iter(range(100, 200))
        self.app.state.device_ids = lambda: UUID(int=next(ids))
        monkeypatch.setattr(duty_acp, "PostgresDutyStore", lambda db: self.tasks)
        monkeypatch.setattr(duty_acp, "PostgresDeviceAccessStore", lambda db, clock: self.access)
        monkeypatch.setattr(duty_acp, "PostgresEventLog", lambda db, clock: InMemoryEventLog(clock))
        monkeypatch.setattr(
            duty_acp,
            "PostgresBotStore",
            lambda db, events: Mock(get=AsyncMock(side_effect=lambda ctx, key: self.bot)),
        )

    async def grant(self) -> None:
        await self.access.grant(
            ME, FolderGrant(GRANT, DEVICE, "/course", "agent", BOT, None, self.clock.now())
        )

    async def create(self, name: str = "learning.outline") -> DutyTask:
        target: JsonObject = {"section_id": str(SECTION)} if name == "learning.check" else TARGET
        if name == "learning.visual":
            target = {"space_id": str(BOOK)}
        await self.tasks.assign(ME, name, BOT, self.clock.now())
        task = DutyTask(
            self.app.state.device_ids(),
            BOT,
            name,
            target,
            {**SNAPSHOT, **target, "blocks": [PARAGRAPH]},
            self.clock.now(),
        )
        await self.tasks.create(ME, task)
        return await self.tasks.claim(ME, task.id, self.app.state.device_ids(), self.clock.now())

    async def run(self, task: DutyTask) -> JsonObject:
        return await duty_acp.run_acp(
            self.app, self.db, self.clock, ME, self.bot, task, "duty prompt"
        )


async def test_outline_section_review_questions_share_validation_and_only_stage_authorized_drafts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = Scenario(monkeypatch)
    await s.grant()

    async def script(run: UUID, epoch: int) -> JsonObject:
        async def call(
            tool: str,
            args: JsonObject,
            owner: UUID = OWNER,
            device: UUID = DEVICE,
            number: int = epoch,
        ) -> CallResultPayload:
            result = await duty_acp.dispatch_duty_call(
                s.app, owner, device, run, number, tool, args
            )
            assert result is not None
            return result

        catalog = await call("mantle.tools", {})
        assert catalog.ok
        assert {t["name"] for t in json.loads(catalog.content)} == {
            "mantle." + name for name in DUTIES[task.duty].tools
        }
        assert not (await call("mantle.tools", {}, owner=DEVICE)).ok
        assert not (await call("mantle.tools", {}, device=OWNER)).ok
        assert not (await call("mantle.tools", {}, number=epoch + 1)).ok
        assert not (await call("mantle.records.put", {})).ok
        assert not (await call("agent.permission", {})).ok
        assert not (await call("mantle.learning.chapter", {"chapter_id": str(SECTION)})).ok
        assert (await call("mantle.learning.chapter", TARGET)).ok
        if "learning.graph" in DUTIES[task.duty].tools:
            assert not (await call("mantle.learning.graph", {"space_id": str(DEVICE)})).ok
            assert (await call("mantle.learning.graph", {})).ok
            known = await call("mantle.learning.explain_from_known", {"concept": "sort"})
            assert [row["link"]["id"] for row in json.loads(known.content)] == ["one"]
            unavailable = await call(
                "mantle.learning.explain_from_known", {"concept": "sort", "space_id": str(DEVICE)}
            )
            assert not unavailable.ok and "comparison" not in unavailable.content
        draft = RESULTS[task.duty]
        writer = {
            "learning.write": "mantle.learning.section.write",
            "learning.questions": "mantle.learning.question.write",
        }.get(task.duty)
        if writer:
            key = "chapter_id" if task.duty == "learning.write" else "book_id"
            assert not (await call(writer, {**draft, key: str(DEVICE)})).ok
            assert (await call(writer, draft)).ok
            assert not (await call(writer, draft)).ok
            return {}
        return draft

    device = DutyAgent(script)
    s.app.state.device_links = device
    for name, expected in RESULTS.items():
        task = await s.create(name)
        result = await s.run(task)
        assert result == expected
        validate_output(name, task.subject, task.input, result)
        assert (
            await duty_acp.dispatch_duty_call(
                s.app, OWNER, DEVICE, device.runs[-1], task.attempt, "mantle.tools", {}
            )
            is None
        )
        assert (await s.tasks.get(ME, task.id)).output is None
    assert len(set(device.runs)) == 4


async def test_no_grant_invalid_policy_or_missing_duty_agent_never_launches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = Scenario(monkeypatch)
    task = await s.create()
    device = DutyAgent(AsyncMock())
    s.app.state.device_links = device
    with pytest.raises(PermissionError):
        await s.run(task)
    await s.grant()
    for policy in ("ask_every_time", "ask_for_risky"):
        s.bot = replace(s.bot, permission_mode={"preset": policy})
        with pytest.raises(PermissionError):
            await s.run(task)
    for features in (frozenset(), device.features - {"duty.v1"}, device.features - {"call.v1"}):
        device.features = features
        with pytest.raises(DeviceOffline):
            await s.run(task)
    assert not device.runs


@pytest.mark.parametrize("revoke", ["lease", "grant", "bot"])
async def test_revocation_blocks_live_calls_and_discards_result(
    monkeypatch: pytest.MonkeyPatch, revoke: str
) -> None:
    s = Scenario(monkeypatch)
    task = await s.create()
    await s.grant()

    async def script(run: UUID, epoch: int) -> JsonObject:
        if revoke == "lease":
            s.clock.advance(timedelta(days=1))
        elif revoke == "grant":
            await s.access.revoke(ME, GRANT)
        else:
            s.bot = replace(s.bot, version=2)
        response = await duty_acp.dispatch_duty_call(
            s.app, OWNER, DEVICE, run, epoch, "mantle.tools", {}
        )
        assert response and not response.ok and response.content == ""
        return RESULTS["learning.outline"]

    s.app.state.device_links = DutyAgent(script)
    with pytest.raises((PermissionError, DutyConflict)):
        await s.run(task)
    assert not s.app.state.duty_turns


def _illustration(*, bad: bool = False) -> JsonObject:
    return {
        "space_id": str(BOOK),
        "title": "Example",
        "key": "example",
        "kind": "flow",
        "spec": {
            "story": {
                "idea": "One box",
                "example": "A box",
                "beats": [{"who": "Box", "does": "lights up", "change": "It is marked"}],
            },
            "components": [{"type": "box", "id": "box"}],
            "steps": [{"say": "Start", "hi": ["hidden-target" if bad else "box"]}],
        },
        "explanation": {
            "what": "Box",
            "legend": [["q", "Q"]],
            "steps": ["Start"],
            "myths": ["A", "B"],
            "remember": "One",
            "quiz": {"q": "Count?", "a": "1"},
        },
    }


async def test_visual_mcp_submit_rechecks_and_only_stages_corrected_candidate(monkeypatch):
    s = Scenario(monkeypatch)
    await s.grant()
    task = await s.create("learning.visual")

    async def script(run: UUID, epoch: int) -> JsonObject:
        async def submit(args: JsonObject) -> CallResultPayload:
            result = await duty_acp.dispatch_duty_call(
                s.app, OWNER, DEVICE, run, epoch, "mantle.learning.visual.write", args
            )
            assert result is not None
            return result

        catalog = await duty_acp.dispatch_duty_call(
            s.app, OWNER, DEVICE, run, epoch, "mantle.tools", {}
        )
        assert catalog and "mantle.learning.visual.write" in catalog.content
        assert not (await submit({**_illustration(), "space_id": str(SOURCE)})).ok
        failed = await submit(_illustration(bad=True))
        assert not failed.ok and failed.error and "hidden-target" not in failed.error
        told = json.loads(failed.error)
        assert "missing_id" in {i["code"] for i in told["issues"]}
        # What it could have pointed to, and which part of a malformed draft is wrong.
        assert told["ids"] == ["box"]
        shapeless = {**_illustration(), "spec": {"components": [{"type": "box"}], "steps": []}}
        refused = await submit(shapeless)
        assert not refused.ok and refused.error and "steps" in refused.error
        assert (await submit(_illustration())).ok
        assert not (await submit(_illustration())).ok
        return {"override": "forbidden"}

    s.app.state.device_links = DutyAgent(script)
    assert await s.run(task) == _illustration()
    assert not s.app.state.duty_turns


async def test_a_diagram_that_is_hard_to_read_is_handed_back_once(monkeypatch):
    s = Scenario(monkeypatch)
    await s.grant()
    task = await s.create("learning.visual")
    crowded = _illustration()
    label: JsonObject = {"type": "label", "id": "a", "text": "same place", "at": [40, 40]}
    cast(JsonObject, crowded["spec"])["components"] = [label, {**label, "id": "box"}]

    async def script(run: UUID, epoch: int) -> JsonObject:
        replies = []
        for _ in range(2):
            result = await duty_acp.dispatch_duty_call(
                s.app, OWNER, DEVICE, run, epoch, "mantle.learning.visual.write", crowded
            )
            assert result is not None and result.ok
            replies.append(result.content)
        assert "overlap" in {i["code"] for i in json.loads(replies[0])["advice"]}
        assert "Draft received" in replies[1]
        return {}

    s.app.state.device_links = DutyAgent(script)
    assert await s.run(task) == crowded


async def test_changed_diagrams_are_handed_back_twice_at_most(monkeypatch):
    s = Scenario(monkeypatch)
    await s.grant()
    task = await s.create("learning.visual")

    async def script(run: UUID, epoch: int) -> JsonObject:
        taken = []
        for title in ("One", "Two", "Three"):
            draft = {**_illustration(), "title": title}
            cast(JsonObject, draft["spec"]).pop("story")
            result = await duty_acp.dispatch_duty_call(
                s.app, OWNER, DEVICE, run, epoch, "mantle.learning.visual.write", draft
            )
            assert result is not None and result.ok
            taken.append("Draft received" in result.content)
        assert taken == [False, False, True]
        return {}

    s.app.state.device_links = DutyAgent(script)
    assert (await s.run(task))["title"] == "Three"


@pytest.mark.parametrize("revoked", [True, False])
async def test_visual_submit_fences_late_results_and_never_falls_back_to_text(monkeypatch, revoked):
    s = Scenario(monkeypatch)
    await s.grant()
    task = await s.create("learning.visual")
    checks = 0

    async def inspect(*args):
        nonlocal checks
        checks += 1
        if revoked:
            await s.access.revoke(ME, GRANT)
        else:
            raise duty_acp.CheckerUnavailable

    monkeypatch.setattr(duty_acp, "check_frames", inspect)

    async def script(run: UUID, epoch: int) -> JsonObject:
        for _ in range(4):
            result = await duty_acp.dispatch_duty_call(
                s.app, OWNER, DEVICE, run, epoch, "mantle.learning.visual.write", _illustration()
            )
            assert result is not None and not result.ok and not result.content
        return _illustration()

    s.app.state.device_links = DutyAgent(script)
    with pytest.raises(PermissionError if revoked else ValueError):
        await s.run(task)
    assert checks == (1 if revoked else 4)
    assert not s.app.state.duty_turns


async def test_a_council_seat_runs_when_the_owner_named_the_bot_unless_it_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0018 §4: starting a council answers "may this agent run?". It never overrules a refusal."""
    s = Scenario(monkeypatch)
    await s.grant()
    lease = s.app.state.device_ids()
    task = DutyTask(
        s.app.state.device_ids(),
        BOT,
        OPINION,
        {"project": f"user:{OWNER}/project:lab"},
        {"content": "Compare neighbors."},
        s.clock.now(),
    )
    s.tasks._save(ME, task)
    task = await s.tasks.claim(ME, task.id, lease, s.clock.now())
    opinion = {"quote": "neighbors", "problem": "p", "suggestion": "s", "importance": 2}

    async def script(run: UUID, epoch: int) -> JsonObject:
        listed = await duty_acp.dispatch_duty_call(
            s.app, OWNER, DEVICE, run, epoch, "mantle.tools", {}
        )
        assert listed is not None and json.loads(listed.content) == []  # Reading only.
        return {"opinions": [opinion]}

    device = DutyAgent(script)
    s.app.state.device_links = device
    rule = {"class": "agent.elevate", "decision": "deny", "device": str(DEVICE)}
    s.bot = replace(s.bot, permission_mode={"preset": "custom", "rules": [rule]})
    with pytest.raises(PermissionError):
        await s.run(task)
    assert not device.runs
    s.bot = replace(s.bot, permission_mode={"preset": "ask_for_risky"})
    assert await s.run(task) == {"opinions": [opinion]}


async def test_a_plan_searches_the_web_alone_and_is_told_what_is_wrong(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = Scenario(monkeypatch)
    # The owner started it by hand, so "ask" is answered. A refusal is not.
    s.bot = replace(
        s.bot,
        permission_mode={"preset": "ask_every_time"},
        home_device=DEVICE,
        runtime={**s.bot.runtime, "fallback": "native", "model": "opus"},
    )
    await s.grant()
    target: JsonObject = {"space_id": str(BOOK)}
    snapshot: JsonObject = {**target, "sources": [], "nodes": [], "links": []}
    task = replace(await s.create("learning.visual"), duty="learning.plan", input=snapshot)
    s.tasks._tasks[task.id] = (OWNER, task)
    await s.tasks.assign(ME, "learning.plan", BOT, s.clock.now())
    seen: list[JsonObject] = []

    class Learning:
        def __init__(self, *_: object) -> None:
            pass

        async def resolve_plan(self, ctx: object, data: object, draft: JsonObject) -> JsonObject:
            seen.append(draft)
            if len(seen) == 1:
                raise InvalidLearning("sources.0.url")
            return draft

    monkeypatch.setattr(duty_acp, "LearningDuties", Learning)

    async def script(run: UUID, epoch: int) -> JsonObject:
        async def call(tool: str, args: JsonObject) -> CallResultPayload:
            result = await duty_acp.dispatch_duty_call(s.app, OWNER, DEVICE, run, epoch, tool, args)
            assert result is not None
            return result

        names = {t["name"] for t in json.loads((await call("mantle.tools", {})).content)}
        assert names == {
            "mantle.learning.graph",
            "mantle.paper.search",
            "mantle.paper.read",
            "mantle.learning.plan.submit",
        }
        assert not (await call("mantle.learning.plan.submit", {})).ok
        refused = await call("mantle.learning.plan.submit", {"draft": {"n": 1}})
        assert "sources.0.url" in refused.content
        assert "已收下" in (await call("mantle.learning.plan.submit", {"draft": {"n": 2}})).content
        assert not (await call("mantle.learning.plan.submit", {"draft": {"n": 3}})).ok
        return {}

    device = DutyAgent(script)
    s.app.state.device_links = device
    # A client that cannot keep the agent away from its files is never asked, nor replaced.
    with pytest.raises(DeviceOffline):
        await s.run(task)
    assert not device.runs
    device.features = device.features | {duty_acp.WEB_FEATURE}
    assert await s.run(task) == {"n": 2}
    assert device.args[-1]["web"] is True and device.args[-1]["model"] == "opus"
    s.bot = replace(
        s.bot,
        permission_mode={
            "preset": "custom",
            "rules": [{"class": "agent.elevate", "decision": "deny"}],
        },
    )
    with pytest.raises(PermissionError):
        await s.run(task)
    assert len(device.runs) == 1


async def test_writing_searches_when_its_device_can_and_goes_on_when_it_cannot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = Scenario(monkeypatch)
    await s.grant()
    page: JsonObject = {
        "key": "w1",
        "title": "Docs",
        "url": "https://example.org/sort",
        "excerpt": "Swap adjacent pairs.",
    }
    cited = json.loads(json.dumps(PARAGRAPH).replace(str(SOURCE), "w1"))
    draft: JsonObject = {**RESULTS["learning.write"], "blocks": [cited], "found": [page]}
    names: list[set[str]] = []

    async def search(run: UUID, epoch: int) -> JsonObject:
        async def call(tool: str, args: JsonObject) -> CallResultPayload:
            result = await duty_acp.dispatch_duty_call(s.app, OWNER, DEVICE, run, epoch, tool, args)
            assert result is not None
            return result

        names.append({t["name"] for t in json.loads((await call("mantle.tools", {})).content)})
        if "mantle.learning.section.submit" not in names[-1]:
            return draft
        submit = "mantle.learning.section.submit"
        wrong = {**draft, "found": [{**page, "url": "file:///etc/passwd"}]}
        assert "没有收下" in (await call(submit, {"draft": wrong})).content
        assert "已收下" in (await call(submit, {"draft": draft})).content
        return {}

    device = DutyAgent(search)
    device.features = device.features | {duty_acp.WEB_FEATURE}
    s.app.state.device_links = device
    task = await s.create("learning.write")
    online: JsonObject = {**task.input, "web": True}
    # Not offered in this space, so neither the web nor what it would have brought.
    with pytest.raises(ValueError):
        await s.run(task)
    assert "web" not in device.args[-1] and "上网" not in str(device.args[-1]["prompt"])

    task = replace(task, input=online)
    s.tasks._tasks[task.id] = (OWNER, task)
    assert await s.run(task) == draft
    assert device.args[-1]["web"] is True and "上网" in str(device.args[-1]["prompt"])
    assert "mantle.paper.read" in names[-1] and "mantle.learning.section.write" not in names[-1]

    # An older client writes from the given materials and cannot name a page.
    device.features = device.features - {duty_acp.WEB_FEATURE}
    with pytest.raises(ValueError):
        await s.run(task)
    device.script = AsyncMock(return_value=RESULTS["learning.write"])
    assert await s.run(task) == RESULTS["learning.write"]
    assert "web" not in device.args[-1]
    # Unlike a plan, nobody started this by hand: "ask" is still a no.
    s.bot = replace(s.bot, permission_mode={"preset": "ask_for_risky"})
    with pytest.raises(PermissionError):
        await s.run(task)


async def test_other_duties_never_reach_the_web(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Scenario(monkeypatch)
    await s.grant()
    task = await s.create()
    device = DutyAgent(AsyncMock(return_value=RESULTS["learning.outline"]))
    device.features = device.features | {duty_acp.WEB_FEATURE}
    s.app.state.device_links = device
    await s.run(task)
    assert "web" not in device.args[-1]
