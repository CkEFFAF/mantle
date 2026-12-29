"""The weekly report: what is picked, what the bots may write, and who writes it (0027)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from test_group_chat import CODER, ME, PARTNER, RUNNER
from test_research_automation import HUB
from test_research_automation import Lab as Rooms
from test_research_automation import lab as lab
from test_teamwork import room as room

from mantle.core.tenancy import TenantContext
from mantle.research.automation import writers
from mantle.research.boards import Boards
from mantle.research.weekly import Weeklies, due, short, strange_numbers
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.research_boards_fakes import InMemoryBoardStore
from mantle.substrate.research_findings_protocol import Baseline, Finding
from mantle.substrate.research_records_fakes import InMemoryExpRecordStore
from mantle.substrate.research_records_protocol import ExpRecord
from mantle.substrate.research_weekly_fakes import InMemoryWeeklyStore
from mantle.substrate.research_weekly_protocol import (
    InvalidWeekly,
    WeekDocument,
    WeekFinding,
    WeekMaterial,
    WeekRun,
)
from tests.unit.test_research_services import Lab as Archive

MAIN, TAIL, OBJ = "val/mRecall_at_50_triplet", "val/tail_Acc_at_1", "val/Recall_at_1_obj"
DAY = timedelta(days=1)


class Desk:
    """A project with two baselines and four experiments: one leads, one is best in one metric,
    one gained nothing but led to a finding, one brought nothing."""

    def __init__(self, scope: str = HUB, lab: Any = None, me: TenantContext = ME) -> None:
        self.scope, self.me = scope, me
        self.lab = lab = lab or Archive()
        self.store = InMemoryWeeklyStore()
        self.records = InMemoryExpRecordStore(lab.archive.store, {scope})
        self.boards = Boards(
            InMemoryBoardStore(), lab.archive, lab.run_store, lab.finding_store, lab.experiments,
            lab.next_id, lab.clock,
        )  # fmt: skip
        self.weeklies = Weeklies(self.store, self.records, self.boards, lab.clock, lab.next_id)
        self.now = lab.clock.now()

    async def fill(self) -> "Desk":
        now, runs = self.now, []
        table = {
            "lead": (72.0, 41.0, 60.0),
            "edge": (61.0, 47.5, 58.0),
            "clue": (60.0, 40.0, 55.0),
            "none": (59.0, 39.0, 54.0),
        }
        for n, (name, values) in enumerate(table.items(), 1):
            run = UUID(int=0xA00 + n)
            await self.lab.experiments.create(self.me, ExperimentDraft(run, "hub", name), now)
            runs.append(
                WeekRun(
                    run, UUID(int=0xB00 + n), f"enc/{name}", f"方法 {name}", "物体识别是上限",
                    "把编码器换成局部的", "物体更准，所以三元组更准", "finished", "finished",
                    now - DAY, now - DAY / 2,
                )
            )  # fmt: skip
            self.store.metrics[run] = {
                key: {40: value - 5, 46: value, 50: value - 1}
                for key, value in zip((MAIN, TAIL, OBJ), values, strict=True)
            }
        finding = Finding(
            UUID(int=0xC1), self.scope, "F-07", "problem", "物体猜错拖住三元组", "占 60.5%。"
        )
        await self.lab.finding_store.save_finding(self.me, finding, now)
        self.store.materials[self.me.user_id, self.scope] = WeekMaterial(
            tuple(runs),
            (
                WeekFinding(
                    finding.id, "F-07", "problem", finding.title, "open", (UUID(int=0xB03),)
                ),
            ),
            (WeekDocument(UUID(int=0xD1), "论文", now),),
            2,
            5,
        )
        spec: dict[str, Any] = {
            "primary": MAIN,
            "metrics": [
                {"key": MAIN, "tier": "main"},
                {"key": TAIL, "tier": "target"},
                {"key": OBJ, "tier": "guard"},
            ],
            "baselines": ["B-01"],
        }
        await self.records.save(self.me, ExpRecord(self.scope, "project", None, spec=spec), now)
        base = Baseline(
            UUID(int=0xF1), self.scope, "B-01", "OCRL", "reported", "作者权重", "val",
            metrics={"mRecall@50 triplet": 61.2, "tail_Acc@1": 40.5}, citation="论文",
        )  # fmt: skip
        await self.lab.finding_store.save_baseline(self.me, base, now)
        return self


def entry(name: str, role: str, **more: Any) -> dict[str, Any]:
    return {
        "ref": f"enc/{name}", "role": role, "title": "局部编码器", "why": "物体猜错拖住三元组",
        "design": "把物体编码器换成局部的", "result": "物体更准带来提升，还只有一个种子",
        "metrics": [MAIN], **more,
    }  # fmt: skip


FIGURE = {
    "ref": "enc/lead",
    "caption": "局部编码器放在哪里",
    "nodes": [
        {"id": "pts", "label": "点云", "kind": "input"},
        {"id": "enc", "label": "局部编码器", "kind": "new"},
        {"id": "gnn", "label": "图网络"},
        {"id": "out", "label": "三元组", "kind": "output"},
    ],
    "edges": [
        {"from": "pts", "to": "enc"},
        {"from": "enc", "to": "gnn"},
        {"from": "gnn", "to": "out"},
    ],
}
SUMMARY = {
    "headline": "局部编码器把主指标推过基线",
    "points": [{"text": "物体识别是当前的上限", "ref": "F-07"}],
    "next": [{"text": "换一个种子重复", "why": "只有一个种子"}],
}


@pytest.fixture
async def desk() -> Desk:
    return await Desk().fill()


async def test_only_what_is_worth_reading_is_picked(desk: Desk) -> None:
    issue = await desk.weeklies.draft(ME, HUB, desk.now - 7 * DAY, desk.now)
    data: Any = issue.data
    assert [(p["ref"], p["role"]) for p in data["picks"]] == [
        ("enc/lead", "lead"), ("enc/edge", "edge"), ("enc/clue", "clue"),
    ]  # fmt: skip
    assert [p["ref"] for p in data["others"]] == ["enc/none"] and data["stats"]["experiments"] == 4
    lead = data["picks"][0]
    # Every metric is read at the step where the main one was best.
    assert lead["step"] == 46 and lead["values"][MAIN] == {
        "value": 72.0, "top": True, "delta": 10.8, "level": 4,
    }  # fmt: skip
    assert data["picks"][1]["values"][TAIL]["top"] and not lead["values"][TAIL]["top"]
    assert "delta" not in lead["values"][OBJ]  # The baseline does not say.
    # A repeat on par with its parent, one the record drops, and one lucky evaluation are no progress.
    week = desk.store.materials[ME.user_id, HUB]
    first = week.runs[0]
    more = []
    for n, (name, line) in enumerate(
        (("same", {40: 60, 46: 72, 50: 71}), ("lucky", {0: 99, 40: 62, 50: 63}), ("spike", {30: 50, 40: 90, 50: 50})), 1
    ):  # fmt: skip
        run = replace(
            first, run_id=UUID(int=0xA20 + n), variant_id=UUID(int=0xB20 + n), ref=f"enc/{name}",
            parent_id=first.variant_id if n > 1 else None, change="在 enc/lead 上只换种子",
        )  # fmt: skip
        await desk.lab.experiments.create(ME, ExperimentDraft(run.run_id, "hub", name), desk.now)
        desk.store.metrics[run.run_id] = {MAIN: line}
        more.append(run)
    desk.store.materials[ME.user_id, HUB] = replace(week, runs=(*week.runs, *more))
    again: Any = (await desk.weeklies.draft(ME, HUB, desk.now - 7 * DAY, desk.now)).data
    assert [p["ref"] for p in again["picks"]] == ["enc/lead", "enc/edge", "enc/clue"]
    # Without a word from a bot there is a report already, and it says so.
    view = desk.weeklies.view(issue)
    assert view["state"] == "draft" and view["parts"]["experiments"]["auto"]
    assert view["table"]["rows"][0]["label"] == "OCRL"
    assert r"\textbf{72.00}" in view["table"]["latex"]
    assert "enc/none" not in desk.weeklies.markdown(issue)


async def test_the_bots_write_parts_and_the_summary_ends_it(desk: Desk) -> None:
    write = desk.weeklies.write
    issue = await desk.weeklies.draft(ME, HUB, desk.now - 7 * DAY, desk.now)
    with pytest.raises(InvalidWeekly, match="先写好 experiments、findings"):
        await write(ME, HUB, "summary", SUMMARY, RUNNER)
    items = [entry("lead", "lead"), entry("clue", "clue", next="先解决物体猜错")]
    await write(ME, HUB, "experiments", {"items": items}, RUNNER)
    await write(ME, HUB, "figures", {"items": [FIGURE]}, CODER)
    said = {"items": [{"ref": "F-07", "say": "六成错误来自物体，占 60.5%", "so": "先改编码器"}]}
    await write(ME, HUB, "findings", said, PARTNER)
    await write(ME, HUB, "paper", {"doc": str(UUID(int=0xD1)), "say": "方法一节改写了"}, PARTNER)
    done = await write(ME, HUB, "summary", SUMMARY, PARTNER)
    assert done.id == issue.id and done.done_at is not None
    view = desk.weeklies.view(done)
    assert view["state"] == "done" and view["parts"]["experiments"]["by"] == str(RUNNER)
    assert [r["ref"] for r in view["table"]["rows"]] == [None, "enc/lead", "enc/clue"]
    text = desk.weeklies.markdown(done)
    for words in ("局部编码器把主指标推过基线", "72.00（+10.80）", "F-07", "换一个种子重复"):
        assert words in text
    # New numbers do not throw the texts away.
    again = await desk.weeklies.draft(ME, HUB, desk.now - 7 * DAY, desk.now)
    assert again.id == issue.id and again.parts == done.parts


@pytest.mark.parametrize(
    ("part", "content", "said"),
    [
        ("experiments", {"items": [entry("gone", "clue", next="再试")]}, "不是这周跑完的"),
        ("experiments", {"items": [entry("edge", "lead"), entry("edge", "edge")]}, "只写一次"),
        ("experiments", {"items": [entry("clue", "lead")]}, "不能写成 lead"),
        ("experiments", {"items": [entry("clue", "edge")]}, "没有哪一项是项目最好"),
        ("experiments", {"items": [entry("clue", "clue")]}, "指出的下一步"),
        ("experiments", {"items": [entry("lead", "lead", metrics=["val/x"])]}, "没有指标"),
        ("experiments", {"items": [entry("lead", "lead", metrics=[])]}, "挑 1 到 6 个"),
        ("experiments", {"items": [entry("lead", "lead", result="主指标到了 88.8，涨了")]}, "88.8"),
        ("experiments", {"items": [entry("lead", "lead", why="长" * 81)]}, "why"),
        ("figures", {"items": [{**FIGURE, "nodes": FIGURE["nodes"][:3]}]}, "对不上节点"),
        ("figures", {"items": [{**FIGURE, "edges": [*FIGURE["edges"], {"from": "gnn", "to": "enc"}]}]}, "有环"),
        ("figures", {"items": [{**FIGURE, "nodes": [{**n, "kind": "module"} for n in FIGURE["nodes"]]}]}, "新加"),
        ("figures", {"items": [{**FIGURE, "edges": FIGURE["edges"][:2]}]}, "没连上"),
        ("findings", {"items": [{"ref": "F-99", "say": "没有这一条发现"}]}, "F-99"),
        ("paper", {"doc": str(UUID(int=1)), "say": "改了方法一节"}, "不是这周改过的"),
        ("other", {}, "part"),
    ],
)  # fmt: skip
async def test_what_is_sent_back(desk: Desk, part: str, content: Any, said: str) -> None:
    await desk.weeklies.draft(ME, HUB, desk.now - 7 * DAY, desk.now)
    with pytest.raises(InvalidWeekly, match=said):
        await desk.weeklies.write(ME, HUB, part, content, RUNNER)


async def test_measured_numbers_may_be_quoted(desk: Desk) -> None:
    await desk.weeklies.draft(ME, HUB, desk.now - 7 * DAY, desk.now)
    item = entry("lead", "lead", result="主指标 72.0，比 OCRL 高 10.8；一个种子")
    await desk.weeklies.write(ME, HUB, "experiments", {"items": [item]}, RUNNER)
    brief = desk.weeklies.brief(await desk.weeklies.current(ME, HUB))
    for words in (
        "周报的标准",
        "enc/lead（建议 lead）",
        "【项目最好】",
        "F-07",
        "已写好的部分：experiments",
    ):
        assert words in brief
    # What gained nothing is one line, for a bot that sees a direction in it.
    assert "- enc/none 方法 none" in brief and "enc/none（建议" not in brief
    none = entry("none", "clue", next="换成按表面间隙找邻居")
    await desk.weeklies.write(ME, HUB, "experiments", {"items": [none]}, RUNNER)


def test_small_rules() -> None:
    assert strange_numbers("涨到 72.0，v0.8，mR@50，2508.06546", [71.96], "arXiv 2508.06546") == []
    assert strange_numbers("涨到 72.3", [71.96], "") == ["72.3"]
    assert (
        short(MAIN) == "mR@50 triplet" and short("val/zero-shot_recall_at_50") == "zero-shot R@50"
    )
    # Tuesday 17:00 in Shanghai is 09:00 UTC.
    at = datetime(2026, 12, 29, 9, tzinfo=UTC)
    zone = "Asia/Shanghai"
    assert due(at, zone, 1, 1020) == (at, at - 7 * DAY, at + 7 * DAY)
    assert due(at - timedelta(minutes=1), zone, 1, 1020)[0] == at - 7 * DAY
    assert due(at + 6 * DAY, zone, 1, 1020)[0] == at


async def ready(lab: Rooms) -> tuple[Desk, datetime]:
    """The desk moves into the room; the clock stands right before Tuesday 17:00 UTC."""
    desk = await Desk().fill()
    clock = lab.room.clock
    desk.weeklies.clock, desk.weeklies.ids = clock, lab.room.ids
    lab.service = replace(lab.service, weeklies=desk.weeklies)
    end = due(clock.now(), "UTC", 1, 1020)[2]
    await lab.level(level="high")
    clock.advance(end - clock.now() - timedelta(minutes=1))
    rows = desk.store.materials[ME.user_id, HUB]
    moved = tuple(replace(r, ended_at=clock.now() - DAY) for r in rows.runs)
    desk.store.materials[ME.user_id, HUB] = replace(rows, runs=moved)
    return desk, end


async def test_several_bots_write_it_on_the_set_day_once(lab: Rooms) -> None:
    for bot in (PARTNER, RUNNER, CODER):
        await lab.change(bot, projects=(HUB,))
    desk, end = await ready(lab)
    assert await lab.tick() == 0
    lab.room.clock.advance(timedelta(minutes=2))
    lab.budget = False
    assert await lab.tick() == 0  # Used up for now: tried again, not dropped.
    lab.budget = True
    assert await lab.tick() == 1 and await lab.tick() == 0
    [task] = await lab.made()
    assert task.created_by["team"][0] == str(task.bot_id) and task.scope_id == HUB
    assert set(task.created_by["team"]) == {str(RUNNER), str(CODER)}
    for words in ("research.weekly.write", "experiments", "figures", "核对一遍", "bots.handoff"):
        assert words in task.description
    chat = await lab.room.conversations.get(ME, task.conversation_id or end)  # type: ignore[arg-type]
    assert chat and {RUNNER, CODER} <= set(chat.bot_ids)
    [issue] = await desk.store.issues(ME, HUB)
    assert issue.period_end == end and issue.task_id == task.id
    assert desk.weeklies.state(issue) == "writing"
    assert "不在设备上跑命令" in task.description
    # Stuck for an hour: again by itself, for the same week, and what was written stays. The one
    # that leads does it alone, so nobody else can hold it up; at most twice.
    await desk.weeklies.store.write(ME, issue.id, "paper", {"say": "改了方法"}, lab.now())
    lab.room.clock.advance(timedelta(minutes=61))
    assert desk.weeklies.state(issue) == "stalled"
    assert await lab.tick() == 1 and await lab.tick() == 0
    [again] = await desk.store.issues(ME, HUB)
    assert again.id == issue.id and again.task_id != task.id and "paper" in again.parts
    [alone] = [t for t in await lab.made() if t.id == again.task_id]
    assert alone.bot_id == task.bot_id and "team" not in alone.created_by
    assert alone.conversation_id == task.conversation_id
    assert "bots.handoff" not in alone.description and "核对一遍" not in alone.description
    lab.room.clock.advance(timedelta(minutes=61))
    assert await lab.tick() == 1 and await lab.tick() == 0
    lab.room.clock.advance(timedelta(minutes=61))
    assert await lab.tick() == 0 and len(await lab.made()) == 3
    # The button goes on with it too, until it is finished; then it is about the week so far.
    same, started = await lab.service.write_now(ME, HUB, "UTC")
    assert started and same.id == issue.id
    await desk.weeklies.store.write(ME, issue.id, "summary", SUMMARY, lab.now())
    fresh, _ = await lab.service.write_now(ME, HUB, "UTC")
    assert fresh.id != issue.id and fresh.period_start == end


async def test_each_part_goes_to_the_bot_it_suits(lab: Rooms) -> None:
    some = await lab.room.bots.get(ME, RUNNER)
    assert some is not None
    crew = {
        role: replace(some, id=UUID(int=n), role=f"{role}@1", name=role)
        for n, role in enumerate(("ops", "lab", "coding", "library", "research", "claude"), 1)
    }
    who = writers(list(crew.values()), crew["claude"])
    assert who is not None and who.checker == crew["claude"] and who.lead == crew["research"]
    assert (who.experiments, who.figures, who.findings) == (
        crew["lab"], crew["coding"], crew["library"],
    )  # fmt: skip
    assert crew["ops"] not in who.all and len(who.all) == 5
    alone = writers([crew["claude"]], crew["claude"])
    assert alone is not None and alone.all == [crew["claude"]] and alone.checker is None
    assert writers([], None) is None


async def test_when_no_report_is_written(lab: Rooms) -> None:
    desk, _ = await ready(lab)
    lab.room.clock.advance(timedelta(minutes=2))
    await lab.level(weekly_day=None)
    assert await lab.tick() == 0
    await lab.level(weekly_day=1)
    kept = desk.store.materials.pop((ME.user_id, HUB))
    assert await lab.tick() == 0  # Nothing happened: no bot is woken for it.
    assert [w.outcome for w in lab.store.work.values() if w.kind == "weekly"] == ["empty"]
    desk.store.materials[ME.user_id, HUB] = kept
    # The owner may ask at any time; while the bots write, asking again starts nothing.
    issue, started = await lab.service.write_now(ME, HUB, "UTC")
    assert started and issue.task_id is not None
    assert await lab.service.write_now(ME, HUB, "UTC") == (
        replace(issue, updated_at=lab.now()), True,
    )  # fmt: skip
    assert len(await lab.made()) == 1
