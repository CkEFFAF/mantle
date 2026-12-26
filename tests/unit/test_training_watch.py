"""A training that only gets worse is stopped and handed to its bot (0024 §3-4)."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from test_background import ME, Bench
from test_background import bench as bench
from test_background import room as room
from test_group_chat import RUNNER
from test_run_records import RUN, SCOPE, Desk

from mantle.fabric.links import DeviceUnavailable
from mantle.gateway.training_watch import DEFAULT_RULE, TrainingWatch
from mantle.substrate.background_protocol import BackgroundCommand, Ending
from mantle.substrate.experiments_protocol import MetricPoint
from mantle.substrate.research_records_fakes import InMemoryExpRecordStore
from mantle.substrate.research_records_protocol import ExpRecord
from mantle.substrate.research_rules_protocol import InvalidRule, StopRule, check_rule
from mantle.substrate.tasks_protocol import Transition

KEY = "val/mRecall_at_50"
FALLING = (0.10, 0.20, 0.30, 0.29, 0.285, 0.28, 0.275, 0.27)


class Watched(Desk):
    def __init__(self, bench: Bench, file: Path) -> None:
        super().__init__(bench, file)
        self.templates = InMemoryExpRecordStore(self.lab.archive.store, {SCOPE})
        self.watch = TrainingWatch(
            self.device,  # type: ignore[arg-type]
            bench.store, self.lab.rules, self.templates, self.lab.clock, self.lab.next_id, 60,
        )  # fmt: skip

    async def main_metric(self, name: str = "mRecall@50", **spec: Any) -> None:
        said = {"metrics": [{"key": name}], "primary": name, **spec}
        await self.templates.save(ME, ExpRecord(SCOPE, "project", None, said), self.lab.clock.now())

    async def train(self, *values: float) -> BackgroundCommand:
        row = await self.start()
        now = self.lab.clock.now()
        points = [MetricPoint(KEY, step, value, now) for step, value in enumerate(values)]
        await self.lab.experiments.log(ME, RUN, points, now)
        return row

    async def check(self, row: BackgroundCommand) -> BackgroundCommand:
        await self.watch.check(ME, await self.row(row))
        return await self.row(row)


@pytest.fixture
def desk(bench: Bench, tmp_path: Path) -> Watched:
    return Watched(bench, tmp_path / "none")


async def test_what_gets_worse_is_stopped_and_analysed(desk: Watched) -> None:
    await desk.main_metric()
    row = await desk.check(await desk.train(*FALLING))
    assert (row.trend, row.trend_metric, row.best_step, row.after_best) == ("down", KEY, 2, 5)
    assert row.stopped_by == "rule" and row.analysing and not row.asking
    [stop] = desk.device.stopped
    assert stop["id"] == str(row.id) and stop["grace_s"] == 60 and "第 2 步" in stop["reason"]
    [rule] = await desk.lab.rule_store.rules(ME, SCOPE)  # The owner can see and change it now.
    assert rule.rule == DEFAULT_RULE and rule.id == row.stop_rule_id
    await desk.check(row)
    assert len(desk.device.stopped) == 1  # Asked once, not every minute.
    await desk.records.ending(ME, row)
    info = await desk.lab.run_store.get(ME, RUN)
    assert info.end_reason == "stopped_by_rule" and info.stop_rule_id == rule.id
    tasks = desk.bench.room.tasks
    await tasks.transition(ME, row.task_id, Transition("done"), None, desk.lab.clock.now())
    await desk.bench.store.recorded(ME, row.id)
    assert await desk.bench.over(row, Ending("stopped")) == 1
    text = (await desk.bench.newest()).description
    assert "自动停的" in text and "第 2 步最好（0.3），之后 5 次验证没有超过" in text
    assert "这次停下来是为了分析" in text and "先问" not in text


async def test_a_device_that_was_away_is_asked_again(desk: Watched) -> None:
    await desk.main_metric()
    row, invoke = await desk.train(*FALLING), desk.device.invoke

    async def away(*_: Any, **__: Any) -> None:
        raise DeviceUnavailable

    desk.device.invoke = away  # type: ignore[method-assign]
    with pytest.raises(DeviceUnavailable):
        await desk.check(row)
    assert (await desk.row(row)).stopped_by == "rule" and not desk.device.stopped
    desk.device.invoke = invoke  # type: ignore[method-assign]
    await desk.check(row)
    assert len(desk.device.stopped) == 1


@pytest.mark.parametrize("why", ["old", "off", "other", "tell", "user"])
async def test_nothing_is_stopped_that_should_go_on(desk: Watched, why: str) -> None:
    await desk.main_metric()
    row = await desk.train(*FALLING)
    if why == "old":
        desk.bench.store.rows[ME.user_id, row.id] = replace(row, auto_stop=False)
    elif why == "user":
        await desk.bench.store.stopping(ME, row.id, "user")
    else:
        body = {**DEFAULT_RULE, "then": "tell" if why == "tell" else "stop"}
        await desk.lab.rules.add(ME, SCOPE, body, enabled=why != "off")
        if why == "other":  # The first that is on counts, and it is more patient.
            await desk.lab.rule_store.delete_rule(
                ME, (await desk.lab.rule_store.rules(ME, SCOPE))[0].id
            )
            await desk.lab.rules.add(ME, SCOPE, {**body, "patience": 9})
    seen = await desk.check(row)
    assert not desk.device.stopped and seen.stopped_by == ("user" if why == "user" else None)
    assert seen.trend == ("up" if why == "other" else "down") and seen.best_step == 2
    assert seen.asking is (why == "tell")


async def test_a_long_plateau_wakes_the_bot_once(desk: Watched) -> None:
    await desk.main_metric()
    row = await desk.check(await desk.train(0.2, 0.30, *([0.2995] * 10)))
    assert row.trend == "flat" and row.asking and not desk.device.stopped
    tasks = desk.bench.room.tasks
    await tasks.transition(ME, row.task_id, Transition("done"), None, desk.lab.clock.now())
    assert await desk.bench.settle() == 1
    assert "【验证指标不再变好】" in (await desk.bench.newest()).description
    now = desk.lab.clock.now() + timedelta(minutes=1)
    await desk.lab.experiments.log(ME, RUN, [MetricPoint(KEY, 12, 0.2996, now)], now)
    row = await desk.check(row)
    assert row.after_best == 11 and not row.asking


async def test_without_a_main_metric_or_its_curve_nothing_is_said(desk: Watched) -> None:
    row = await desk.train(*FALLING)
    assert (await desk.check(row)).trend is None
    desk.bench.store.rows[ME.user_id, row.id] = replace(
        row, goal={"metric": KEY, "direction": "min"}
    )
    assert (await desk.check(row)).best_step == 0  # What the script calls its goal counts.
    await desk.main_metric("Acc@1")
    desk.bench.store.rows[ME.user_id, row.id] = row
    assert (await desk.check(row)).trend is None


async def test_the_sdk_is_not_told_what_the_server_judges(desk: Watched) -> None:
    await desk.lab.rules.add(ME, SCOPE, dict(DEFAULT_RULE))
    await desk.lab.rules.add(ME, SCOPE, {"op": "nonfinite", "metric": "loss"})
    assert [r["rule"]["op"] for r in await desk.lab.rules.applicable(ME, SCOPE, None)] == [
        "nonfinite"
    ]
    assert RUNNER


@pytest.mark.parametrize(
    "wrong",
    [
        {"patience": 1}, {"patience": None}, {"drop": 1}, {"drop": "x"}, {"goal": "up"},
        {"then": "kill"}, {"more": 1}, {"op": "nonfinite"},
    ],
)  # fmt: skip
def test_a_rule_that_makes_no_sense_is_refused(wrong: dict[str, Any], desk: Watched) -> None:
    check_rule(StopRule(RUN, SCOPE, "R1", dict(DEFAULT_RULE)))
    with pytest.raises(InvalidRule):
        check_rule(StopRule(RUN, SCOPE, "R1", {**DEFAULT_RULE, **wrong}))
