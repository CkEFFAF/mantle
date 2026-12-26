"""What a training script says with the SDK reaches its run, the rules, the chat and its bot (0023 §5)."""

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import mantle_sdk as mantle
import pytest
from mantle_sdk import _run
from test_background import ME, Bench
from test_background import bench as bench
from test_background import room as room
from test_experiment_records import Theirs
from test_group_chat import RUNNER
from test_research_services import Lab

from mantle.gateway.run_records import RunRecords, points_of
from mantle.substrate.background_protocol import BackgroundCommand, Ending
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.research_auto_protocol import AutoRule, StopRequest
from mantle.substrate.research_results_fakes import InMemoryResultStore

SCOPE, RUN = f"user:{ME.user_id}/domain:research/project:toy", UUID(int=9001)


class Device:
    """Hands on the file the script writes, a part at a time."""

    def __init__(self, file: Path) -> None:
        self.file, self.part, self.stopped = file, 700, list[dict[str, Any]]()
        self.known = True

    async def invoke(
        self, owner: UUID, device: UUID, op: str, args: dict[str, Any], **_: Any
    ) -> Any:
        assert owner == ME.user_id
        if op == "background.stop":
            self.stopped.append(args)
            return SimpleNamespace(ok=True, data={"state": "running"}, error=None)
        assert op == "background.records"
        if not self.known:
            return SimpleNamespace(ok=False, data=None, error=SimpleNamespace(code="not_found"))
        whole = self.file.read_bytes() if self.file.exists() else b""
        cut = whole[args["offset"] :][: self.part]
        if b"\n" not in cut and len(cut) == self.part:
            cut = whole[args["offset"] :]
        cut = cut[: cut.rfind(b"\n") + 1]
        after = args["offset"] + len(cut)
        data = {"text": cut.decode(), "next": after, "more": bool(cut) and after < len(whole)}
        return SimpleNamespace(ok=True, data=data, error=None)


class Desk:
    def __init__(self, bench: Bench, file: Path) -> None:
        self.bench, self.lab, self.device = bench, Lab(), Device(file)
        self.lab.run_store.experiments = Theirs(self.lab.experiments)  # type: ignore[assignment]
        self.lab.event_store.experiments = {(ME.user_id, RUN)}
        self.lab.auto_store.experiments = {(ME.user_id, RUN)}
        self.results = InMemoryResultStore()
        self.results.runs = {(ME.user_id, RUN)}
        self.records = RunRecords(
            self.device,  # type: ignore[arg-type]
            bench.store, self.lab.engine, self.lab.events, self.results,
            bench.room.conversations, self.lab.clock, self.lab.next_id,
        )  # fmt: skip

    async def start(self) -> BackgroundCommand:
        now = self.lab.clock.now()
        await self.lab.experiments.create(
            ME, ExperimentDraft(RUN, "toy", "推理", {"epochs": 3}), now
        )
        await self.lab.runs.register(
            ME, RUN, variant_id=None, snapshot={"command": "python t.py", "host": "SSG3090"},
            launched_by={"kind": "bot", "id": str(RUNNER), "via": "background"},
        )  # fmt: skip
        task = (await self.bench.room.running(RUNNER)).task
        row = await self.bench.leave(task, run_id=RUN, records_open=True)
        self.bench.store.rows[ME.user_id, row.id] = row = replace(row, scope_id=SCOPE)
        return row

    async def row(self, row: BackgroundCommand) -> BackgroundCommand:
        found = await self.bench.store.get(ME, row.id)
        assert found is not None
        return found

    async def rule(self, kind: str, *actions: dict[str, Any], **where: Any) -> None:
        rule = AutoRule(self.lab.next_id(), SCOPE, kind, {"kind": kind, "where": where}, actions)
        await self.lab.auto_store.save_rule(ME, rule, self.lab.clock.now())


@pytest.fixture
async def desk(
    bench: Bench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Desk]:
    file = tmp_path / "run.jsonl"
    for name in (
        "MANTLE_URL",
        "MANTLE_TOKEN",
        "MANTLE_MODE",
        "RANK",
        "LOCAL_RANK",
        "MANTLE_VARIANT",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MANTLE_RUN_FILE", str(file))
    monkeypatch.setenv("MANTLE_RUN_ID", str(RUN))
    monkeypatch.setenv("MANTLE_SCOPE", SCOPE)
    monkeypatch.setattr(_run, "run", None)
    yield Desk(bench, file)
    monkeypatch.setattr(_run, "run", None)


def train(**more: Any) -> None:
    goal = {"metric": "val/mR@50", "direction": "max"}
    run = mantle.init(
        project="toy", name="mine", config={"lr": 0.1, "api_key": "k", "epochs": 3}, goal=goal, snapshot=False,
        **more,
    )  # fmt: skip
    run.expect("val/mR@50", at_step=1, value=50)
    for epoch in range(3):
        mantle.log({"loss": 1.0 / (epoch + 1), "epoch": epoch}, step=epoch)
        mantle.evaluated("val", {"mR@50": 10.0 + epoch}, step=epoch)
    mantle.log({"loss": float("nan")}, step=3)
    mantle.checkpoint("ckpt/best.pt", step=2, kind="best_val")
    with mantle.phase("eval"):
        mantle.artifact("missing.json", kind="predictions")
    mantle.current().log_table("per_class", [{"name": "on", "r": 0.5}])  # type: ignore[union-attr]


async def test_metrics_events_and_files_of_a_script_reach_its_run(desk: Desk) -> None:
    row = await desk.start()
    train()
    mantle.finish()
    row, whole = await desk.records.read(ME, row)
    assert whole and row.records_at == desk.device.file.stat().st_size and row.points == 9
    run = await desk.lab.experiments.get(ME, RUN)
    assert run is not None
    # Name and status stay Mantle's own; the configuration is added to, secrets are not kept.
    assert (run.name, run.status) == ("推理", "running")
    assert run.config == {"epochs": 3, "lr": 0.1, "api_key": "[redacted]"}
    keys = {k.key: (k.points, k.max_value) for k in await desk.lab.experiments.keys(ME, RUN)}
    assert keys == {"loss": (3, 1.0), "epoch": (3, 2.0), "val/mR_50": (3, 12.0)}
    assert (row.epoch, row.epochs) == (2, 3)
    info = await desk.lab.run_store.get(ME, RUN)
    assert info.snapshot["host"] == "SSG3090" and info.snapshot["command"] == "python t.py"
    assert info.snapshot["checkpoints"] == [{"path": "ckpt/best.pt", "step": 2, "kind": "best_val"}]
    events = await desk.lab.event_store.events(ME, run_id=RUN)
    kinds = [e.kind.removeprefix("exp.run.") for e in events]
    assert kinds.count("best") == 3 and kinds.count("evaluated") == 3
    assert {"check", "nonfinite", "checkpoint", "phase", "artifact"} <= set(kinds)
    assert "started" not in kinds and "finished" not in kinds
    assert len(await desk.results.for_runs(ME, SCOPE, [RUN], ["per_class"])) == 1
    # Read again from the start, nothing is there twice.
    before = len(events)
    await desk.records.apply(ME, row, desk.device.file.read_text())
    assert len(await desk.lab.event_store.events(ME, run_id=RUN)) == before
    assert {k.key: k.points for k in await desk.lab.experiments.keys(ME, RUN)}["loss"] == 3
    info = await desk.lab.run_store.get(ME, RUN)
    assert len(info.snapshot["checkpoints"]) == 1  # type: ignore[arg-type]


async def test_the_end_is_told_once_with_a_summary(desk: Desk) -> None:
    row = await desk.start()
    await desk.rule("exp.run.finished", {"do": "notify", "text": "{variant} 完成：{summary}"})
    train()
    mantle.finish()
    row, _ = await desk.records.read(ME, row)
    await desk.bench.over(row)
    row = await desk.row(row)
    for _ in range(2):
        await desk.records.close(ME, row)
    assert not (await desk.row(row)).records_open
    [end] = [
        e for e in await desk.lab.event_store.events(ME, run_id=RUN) if e.kind == "exp.run.finished"
    ]
    assert end.source == "server" and end.payload["summary"]["best"] == 12.0  # type: ignore[index,call-overload]
    [fired] = await desk.lab.auto_store.firings(ME)
    assert fired.outcome == "done"
    assert (await desk.lab.run_store.get(ME, RUN)).end_reason == "finished"


async def test_a_run_somebody_stopped_did_not_fail(desk: Desk) -> None:
    row = await desk.start()
    await desk.bench.store.stopping(ME, row.id, "bot")
    await desk.records.ending(ME, await desk.row(row))
    await desk.bench.over(row, Ending("stopped", 0))
    await desk.records.close(ME, await desk.row(row))
    [end] = await desk.lab.event_store.events(ME, run_id=RUN)
    assert (end.payload["status"], end.payload["end_reason"]) == ("stopped", "stopped_by_bot")


async def test_every_check_and_alert_counts_not_only_the_first(desk: Desk) -> None:
    row, desk.device.part = await desk.start(), 100_000
    await desk.rule("exp.run.check", {"do": "notify", "text": "{rule}"}, result="fail")
    run = mantle.init(project="toy", snapshot=False)
    for step in (1, 2):
        run.expect("acc", at_step=step, value=1)
        mantle.log({"acc": 0.1}, step=step)
    for n in range(5):
        mantle.alert(f"注意 {n}", level="error")
    mantle.ask("要不要停")
    row, _ = await desk.records.read(ME, row)
    assert len(await desk.lab.auto_store.firings(ME)) == 2
    assert row.alerts == 3 and row.asking and row.asks == ("要不要停",)
    chat = await desk.bench.room.conversations.messages(ME, row.conversation_id, limit=1)
    assert "注意 4" in chat[-1].text and "另有 2 条" in chat[-1].text
    assert chat[-1].trust == "untrusted" and chat[-1].author_kind == "system"


async def test_nothing_a_script_writes_reaches_another_run_or_ends_this_one(desk: Desk) -> None:
    row = await desk.start()
    other = str(UUID(int=77))
    lines = [
        {"p": "event", "b": {"id": other, "scope": "user:x", "kind": "research.idea.create"}},
        {"p": "event", "b": {"id": other, "run_id": other, "scope": "user:x", "kind": "exp.run.note"}},
        {"p": "run", "b": {"status": "finished", "name": "x"}},
        {"p": "metrics", "b": [[1, "bad", {"a b": 1, "ok": 2, "t": True}], ["x", None, {"ok": 1}]]},
        {"p": "end", "b": {"reason": "finished"}},
        {"p": "end", "b": {"reason": "stopped_by_rule", "stop_rule_id": "no"}},
        {"p": "shell", "b": {}},
        [],
    ]  # fmt: skip
    text = "\n".join([*(json.dumps(line) for line in lines), "{broken", ""])
    found = await desk.records.apply(ME, row, text)
    assert found.refused >= 5
    [event] = await desk.lab.event_store.events(ME, run_id=RUN)
    assert (event.kind, event.scope_id, event.run_id) == ("exp.run.note", SCOPE, RUN)
    run = await desk.lab.experiments.get(ME, RUN)
    assert run is not None and (run.status, run.name) == ("running", "推理")
    assert (await desk.lab.run_store.get(ME, RUN)).end_reason is None


async def test_a_rule_that_stops_the_run_is_named_and_an_approved_stop_is_brought(
    desk: Desk,
) -> None:
    row = await desk.start()
    rule = UUID(int=41)
    lines = {
        "p": "end",
        "b": {"reason": "stopped_by_rule", "note": "低于基线", "stop_rule_id": str(rule)},
    }
    desk.device.file.write_text(json.dumps(lines) + "\n")
    await desk.records.ending(ME, row)
    info = await desk.lab.run_store.get(ME, RUN)
    assert (info.end_reason, info.end_note, info.stop_rule_id) == (
        "stopped_by_rule",
        "低于基线",
        rule,
    )

    stop = StopRequest(UUID(int=42), SCOPE, RUN, None, "卡住", {"kind": "rule"}, "requested")
    saved = await desk.lab.auto_store.request_stop(ME, stop, desk.lab.clock.now())
    await desk.records.stops(ME, [row], 60)
    assert desk.device.stopped == []  # Not before the owner agreed.
    await desk.lab.auto_store.set_stop(ME, saved.id, "approved", saved.version)
    for _ in range(2):
        await desk.records.stops(ME, [row], 60)
    assert [(s["grace_s"], s["reason"]) for s in desk.device.stopped] == [(60, "卡住")]


async def test_a_device_that_forgot_the_command_ends_the_reading(desk: Desk) -> None:
    row = await desk.start()
    desk.device.known = False
    assert (await desk.records.read(ME, row))[1] is True


def test_points_keep_only_numbers_a_board_can_draw() -> None:
    from datetime import UTC, datetime

    now = datetime(2026, 12, 26, tzinfo=UTC)
    rows = [[0, "2026-12-25T00:00:00+00:00", {"a": 1}], [1, "2030-01-01T00:00:00+00:00", {"a": 2}]]
    points, bad = points_of(rows, now)
    assert [p.at <= now for p in points] == [True, True] and bad == 0
    assert points_of("x", now) == ([], 0)
