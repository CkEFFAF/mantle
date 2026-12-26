"""Bots read the owner's experiments through two read tools."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.runtime.experiment_tools import build_experiment_tools
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.experiments_fakes import InMemoryExperimentStore
from mantle.substrate.experiments_protocol import ExperimentChanges, ExperimentDraft, MetricPoint

ALICE = TenantContext(UUID(int=4801))
BOB = TenantContext(UUID(int=4802))
NOW = datetime(2026, 12, 10, 9, tzinfo=UTC)


def _call(tenant: TenantContext, project: str = "3dssg", *, allowed: bool = True) -> ToolContext:
    scope = f"user:{tenant.user_id}/project:{project}"
    bot = SimpleNamespace(
        scope_id=f"user:{tenant.user_id}/bot:lab", projects=[scope] if allowed else []
    )
    return ToolContext(
        tenant, cast(Any, bot), cast(Any, SimpleNamespace(scope_id=scope)), cast(Any, None)
    )


async def test_bots_list_and_inspect_experiments() -> None:
    store = InMemoryExperimentStore()
    made = await store.create(ALICE, ExperimentDraft(UUID(int=1), "vision", "resnet"), NOW)
    await store.log(
        ALICE, made.id, [MetricPoint("loss", s, 1 / (s + 1), NOW) for s in range(100)], NOW
    )
    await store.update(ALICE, made.id, ExperimentChanges(status="finished"), NOW)
    tools = {tool.name: tool for tool in build_experiment_tools(store, analysis=True)}
    assert {t.action_class for t in tools.values()} == {"read"}
    call = _call(ALICE, "vision")
    listed = await tools["experiments.list"].handler(call, {"status": "finished"})
    assert "vision/resnet [finished]" in listed.content and "loss=0.01" in listed.content
    assert listed.trust == "untrusted"
    shown = await tools["experiments.get"].handler(call, {"id": str(made.id)})
    assert "loss: 100 points, last step 99 = 0.01" in shown.content
    assert "trend: 0:1" in shown.content

    stranger = _call(BOB)
    assert (
        await tools["experiments.list"].handler(stranger, {})
    ).content == "No experiments found."
    with pytest.raises(ToolError):
        await tools["experiments.get"].handler(stranger, {"id": str(made.id)})


async def _runs(store: InMemoryExperimentStore) -> tuple[UUID, UUID, UUID]:
    """Three runs: a baseline, a better one with a noisy final step, and an unrelated one."""
    base = await store.create(
        ALICE, ExperimentDraft(UUID(int=11), "3dssg", "baseline", {"lr": 0.1, "seed": 1}), NOW
    )
    tuned = await store.create(
        ALICE,
        ExperimentDraft(UUID(int=12), "3dssg", "edge|pool\nv2", {"lr": 0.05, "seed": 1}),
        NOW + timedelta(minutes=1),
    )
    await store.create(ALICE, ExperimentDraft(UUID(int=14), "3dssg", "no-metrics"), NOW)
    other = await store.create(ALICE, ExperimentDraft(UUID(int=13), "nlp", "bert"), NOW)
    for made, recall, loss in ((base, 0.40, 1.0), (tuned, 0.50, 0.8)):
        points = [MetricPoint("val/recall_50", s, recall + s / 100, NOW) for s in range(10)]
        points += [MetricPoint("train/loss", s, loss - s / 20, NOW) for s in range(10)]
        await store.log(ALICE, made.id, points, NOW)
    # The tuned run peaks at step 8, then drops; best must not be the last value.
    await store.log(ALICE, tuned.id, [MetricPoint("val/recall_50", 9, 0.3, NOW)], NOW)
    await store.log(ALICE, other.id, [MetricPoint("acc", 0, 0.9, NOW)], NOW)
    return base.id, tuned.id, other.id


def test_metric_goals_follow_their_names() -> None:
    from mantle.runtime.experiment_tools import infer_goal

    lower = ("train/loss", "val_loss", "WER", "eval/perplexity", "rmse", "chamfer_distance")
    higher = ("val/R@50", "accuracy", "mAP", "bleu", "lossless_acc", "distill_acc")
    assert {infer_goal(m) for m in lower} == {"min"}
    assert {infer_goal(m) for m in higher} == {"max"}


async def test_bots_compare_experiments_with_exact_best_values_and_config_differences() -> None:
    store = InMemoryExperimentStore()
    base, tuned, _ = await _runs(store)
    tools = {tool.name: tool for tool in build_experiment_tools(store, analysis=True)}
    call = _call(ALICE)
    compared = await tools["experiments.compare"].handler(call, {"ids": [str(base), str(tuned)]})
    table = compared.content
    assert compared.trust == "untrusted"
    assert "| val/recall_50 best (max) | 0.49 @ 9 | 0.58 @ 8 (+0.09) |" in table
    assert "| val/recall_50 last | 0.49 @ 9 | 0.3 @ 9 |" in table
    assert "| train/loss best (min) | 0.55 @ 9 | 0.35 @ 9 (-0.2) |" in table
    assert "| config.lr | 0.1 | 0.05 |" in table and "config.seed" not in table
    # Names come from the SDK: a pipe or newline cannot break the table.
    assert f"edge\\|pool v2 ({tuned})" in table and str(base) in table
    flipped = await tools["experiments.compare"].handler(
        call,
        {
            "ids": [str(base), str(tuned)],
            "metrics": ["val/recall_50"],
            "goals": {"val/recall_50": "min"},
        },
    )
    assert "| val/recall_50 best (min) | 0.4 @ 0 | 0.3 @ 9 (-0.1) |" in flipped.content
    assert "train/loss" not in flipped.content
    stranger = _call(BOB)
    for bad in ({"ids": [str(base)]}, {"ids": [str(base), str(base)]}):
        with pytest.raises(ToolError):
            await tools["experiments.compare"].handler(call, bad)
    with pytest.raises(ToolError):
        await tools["experiments.compare"].handler(stranger, {"ids": [str(base), str(tuned)]})


async def test_best_includes_runs_older_than_two_full_pages() -> None:
    store = InMemoryExperimentStore()
    base, _, _ = await _runs(store)
    for i in range(201):
        made = await store.create(
            ALICE,
            ExperimentDraft(UUID(int=1000 + i), "3dssg", f"new-{i}"),
            NOW + timedelta(minutes=i + 2),
        )
        await store.log(ALICE, made.id, [MetricPoint("train/loss", 0, 1.0, NOW)], NOW)
    tools = {tool.name: tool for tool in build_experiment_tools(store, analysis=True)}
    result = await tools["experiments.best"].handler(
        _call(ALICE), {"metric": "train/loss", "limit": 2}
    )
    assert "203 of 204 checked" in result.content
    assert "1 | 3dssg/edge" in result.content
    assert "2 | 3dssg/baseline" in result.content and str(base) in result.content
    assert "new-" not in result.content


async def test_bots_find_the_best_run_and_read_its_curve() -> None:
    store = InMemoryExperimentStore()
    base, tuned, _ = await _runs(store)
    tools = {tool.name: tool for tool in build_experiment_tools(store, analysis=True)}
    call = _call(ALICE)
    ranked = await tools["experiments.best"].handler(call, {"metric": "val/recall_50"})
    lines = ranked.content.splitlines()
    assert "2 of 3 checked have this metric" in lines[0]
    assert lines[3].startswith("| 1 | 3dssg/edge\\|pool v2 | running | 0.58 @ 8 | 0.3 @ 9 |")
    assert lines[4].startswith("| 2 | 3dssg/baseline |") and lines[4].endswith(f"| {base} |")
    by_loss = await tools["experiments.best"].handler(
        call, {"metric": "train/loss", "project": "3dssg", "limit": 1}
    )
    assert "| 1 | 3dssg/edge\\|pool v2 |" in by_loss.content and "baseline" not in by_loss.content
    none = await tools["experiments.best"].handler(call, {"metric": "missing"})
    assert none.content == "No experiment among the 3 checked has logged missing."
    stranger = _call(BOB)
    assert (
        "0 checked"
        in (await tools["experiments.best"].handler(stranger, {"metric": "acc"})).content
    )

    curve = await tools["experiments.curve"].handler(
        call, {"id": str(tuned), "metric": "val/recall_50", "points": 4}
    )
    head, samples = curve.content.splitlines()
    assert "10 points; min 0.3 @ 9, max 0.58 @ 8, last 0.3 @ 9" in head
    assert samples.startswith("0:0.5, ") and samples.endswith("9:0.3")
    with pytest.raises(ToolError, match="has: train/loss, val/recall_50"):
        await tools["experiments.curve"].handler(call, {"id": str(tuned), "metric": "acc"})
    with pytest.raises(ToolError):
        await tools["experiments.curve"].handler(stranger, {"id": str(tuned), "metric": "acc"})


def test_analysis_tools_are_offered_to_experiment_bots_only() -> None:
    from mantle.runtime.tools import ToolRegistry
    from mantle.substrate.bots_protocol import Bot

    registry = ToolRegistry(build_experiment_tools(InMemoryExperimentStore(), analysis=True))

    def names(**bot: object) -> set[str]:
        return {
            tool.name for tool in registry.for_bot(cast(Bot, SimpleNamespace(projects=[], **bot)))
        }

    analysis = {"experiments.compare", "experiments.best", "experiments.curve"}
    basic = {"experiments.list", "experiments.get"}
    assert names(tools=[], sidebar=["notes"]) == basic
    assert names(tools=[], sidebar=["experiments", "tasks"]) == basic | analysis
    assert names(tools=["experiments.best"], sidebar=[]) == basic | {"experiments.best"}


async def test_experiment_reads_are_bound_to_one_authorized_project() -> None:
    store = InMemoryExperimentStore()
    base, _, other = await _runs(store)
    tools = {t.name: t for t in build_experiment_tools(store, analysis=True)}
    call = _call(ALICE)
    assert "nlp" not in (await tools["experiments.list"].handler(call, {})).content
    for name, args in [
        ("list", {"project": "nlp"}),
        ("get", {"id": str(other)}),
        ("best", {"metric": "acc", "project": "nlp"}),
        ("compare", {"ids": [str(base), str(other)]}),
        ("curve", {"metric": "acc", "id": str(other)}),
    ]:
        with pytest.raises(ToolError):
            await tools["experiments." + name].handler(call, cast(Any, args))
    for ctx in (_call(ALICE, allowed=False), _call(ALICE, "nested/project:3dssg")):
        with pytest.raises(ToolError):
            await tools["experiments.get"].handler(ctx, {"id": str(base)})


async def test_deleted_curve_is_an_ordinary_tool_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    from mantle.substrate.experiments_protocol import ExperimentNotFound

    store = InMemoryExperimentStore()
    base, _, _ = await _runs(store)
    tools = {t.name: t for t in build_experiment_tools(store, analysis=True)}
    monkeypatch.setattr(store, "series", AsyncMock(side_effect=ExperimentNotFound()))
    with pytest.raises(ToolError, match="Unknown experiment"):
        await tools["experiments.curve"].handler(
            _call(ALICE), {"metric": "train/loss", "id": str(base)}
        )


async def test_a_research_projects_chat_reads_its_own_runs() -> None:
    store = InMemoryExperimentStore()
    base, _, other = await _runs(store)
    tools = {t.name: t for t in build_experiment_tools(store, analysis=True)}
    call = _call(ALICE)

    def at(scope: str, *, allowed: bool = True) -> ToolContext:
        task = SimpleNamespace(scope_id=scope)
        bot = SimpleNamespace(
            scope_id=f"user:{ALICE.user_id}/bot:lab", projects=[scope] if allowed else []
        )
        return replace(call, task=cast(Any, task), bot=cast(Any, bot))

    root = f"user:{ALICE.user_id}"
    hub = at(f"{root}/domain:research/project:3dssg")
    listed = await tools["experiments.list"].handler(hub, {})
    assert "baseline" in listed.content and "nlp" not in listed.content
    assert (await tools["experiments.get"].handler(hub, {"id": str(base)})).ok
    with pytest.raises(ToolError, match="Only the project 3dssg"):
        await tools["experiments.list"].handler(hub, {"project": "nlp"})
    with pytest.raises(ToolError, match="Unknown"):
        await tools["experiments.get"].handler(hub, {"id": str(other)})
    empty = await tools["experiments.list"].handler(at(f"{root}/domain:research/project:hub"), {})
    assert empty.ok and empty.content == "No experiments found."
    for away in (
        at(f"{root}/domain:research/project:3dssg", allowed=False),
        at(f"{root}/domain:learning/project:3dssg"),
        at(f"{root}/domain:research/project:a/project:3dssg"),
        at(f"user:{BOB.user_id}/domain:research/project:3dssg"),
    ):
        with pytest.raises(ToolError, match="no experiment project"):
            await tools["experiments.list"].handler(away, {})
