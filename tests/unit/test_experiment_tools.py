"""Bots read the owner's experiments through two read tools."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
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


async def test_bots_list_and_inspect_experiments() -> None:
    store = InMemoryExperimentStore()
    made = await store.create(ALICE, ExperimentDraft(UUID(int=1), "vision", "resnet"), NOW)
    await store.log(
        ALICE, made.id, [MetricPoint("loss", s, 1 / (s + 1), NOW) for s in range(100)], NOW
    )
    await store.update(ALICE, made.id, ExperimentChanges(status="finished"), NOW)
    tools = {tool.name: tool for tool in build_experiment_tools(store)}
    assert {t.action_class for t in tools.values()} == {"read"}
    call = cast(ToolContext, SimpleNamespace(tenant=ALICE))
    listed = await tools["experiments.list"].handler(call, {"status": "finished"})
    assert "vision/resnet [finished]" in listed.content and "loss=0.01" in listed.content
    assert listed.trust == "untrusted"
    shown = await tools["experiments.get"].handler(call, {"id": str(made.id)})
    assert "loss: 100 points, last step 99 = 0.01" in shown.content
    assert "trend: 0:1" in shown.content

    stranger = cast(ToolContext, SimpleNamespace(tenant=BOB))
    assert (
        await tools["experiments.list"].handler(stranger, {})
    ).content == "No experiments found."
    with pytest.raises(ToolError):
        await tools["experiments.get"].handler(stranger, {"id": str(made.id)})
