"""Expected before it ran, judged after, and the probes and core code beside it (0025)."""

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import JsonValue
from test_experiment_records import HEAD, SAID, Desk
from test_experiment_records import desk as desk
from test_research_services import ME, SCOPE, Lab

from mantle.gateway.research_reading import story_text
from mantle.research.expectations import judge, verdict
from mantle.research.records import grade, merge_spec
from mantle.research.story import CORE, Story, code_diff, wanted_of
from mantle.runtime.experiment_record import Code, plan_of
from mantle.runtime.tools import ToolError
from mantle.substrate.research_protocol import Variant
from mantle.substrate.research_records_fakes import InMemoryExpRecordStore
from mantle.substrate.research_records_protocol import (
    ExpRecord,
    InvalidExpRecord,
    check_notes,
    check_spec,
)

SDK = Path(__file__).parents[2] / "packages/mantle-sdk/src"
TAIL = "val/tail_at_1"


def _moved(delta: float, usual: float = 1.0) -> dict[str, Any]:
    return grade(delta, 50.0, {}, usual)


# --- the judgement ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("want", "value", "delta", "state"),
    [
        ({"dir": "up"}, 1, 2.5, "met"),
        ({"dir": "up"}, 1, 0.4, "unclear"),  # Within its usual wobble.
        ({"dir": "up"}, 1, -2.5, "missed"),
        ({"dir": "up"}, 1, None, "waiting"),
        ({"dir": "down"}, 1, -2.5, "met"),
        ({"dir": "flat"}, 1, 0.4, "met"),
        ({"dir": "flat"}, 1, 2.5, "missed"),
        ({"dir": "hold"}, 1, 2.5, "met"),
        ({"dir": "hold"}, 1, -2.5, "missed"),
        ({"min": 40}, 41.6, None, "met"),
        ({"min": 40}, 40, None, "met"),
        ({"min": 40}, 38.9, None, "missed"),
        ({"min": 40}, None, None, "waiting"),
        ({"dir": "up", "min": 40}, 38.9, 2.5, "missed"),  # It rose, and is still too low.
        ({"max": 3}, 4, None, "missed"),
    ],
)
def test_an_expectation_is_met_missed_or_not_to_be_seen(
    want: dict[str, Any], value: float | None, delta: float | None, state: str
) -> None:
    assert judge(want, value, None if delta is None else _moved(delta))["state"] == state


def test_the_whole_is_told_in_a_word() -> None:
    def of(*states: str) -> str | None:
        return verdict([{"state": s} for s in states])

    assert (of("met", "met"), of("met", "missed"), of("missed", "unclear")) == (
        "符合预期", "部分符合预期", "不符合预期",
    )  # fmt: skip
    assert of("unclear") == "看不出变化" and of("waiting") is None and of() is None


def test_what_may_be_written() -> None:
    good: dict[str, Any] = {"dir": "up", "role": "main", "min": 40, "against": "B-01", "why": "x"}
    check_notes({"expect": {"a": "up", "b": good}, "decision": {"do": "retest", "why": "单种子"}})
    check_spec({"metrics": [{"key": TAIL, "tier": "target", "min": 40}]})
    for bad in ({"role": "main"}, {**good, "min": float("nan")}, {**good, "min": True},
                {**good, "role": "x"}, {**good, "more": 1}, "sideways"):  # fmt: skip
        with pytest.raises(InvalidExpRecord):
            check_notes({"expect": {"a": bad}})
    with pytest.raises(InvalidExpRecord):
        check_notes({"decision": {"do": "maybe"}})
    for spec in ({"tier": "x"}, {"min": "40"}):
        with pytest.raises(InvalidExpRecord):
            check_spec({"metrics": [{"key": TAIL, **spec}]})


def test_how_a_variant_is_scored_on_the_whole() -> None:
    gate = {"key": TAIL, "min": 40, "label": "tail@1", "add": 8.33, "why": "一个样本",
            "needs": "val/hanging_in_Acc_at_1"}  # fmt: skip
    good: dict[str, Any] = {"order": ["zero-shot", "SGcls"], "mean": 2, "gate": gate}
    check_spec({"score": good})
    check_spec({"score": {"order": ["obj"]}})
    assert merge_spec({"score": good}, {"primary": "x"})["score"] == good
    for bad in ([], {}, {**good, "more": 1}, {**good, "order": []}, {**good, "order": ["a", "A"]},
                {**good, "order": [1]}, {**good, "mean": 0}, {**good, "mean": True},
                {**good, "mean": float("nan")}, {**good, "gate": {"key": TAIL}},
                {**good, "gate": {**gate, "min": "40"}}, {**good, "gate": {**gate, "x": 1}},
                {**good, "gate": {**gate, "add": -1}}, {**good, "gate": {**gate, "add": True}},
                {**good, "gate": {**gate, "add": float("nan")}}, {**good, "gate": {**gate, "why": 1}},
                {**good, "gate": {**gate, "needs": 1}}):  # fmt: skip
        with pytest.raises(InvalidExpRecord):
            check_spec({"score": bad})


def test_the_bounds_of_the_project_hold_for_every_variant() -> None:
    spec = {"metrics": [{"key": TAIL, "tier": "target", "min": 40}, {"key": "val/x"}]}
    (alone,) = wanted_of({}, spec)
    assert (alone["key"], alone["min"], alone["role"], alone["project"]) == (
        TAIL, 40, "target", True,
    )  # fmt: skip
    # Named another way it is the same metric; what the variant says itself wins.
    (own,) = wanted_of({"expect": {"tail@1": {"dir": "up", "min": 42}}}, spec)
    assert own["min"] == 42 and own["dir"] == "up" and "project" not in own


def test_code_is_marked_against_the_version_before() -> None:
    assert code_diff(["a", "b"], None) == [[" ", "a"], [" ", "b"]]
    marks = code_diff(["a", "c", "d"], ["a", "b", "d"])
    assert marks == [[" ", "a"], ["-", "b"], ["+", "c"], [" ", "d"]]


# --- the story of a variant -------------------------------------------------------------------


class Told:
    """A parent and a variant with curves, tables and baselines."""

    def __init__(self) -> None:
        self.lab = Lab()
        self.records = InMemoryExpRecordStore(self.lab.archive.store, {SCOPE})
        self.lines: dict[Any, dict[str, list[tuple[int, float]]]] = {}
        self.latest: dict[Any, Any] = {}
        self.tables: list[Any] = []
        self.baselines: list[Any] = []
        me = self

        class Results:
            async def catalog(self, ctx: Any, scope: str) -> list[dict[str, Any]]:
                return [{"key": k} for k in sorted({t.key for t in me.tables})]

            async def for_runs(self, ctx: Any, scope: str, runs: Any, keys: Any) -> list[Any]:
                return [t for t in me.tables if t.run_id in runs and t.key in keys]

        class Store:
            async def latest_run(self, ctx: Any, scope: str, variant: Any) -> Any:
                return me.latest.get(variant)

        class Findings:
            async def baselines(self, ctx: Any, scope: str) -> list[Any]:
                return me.baselines

        class Experiments:
            async def keys(self, ctx: Any, run: Any) -> list[Any]:
                return [SimpleNamespace(key=k) for k in me.lines.get(run, {})]

        async def curves(ctx: Any, runs: Any, keys: list[str]) -> dict[Any, Any]:
            return {r: {k: v for k, v in me.lines[r].items() if k in keys} for r in runs}

        self.boards: Any = SimpleNamespace(
            archive=self.lab.archive, store=Store(), findings=Findings(),
            experiments=Experiments(), results=Results(), curves=curves,
        )  # fmt: skip

    async def pair(self) -> tuple[Variant, Variant]:
        base = await self.lab.variant()
        mine = await self.lab.archive.derive(ME, base.idea_id, "v2", "New", parent_id=base.id)
        self.latest = {base.id: "r1", mine.id: "r2"}
        return base, mine

    async def say(self, variant: Variant, **notes: Any) -> None:
        await self.records.save(
            ME, ExpRecord(SCOPE, "variant", variant.id, notes=notes), self.lab.clock.now()
        )

    def table(
        self, run: str, key: str, columns: list[str], *rows: list[Any], step: int = 9
    ) -> None:
        payload = {"columns": columns, "rows": list(rows)}
        self.tables.append(SimpleNamespace(run_id=run, key=key, payload=payload, at={"step": step}))


async def test_a_variant_tells_what_was_expected_and_what_came_of_it() -> None:
    told = Told()
    _, mine = await told.pair()
    wobble = [0.0, 0.2, -0.1, 0.1, -0.2, 0.0, 0.2, 0.0, 0.1, 0.0]
    main, flat = "val/mR_at_50", "val/loss"
    told.lines = {
        run: {
            main: [(s, 60 + gain + w) for s, w in enumerate(wobble)],
            TAIL: [(s, 38 + s * 0.1) for s in range(10)],
            flat: [(s, 1 + w / 10 - gain / 10) for s, w in enumerate(wobble)],
        }
        for run, gain in (("r1", 0.0), ("r2", 3.0))
    }
    told.baselines = [SimpleNamespace(code="B-01", metrics={"mR@50": 65.0})]
    spec = {"metrics": [{"key": main}, {"key": TAIL, "tier": "target", "min": 40}], "primary": main}
    await told.records.save(ME, ExpRecord(SCOPE, "project", None, spec), told.lab.clock.now())
    await told.say(
        mine,
        hypothesis="接触能分开站立和靠近",
        expect={
            "mR@50": {"dir": "up", "role": "main"},
            flat: {"dir": "up", "role": "guard"},
            main + "_x": "up",
        },
    )
    columns = ["group", "mean", "n"]
    told.table("r1", "probe/contact/groups", columns, ["touching", 0.5, 9])
    told.table("r2", "probe/contact/groups", columns, ["touching", 0.7, 9], step=5)
    told.table("r2", "probe/contact/groups", columns, ["touching", 0.8, 9])
    kept = ["name", "what", "file", "line", "text"]
    told.table(
        "r1", CORE, kept, ["gate", "", "m.py", 1, "def gate(x):"], ["gate", "", "m.py", 2, " x"]
    )
    told.table(
        "r2", CORE, kept,
        ["gate", "门控", "m.py", 1, "def gate(x):"], ["gate", "门控", "m.py", 2, " x + 1"],
        ["gate", "门控", "m.py", 3, ' password = "hunter2hunter2"'],
    )  # fmt: skip

    story = await Story(told.boards, told.records).of(ME, mine.id)
    rows = {r["key"]: r for r in story["expect"]}
    assert rows["mR@50"]["state"] == "met" and rows["mR@50"]["metric"] == main
    assert rows["mR@50"]["moved"]["delta"] == pytest.approx(3.0)
    assert rows[flat]["state"] == "met" and rows[flat]["moved"]["delta"] < 0  # Less loss is better.
    assert rows[main + "_x"]["state"] == "waiting"
    # Below what the project asks of every variant, read at the best step of the main metric.
    assert rows[TAIL]["state"] == "missed" and rows[TAIL]["value"] == pytest.approx(38.1)
    assert story["step"] == 1 and story["verdict"] == "部分符合预期"
    (probe,) = story["probes"]
    assert (probe["name"], probe["kind"], probe["step"]) == ("contact", "groups", 9)
    assert probe["rows"][0][1] == 0.8 and probe["before"][0][1] == 0.5
    (piece,) = story["core"]
    assert piece["compared"] and ["+", " x + 1"] in piece["lines"] and ["-", " x"] in piece["lines"]
    assert "hunter2" not in json.dumps(story)
    assert story["missing"] == ["analysis", "decision"]
    text = "\n".join(story_text(story))
    assert "[符合] main val/mR_at_50: up" in text and "[不符] target" in text
    assert "probe contact" in text and "still missing" in text

    # Against a baseline, however that one writes the name.
    await told.records.save(
        ME,
        replace(
            (await told.records.get(ME, SCOPE, "variant", mine.id)),  # type: ignore[type-var]
            notes={"expect": {main: {"dir": "up", "against": "B-01"}}},
        ),
        told.lab.clock.now(),
        expected=1,
    )
    (first, *_) = (await Story(told.boards, told.records).of(ME, mine.id))["expect"]
    row = first if first["key"] == main else _[0]
    assert row["moved"]["delta"] == pytest.approx(63.2 - 65) and row["state"] == "missed"


async def test_a_variant_without_a_run_has_a_story_too() -> None:
    told = Told()
    base, mine = await told.pair()
    told.latest = {}
    assert "expect" in (await Story(told.boards, told.records).of(ME, mine.id))["missing"]
    story = await Story(told.boards, told.records).of(ME, base.id)
    assert "expect" not in story["missing"]  # A control is compared with nothing.
    assert story["run_id"] is None and story["expect"] == [] and story["probes"] == []
    assert "nothing was written before it ran" in "\n".join(story_text(story))


# --- starting an experiment -------------------------------------------------------------------

EXPECT: list[JsonValue] = [
    {"metric": "val/mR_50", "role": "main", "dir": "up", "why": "接触能区分站立和靠近"},
    {"metric": TAIL, "role": "target", "min": 40, "why": "尾部不能丢"},
]


async def test_what_is_compared_says_first_what_it_expects(desk: Desk) -> None:
    from test_research_tools import PROJECT, USER

    store = desk.records.records = InMemoryExpRecordStore(desk.lab.archive.store, {PROJECT})
    code = Code("/data/ssg", HEAD, "main")
    await desk.record(plan_of(SAID), code)  # A first variant is compared with nothing.
    child = {**SAID, "variant": "cg", "parent": "lr1e4"}
    with pytest.raises(ToolError, match=r"experiment\.expect"):
        await desk.record(plan_of(child), code)
    made = await desk.record(plan_of({**child, "expect": EXPECT}), code)
    record = await store.get(USER, PROJECT, "variant", made.variant_id)
    assert record is not None and "expect_late" not in record.notes
    assert record.notes["expect"][TAIL] == {"role": "target", "min": 40, "why": "尾部不能丢"}  # type: ignore[index]
    assert record.notes["hypothesis"] == SAID["why"]
    # Once it has run, the prediction stays as it was.
    other: list[JsonValue] = [{**EXPECT[0], "dir": "flat"}]  # type: ignore[dict-item]
    again = await desk.record(plan_of({**child, "expect": other}), code)
    assert any("that one is kept" in note for note in again.notes)
    after = await store.get(USER, PROJECT, "variant", made.variant_id)
    assert after is not None and after.notes == record.notes
    await desk.record(plan_of(child), code)  # Another seed needs no new one.


def test_an_expectation_needs_a_direction_or_a_bound() -> None:
    with pytest.raises(ToolError, match="say dir, min or max"):
        plan_of({**SAID, "expect": [{"metric": "a", "role": "main", "why": "x"}]})


# --- in the training code ---------------------------------------------------------------------

SCRIPT = """
import mantle_sdk as mantle

@mantle.core("doubles the edge")
def edge(x):
    return x * 2

mantle.init(project="toy", required=False)
mantle.log({"acc": 1.0}, step=4)

class Gate:
    def run(self): return 1
mantle.core(Gate(), "gates")

hit = [1, 0, 1, 1]
print(mantle.probe.groups("contact", hit, {"touching": [1, 0, 1, 0], "接触": [0, 1, 0, 1], "none": [0] * 4}))
used, idle = [3, 1, 2, 5, 9, 4, 7, 8], list(range(8))

def evaluate(change):
    x = change(used)
    same = sum(a == b for a, b in zip(x, used)) / len(used)
    return {"mR@50": same, "R@50": 0.5, "err": 1 - same}
drop = mantle.probe.ablate("contact", evaluate, lower=("err",))
assert drop["shuffle"]["mR_50"] > 0 and drop["shuffle"]["R_50"] == 0 and drop["shuffle"]["err"] > 0
pairs = [("left", "right"), ("a", "b")]
print(mantle.probe.confusions("orient", ["left", "left", "right"], ["right", "left", "right"], pairs))
mantle.probe.confusions("orient", ["left", "left"], ["right", "left"])
mantle.probe.measure("orient", {"agreement": 0.9, "bad": float("nan")})
mantle.finish()
"""


def _script(tmp_path: Path, python: str, **env: str) -> tuple[str, list[dict[str, Any]]]:
    (tmp_path / "t.py").write_text(SCRIPT)
    file = tmp_path / "run.jsonl"
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("MANTLE_", "PYTHON"))}
    done = subprocess.run(
        [python, "t.py"], cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False,
        env={**clean, "PYTHONPATH": str(SDK), "PYTHONIOENCODING": "utf-8", **env},
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    rows = file.read_text().splitlines() if file.exists() else []
    return done.stdout, [json.loads(r) for r in rows]


@pytest.mark.parametrize("version", ["current", "3.8"])
def test_probes_and_core_code_reach_the_run(tmp_path: Path, version: str) -> None:
    python = sys.executable
    if version != "current":
        homes = Path.home().glob(".local/share/uv/python/cpython-3.8*/bin/python3.8")
        python = next((str(p) for p in homes), "")
        if not python:
            pytest.skip("Python 3.8 is not installed here")
    out, rows = _script(
        tmp_path, python,
        MANTLE_RUN_FILE=str(tmp_path / "run.jsonl"), MANTLE_SCOPE="user:x/project:p",
        MANTLE_RUN_ID="019a0000-0000-7000-8000-000000000001", MANTLE_VARIANT="a/b",
    )  # fmt: skip
    assert "{'touching': 1.0, '接触': 0.5}" in out and "('left', 'right'): 0.333" in out
    tables = {i["key"]: i for r in rows if r["p"] == "results" for i in r["b"]["items"]}
    assert set(tables) == {
        CORE, "probe/contact/groups", "probe/contact/ablate", "probe/orient/pairs",
        "probe/orient/mistakes", "probe/orient/values",
    }  # fmt: skip
    code = tables[CORE]["payload"]["rows"]
    assert ["edge", "doubles the edge", "t.py", 5, "def edge(x):"] in code
    assert any(r[0] == "Gate" and r[1] == "gates" for r in code)
    assert tables["probe/contact/groups"]["at"] == {"step": 4}
    assert ["none", None, 0] in tables["probe/contact/groups"]["payload"]["rows"]
    logged = {
        k: v for r in rows if r["p"] == "metrics" for _, _, row in r["b"] for k, v in row.items()
    }
    # A label without Latin letters gets a key of its own; the table has its name.
    assert logged["probe/contact/groups/g1"] == 0.5 and logged["probe/contact/shuffle/R_50"] == 0
    assert logged["probe/orient/pairs/left-right"] == pytest.approx(1 / 3)
    assert logged["probe/orient/values/agreement"] == 0.9


def test_a_probe_costs_nothing_where_nothing_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    import mantle_sdk as mantle
    from mantle_sdk import _run as sdk

    monkeypatch.setattr(sdk, "run", sdk._Disabled())

    def never(change: object) -> dict[str, float]:
        raise AssertionError

    assert mantle.probe.ablate("x", never) == {} and mantle.probe.groups("x", [1], ["a"]) == {}
    with pytest.raises(ValueError, match="named with letters"):
        mantle.probe.groups("接触", [1], ["a"])


def test_a_probe_that_disturbs_nothing_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    import mantle_sdk as mantle
    from mantle_sdk import _run as sdk

    monkeypatch.setattr(sdk, "run", SimpleNamespace(_step=1))
    with pytest.raises(ValueError, match="never used change"):
        mantle.probe.ablate("x", lambda change: {"a": 1.0})
