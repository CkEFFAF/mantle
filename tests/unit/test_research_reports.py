"""Weekly report and draft checks, using only simulated project data."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import pytest

from mantle.models.gateway import ModelRouter
from mantle.research.boards import Boards
from mantle.research.reports import Reports, draft_references, render_weekly, week_bounds
from mantle.substrate.research_boards_fakes import InMemoryBoardStore
from mantle.substrate.research_boards_protocol import Board
from mantle.substrate.research_findings_protocol import Baseline, Claim, Finding
from mantle.substrate.research_findings_protocol import TestEval as Evaluation
from mantle.substrate.research_reports_fakes import InMemoryReportStore
from mantle.substrate.research_reports_protocol import (
    DraftRef,
    InvalidReport,
    ReportMaterial,
    ReportNotFound,
)
from tests.unit.test_research_services import ME, OTHER, RUN, SCOPE, Lab

GOLDEN = Path(__file__).parents[1] / "fixtures" / "research" / "weekly-v2.md"
ZONE = "Asia/Shanghai"
ISSUE = {
    "id": str(UUID(int=15)),
    "code": "F-03",
    "kind": "problem",
    "status": "open",
    "title": "显存不足",
}
WEEK = ReportMaterial(
    events=(
        {"id": str(UUID(int=16)), "kind": "exp.run.error", "payload": {"stderr": "private"}},
        {"id": str(UUID(int=17)), "kind": "exp.run.started"},
    ),
    ended=(
        {
            "id": str(UUID(int=14)),
            "variant": "cnn/v0",
            "step": 7,
            "end_reason": "stopped_by_rule",
            "findings": ["F-03"],
            "end_note": "private",
        },
    ),
    running=({"id": str(RUN), "variant": "cnn/v1", "step": 2},),
    findings=(ISSUE,),
    open_findings=(ISSUE,),
    claims=(
        {
            "id": str(UUID(int=18)),
            "code": "C-02",
            "statement": "原文 80%",
            "status": "inconsistent",
        },
    ),
    baselines=(
        {
            "id": str(UUID(int=19)),
            "code": "B-01",
            "method": "CNN",
            "source": "reported",
            "eval_set": "val",
        },
    ),
    queued=(
        {"id": str(UUID(int=20)), "variant": "cnn/v3", "rank": 1, "command": "private"},
        {"id": str(UUID(int=21)), "variant": "cnn/v2", "rank": 0, "env": {"token": "private"}},
    ),
)


def setup():
    lab = Lab()
    store = InMemoryReportStore()
    board_store = InMemoryBoardStore()
    boards = Boards(
        board_store,
        lab.archive,
        lab.run_store,
        lab.finding_store,
        lab.experiments,
        lab.next_id,
        lab.clock,
    )
    return Reports(store, boards, lab.clock, lab.next_id), lab, store, board_store


def test_local_calendar_week_is_half_open_even_across_dst():
    now = datetime(2026, 3, 9, 12, tzinfo=UTC)
    start, end = week_bounds(now, "last", "America/New_York")
    assert start == datetime(2026, 3, 2, 5, tzinfo=UTC)
    assert end == datetime(2026, 3, 9, 4, tzinfo=UTC)
    assert week_bounds(now, "this", "America/New_York")[0] == end
    with pytest.raises(InvalidReport):
        week_bounds(now, "any", ZONE)
    with pytest.raises(InvalidReport):
        week_bounds(now, "last", "missing/zone")


async def test_weekly_golden_no_model_or_secret_and_no_duplicate_for_scheduler(monkeypatch):
    model = Mock(side_effect=AssertionError("Unexpected model call"))
    for method in ("complete", "embed"):
        monkeypatch.setattr(ModelRouter, method, model)
    reports, lab, store, boards = setup()
    store.zones[ME.user_id] = ZONE
    bounds = week_bounds(lab.clock.now(), "this", ZONE)
    store.materials[ME.user_id, SCOPE, *bounds] = WEEK
    base = Baseline(
        UUID(int=19),
        SCOPE,
        "B-01",
        "CNN",
        "reported",
        "validation",
        "val",
        step=2,
        metrics={"acc": 0.6},
        citation="paper",
    )
    await lab.finding_store.save_baseline(ME, base, lab.clock.now())
    board = Board(
        UUID(int=22),
        SCOPE,
        "Compare",
        {"widgets": [{"type": "tile", "metric": "acc", "run": {"variant": "cnn/v1"}}]},
        base.id,
    )
    boards.baselines[ME.user_id, base.id] = SCOPE
    await boards.save_board(ME, board, lab.clock.now())
    boards.metrics[ME.user_id, SCOPE, RUN] = {"acc": {2: 0.7}}
    first = await reports.generate(ME, SCOPE, "this")
    assert first.body == GOLDEN.read_text(encoding="utf8")
    assert first.sources == tuple(UUID(int=n) for n in range(13, 23))
    assert first.template_version == 2 and (first.period_start, first.period_end) == bounds
    assert await reports.reports(ME, SCOPE, "this", ZONE) == [first]
    assert not await reports.reports(ME, SCOPE, "last", ZONE)
    lab.clock.advance(timedelta(minutes=1))
    store.materials[ME.user_id, SCOPE, *bounds] = ReportMaterial()
    assert await reports.generate(ME, SCOPE, "this", ZONE, automatic=True) == first
    revised = await reports.generate(ME, SCOPE, "this", ZONE)
    assert revised.id == first.id and revised.body.count("- 暂无") == 7
    assert await reports.reports(ME, SCOPE) == [revised]
    with pytest.raises(ReportNotFound):
        await reports.generate(OTHER, SCOPE, "this", ZONE)
    model.assert_not_called()


def test_markdown_never_inserts_active_html_or_arbitrary_fields():
    now = datetime(2026, 3, 9, tzinfo=UTC)
    material = replace(
        WEEK, findings=({**ISSUE, "title": "### x\n<img> ![x](url)", "body": "private"},)
    )
    result = render_weekly(SCOPE, now, ZONE, material, {})
    assert result == render_weekly(SCOPE, now, ZONE, material, {})
    text = result[0]
    assert "<img>" not in text and "![x]" not in text and "private" not in text


async def test_draft_latest_sources_and_explicit_embeds():
    reports, lab, store, boards = setup()
    now = lab.clock.now()
    finding = Finding(lab.next_id(), SCOPE, "F-03", "problem", "title")
    claim = Claim(lab.next_id(), SCOPE, "C-02", "record", "paper", "", "statement")
    base = Baseline(
        lab.next_id(),
        SCOPE,
        "B-01",
        "CNN",
        "reported",
        "official",
        "test",
        metrics={"acc": 0.6},
        citation="source",
    )
    for save, item in (
        (lab.finding_store.save_finding, finding),
        (lab.finding_store.save_claim, claim),
        (lab.finding_store.save_baseline, base),
    ):
        await save(ME, item, now)
    spec = {
        "rows": [{"kind": "baseline", "id": str(base.id), "label": "test"}],
        "metrics": [{"key": "acc", "label": "ACC"}],
        "eval_set": "test",
    }
    snap = await reports.boards.freeze(ME, SCOPE, "table", spec)
    await lab.finding_store.save_baseline(ME, replace(base, metrics={"acc": 0.7}), now, expected=1)
    doc = lab.next_id()
    store.documents.add((ME.user_id, SCOPE, doc))
    refs = [
        DraftRef("snapshot", snap.id),
        DraftRef("finding", finding.id),
        DraftRef("claim", claim.id),
        DraftRef("variant", lab.next_id()),
    ]
    for (kind, code), ref in zip(
        (("table", snap.code), ("finding", "F-03"), ("claim", "C-02"), ("variant", "cnn/v1")),
        refs,
        strict=True,
    ):
        store.targets[ME.user_id, SCOPE, kind, code] = ref
    text = (
        "{{table:"
        + snap.code
        + "}} {{finding:F-03}} {{claim:C-02}} {{variant:cnn/v1}} {{claim:C-02}} {{figure:G-1}}\n私密内容 15.5%"
    )
    data = await reports.check(ME, SCOPE, text)
    assert len(data["materials"]) == 5
    assert {w["reason"] for w in data["warnings"]} == {
        "stale_snapshot",
        "unverified_test_metric",
        "open_finding",
        "unverified_claim",
        "missing_reference",
        "unsourced_number",
    }
    assert "私密内容" not in json.dumps(data, ensure_ascii=False)
    assert await store.draft_refs(ME, SCOPE, doc) == ()
    assert await reports.check(ME, SCOPE, text, doc) == data
    assert set(await store.draft_refs(ME, SCOPE, doc)) == set(refs)
    with pytest.raises(ReportNotFound):
        await reports.check(OTHER, SCOPE, text)
    with pytest.raises(ReportNotFound):
        await reports.check(ME, SCOPE, "", lab.next_id())
    await reports.check(ME, SCOPE, "", doc)
    assert not await store.draft_refs(ME, SCOPE, doc)


def test_a_number_is_sourced_by_its_line_and_a_table_by_one_line():
    table = "| a | b |\n|---|---|\n| x | 1.5 |\n| y | 2.5% |"

    def lines(text):
        return [i["code"] for i in draft_references(text)[1]]

    assert lines("rises to 82.4 {{finding:F-21}}") == []
    assert lines("rises to 82.4 (F-21)") == ["1"]
    assert lines("{{finding:F-21}}\nrises to 82.4") == ["2"]
    assert lines(table) == ["3"]
    assert lines(table + "\n\nSource {{finding:F-21}}") == []
    assert lines("Caption {{table:T-1}}\n" + table) == []
    assert lines(table.replace("| x |", "| x {{finding:F-21}} |")) == []
    assert lines(table + "\n\n\nSource {{finding:F-21}}") == ["3"]
    assert lines(table + "\n\nNext 3.5\n{{finding:F-21}}") == ["3", "6"]
    assert lines(table + "\n\nplain\n\n" + table) == ["3", "10"]
    assert lines("### 3.1 Results\n1. A paper. arXiv 2407.06113\n2. arXiv:2407.06113v2") == []
    assert lines("### 3.1 Up by 4.2\n3.1 is up\n2407.06113") == ["1", "2", "3"]
    # A source does not turn a claim about the test set into a checked one.
    assert draft_references("测试集 93.1 {{finding:F-21}}")[1][0]["reason"] == (
        "unverified_test_metric"
    )


def test_reference_parser_limits_and_untrusted_number_locations():
    refs, issues = draft_references("{{variant:net/v1.2}}\ntest accuracy 93\n{{unknown:x}}\n16.78%")
    assert refs == [("variant", "net/v1.2")]
    assert issues == [
        {"kind": "text", "code": "2", "reason": "unverified_test_metric"},
        {"kind": "text", "code": "3", "reason": "invalid_reference"},
        {"kind": "text", "code": "4", "reason": "unsourced_number"},
    ]
    with pytest.raises(InvalidReport):
        draft_references("x" * 262145)
    with pytest.raises(InvalidReport):
        draft_references("".join("{{claim:C-" + str(i) + "}}" for i in range(65)))


async def test_verified_test_baseline_must_retain_same_evaluation_and_values():
    reports, lab, store, _ = setup()
    variant = await lab.variant()
    data = lab.finding_store
    now = lab.clock.now()
    data.experiments.add((ME.user_id, RUN))
    request = await data.request_test_eval(
        ME, Evaluation(lab.next_id(), variant.id, RUN, {"rule": "last"}), now
    )
    await lab.findings.decide_test_eval(ME, request.id, True, request.version)
    await lab.findings.test_eval_result(ME, request.id, {"test/acc": 0.75}, "official", {})
    base = Baseline(
        lab.next_id(),
        SCOPE,
        "B-01",
        "CNN",
        "reproduced",
        "official",
        "test",
        metrics={"test/acc": 0.75},
        run_id=RUN,
        test_eval_id=request.id,
    )
    await data.save_baseline(ME, base, now)
    spec = {
        "rows": [{"kind": "baseline", "id": str(base.id), "label": "Ref"}],
        "metrics": [{"key": "test/acc", "label": "ACC"}],
        "eval_set": "test",
    }
    snap = await reports.boards.freeze(ME, SCOPE, "table", spec)
    store.targets[ME.user_id, SCOPE, "table", snap.code] = DraftRef("snapshot", snap.id)
    text = "{{table:" + snap.code + "}}"
    assert (await reports.check(ME, SCOPE, text))["warnings"] == []
    await data.request_test_eval(ME, replace(request, id=lab.next_id()), now, supersede=request.id)
    assert (await reports.check(ME, SCOPE, text))["warnings"] == [
        {"kind": "table", "code": snap.code, "reason": "unverified_test_metric"}
    ]


async def test_draft_inconsistent_claim_and_cross_project_ref():
    reports, lab, store, _ = setup()
    claim = Claim(
        lab.next_id(), SCOPE, "C-02", "record", "paper", "", "statement", status="inconsistent"
    )
    await lab.finding_store.save_claim(ME, claim, lab.clock.now())
    other = SCOPE.replace("vision", "private")
    for scope in (SCOPE, other):
        store.targets[ME.user_id, scope, "claim", "C-02"] = DraftRef("claim", claim.id)
    result = await reports.check(ME, SCOPE, "{{claim:C-02}}")
    assert result["warnings"] == [{"kind": "claim", "code": "C-02", "reason": "inconsistent_claim"}]
    with pytest.raises(ReportNotFound):
        await reports.check(ME, other, "{{claim:C-02}}")
