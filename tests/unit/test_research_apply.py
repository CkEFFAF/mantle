"""Accepting a bot proposal runs it through the owner's services (m32 §4.21)."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.gateway.routes import research, research_auto, research_findings, research_queue
from mantle.gateway.routes.research_apply import NotApplied, apply_candidate
from mantle.substrate.research_candidates_protocol import Candidate
from tests.unit.test_research_services import ME, SCOPE, Lab

BOT, RUN = UUID(int=0xB07), UUID(int=0xF00)


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch) -> Lab:
    lab = Lab()

    async def give(value):  # noqa: ANN001
        return value

    monkeypatch.setattr(research, "archive", lambda request: give(lab.archive))
    monkeypatch.setattr(research_findings, "findings", lambda request: give(lab.findings))
    monkeypatch.setattr(research_queue, "queues", lambda request: give(lab.queue))
    monkeypatch.setattr(research_auto, "engine", lambda request: give(lab.engine))
    return lab


def _row(tool: str, **proposal: object) -> Candidate:
    return Candidate(
        UUID(int=1), SCOPE, BOT, RUN, tool, proposal, datetime(2026, 12, 20, tzinfo=UTC)
    )


async def test_idea_variant_and_queue_proposals_take_effect(lab: Lab) -> None:
    made = await apply_candidate(
        None, ME, _row("research.idea.create", slug="edge", title="Edge pooling")
    )  # type: ignore[arg-type]
    idea = await lab.archive.store.get_idea(ME, UUID(made["idea_id"]))
    assert (idea.slug, idea.created_by["kind"]) == ("edge", "bot")
    base = await lab.archive.derive(ME, idea.id, "v1", "Base")
    lab.queue_store.variants.add((ME.user_id, base.id))
    child = await apply_candidate(
        None,  # type: ignore[arg-type]
        ME,
        _row(
            "research.variant.derive",
            idea_id=str(idea.id),
            parent_id=str(base.id),
            slug="v2",
            title="Wider",
            change_summary="width 64 → 128",
        ),
    )
    variant = await lab.archive.store.get_variant(ME, UUID(child["variant_id"]))
    assert variant.parent_id == base.id and variant.change_summary == "width 64 → 128"
    with pytest.raises(NotApplied, match="还没有提交过命令"):
        await apply_candidate(
            None, ME, _row("research.queue.submit", variant_id=str(base.id), reason="seed 2")
        )  # type: ignore[arg-type]
    await lab.queue.submit(
        ME, SCOPE, base.id, "python train.py --seed 1", "/w", resources={"gpus": 2}
    )
    queued = await apply_candidate(
        None, ME, _row("research.queue.submit", variant_id=str(base.id), reason="seed 2")
    )  # type: ignore[arg-type]
    item = await lab.queue.store.get_item(ME, UUID(queued["queue_item_id"]))
    assert (item.command, item.resources["gpus"], item.submitted_by["kind"]) == (
        "python train.py --seed 1",
        2,
        "bot",
    )


async def test_manual_missing_and_foreign_proposals_stay_pending(lab: Lab) -> None:
    with pytest.raises(NotApplied, match="测试集评测"):
        await apply_candidate(
            None,
            ME,
            _row("research.test_eval.request", variant_id=str(RUN), run_id=str(RUN), reason="x"),
        )  # type: ignore[arg-type]
    with pytest.raises(NotApplied, match="缺少必要字段"):
        await apply_candidate(None, ME, _row("research.idea.create", title="no slug"))  # type: ignore[arg-type]
    with pytest.raises(NotApplied):
        await apply_candidate(
            None,  # type: ignore[arg-type]
            ME,
            _row(
                "research.variant.derive",
                idea_id=str(UUID(int=99)),
                parent_id=str(UUID(int=98)),
                slug="v9",
                title="x",
                change_summary="y",
            ),
        )
    with pytest.raises(NotApplied, match="不支持"):
        await apply_candidate(None, ME, _row("research.unknown"))  # type: ignore[arg-type]
