"""Experiment records: inheritance, templates, grades, analysis (m32 §4.16)."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from mantle.core.tenancy import TenantContext
from mantle.research.archive import Archive
from mantle.research.records import (
    Records,
    analyse,
    diff_config,
    flatten,
    grade,
    merge_config,
    merge_spec,
)
from mantle.substrate.research_fakes import InMemoryResearchStore
from mantle.substrate.research_protocol import SIDE_LISTED, SIDE_TAG, ResearchNotFound
from mantle.substrate.research_records_fakes import InMemoryExpRecordStore

NOW = datetime(2026, 12, 20, tzinfo=UTC)


def _ctx() -> tuple[TenantContext, str]:
    user = uuid4()
    return TenantContext(user_id=user), f"user:{user}/domain:research/project:sg"  # type: ignore[call-arg]


def test_merge_and_diff_are_inverse() -> None:
    parent = {"lr": 0.001, "model": {"pool": "mean", "layers": 4}, "seed": 1}
    child = {"lr": 0.001, "model": {"pool": "edge", "layers": 4}, "aug": True}
    over = diff_config(parent, child)
    assert over == {"seed": None, "model": {"pool": "edge"}, "aug": True}
    assert merge_config(parent, over) == child
    assert flatten(child) == {"lr": 0.001, "model.pool": "edge", "model.layers": 4, "aug": True}


def test_template_inherits_and_removes() -> None:
    project = {
        "metrics": [{"key": "val/mR@50"}, {"key": "val/R@50"}],
        "params": ["lr"],
        "baselines": ["B-01"],
    }
    idea = {"metrics": [{"key": "val/mR@100"}], "remove": ["val/R@50"]}
    variant = {"metrics": [{"key": "val/mR@50", "goal": "max", "label": "mR@50*"}]}
    spec = merge_spec(project, idea, variant)
    assert [m["key"] for m in spec["metrics"]] == ["val/mR@100", "val/mR@50"]
    assert spec["metrics"][-1]["label"] == "mR@50*"
    assert (
        spec["primary"] == "val/mR@100"
        and spec["baselines"] == ["B-01"]
        and spec["params"] == ["lr"]
    )


def test_grades_have_words_and_codes() -> None:
    m = {"key": "val/mR@50"}
    assert grade(0.0001, 20.0, m)["code"] == "flat"
    assert grade(0.1, 20.0, m)["label"] == "略有提升"
    assert grade(0.4, 20.0, m)["label"] == "较高"
    assert grade(1.0, 20.0, m)["label"] == "高"
    assert grade(3.0, 20.0, m)["code"] == "up4" and grade(3.0, 20.0, m)["label"] == "非常高"
    assert grade(-3.0, 20.0, m)["label"] == "非常低" and grade(-0.4, 20.0, m)["label"] == "较低"
    absolute = {"key": "acc", "grades": {"mode": "absolute", "steps": [0.1, 0.5, 1, 2]}}
    assert grade(0.6, 90.0, absolute)["label"] == "较高"


def test_analysis_states_what_moved_and_checks_the_hypothesis() -> None:
    metrics = [{"key": "val/mR@50", "label": "mR@50"}, {"key": "val/R@50", "label": "R@50"}]
    deltas = {
        "val/mR@50": {"parent": {"delta": 1.2, **grade(1.2, 20.0, metrics[0])}},
        "val/R@50": {"parent": {"delta": -0.05, **grade(-0.05, 60.0, metrics[1])}},
    }
    out = analyse(
        None,
        "v1",
        deltas,
        metrics,
        {"expect": {"val/mR@50": "up", "val/R@50": "flat"}},
        {"完成": 2},
    )  # type: ignore[arg-type]
    assert out["verdict"] == "符合预期"
    assert (
        any("mR@50：相比 v1 高" in line for line in out["lines"])
        and "运行：完成 2 次" in out["lines"]
    )


async def test_inheriting_variants_store_only_their_changes() -> None:
    ctx, scope = _ctx()
    ids = iter(UUID(int=i) for i in range(1, 1000))
    archive = Archive(InMemoryResearchStore(), lambda: next(ids), lambda: NOW)
    records = Records(InMemoryExpRecordStore(archive.store, {scope}), archive, None, lambda: NOW)  # type: ignore[arg-type]
    idea = await archive.create_idea(ctx, scope, "edge-pool", "Edge pooling")
    v1 = await archive.derive(
        ctx, idea.id, "v1", "baseline", config={"lr": 0.001, "model": {"pool": "mean", "layers": 4}}
    )
    v2 = await records.derive(
        ctx,
        idea.id,
        "v2",
        "edge pool",
        parent_id=v1.id,
        config={"lr": 0.001, "model": {"pool": "edge", "layers": 4}},
        notes={"rationale": "F-03 显示均值池化丢了尾部关系", "expect": {"val/mR@50": "up"}},
    )
    assert dict(v2.config) == {"model": {"pool": "edge"}}
    v3 = await records.derive(
        ctx, idea.id, "v3", "deeper", parent_id=v2.id, overrides={"model": {"layers": 6}}
    )
    config, origin = await records.effective_config(ctx, scope, v3)
    assert config == {"lr": 0.001, "model": {"pool": "edge", "layers": 6}}
    assert origin == {"lr": "v1", "model.pool": "v2", "model.layers": "v3"}
    view = await records.config_view(ctx, scope, v3, pinned=["lr"])
    assert [r["key"] for r in view["rows"]] == ["model.layers", "lr"] and view["rows"][0][
        "parent"
    ] == 4
    assert view["inherited"] == 1
    note = await records.store.get(ctx, scope, "variant", v2.id)
    assert note is not None and note.notes["rationale"].startswith("F-03")


async def test_an_archived_side_job_still_opens() -> None:
    ctx, scope = _ctx()
    ids = iter(UUID(int=i) for i in range(1, 1000))
    archive = Archive(InMemoryResearchStore(), lambda: next(ids), lambda: NOW)
    records = Records(InMemoryExpRecordStore(archive.store, {scope}), archive, None, lambda: NOW)  # type: ignore[arg-type]
    ops = await archive.create_idea(ctx, scope, "ops", "Side jobs", tags=(SIDE_TAG,))
    made = [
        await archive.derive(ctx, ops.id, f"job-{n}", f"Job {n}") for n in range(SIDE_LISTED + 1)
    ]
    assert made[0] not in await archive.store.variants(ctx, ops.id)
    seen = await records.record(ctx, ops.id, made[0].id)
    assert str(made[0].id) in str(seen)
    other = await archive.create_idea(ctx, scope, "cnn", "Network")
    v1 = await archive.derive(ctx, other.id, "v1", "First")
    with pytest.raises(ResearchNotFound):
        await records.record(ctx, ops.id, v1.id)
