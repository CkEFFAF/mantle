"""Accepting a bot proposal runs it through the owner's services (m32 §4.21)."""

from asyncio import Semaphore
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.files.objects import LocalBlobs, Staging
from mantle.files.service import Library
from mantle.gateway.routes import (
    library,
    research,
    research_auto,
    research_findings,
    research_queue,
    research_rules,
)
from mantle.gateway.routes.research_apply import NotApplied, apply_candidate, draft_target
from mantle.substrate.library_fakes import FakeLibraryStore, FakeLibraryUnit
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


async def test_a_drafted_document_is_saved_and_registered(
    lab: Lab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock(datetime(2026, 12, 22, tzinfo=UTC))
    store = FakeLibraryStore()
    store.data[ME.user_id] = FakeLibraryUnit({SCOPE}, ME.user_id)
    files = Library(
        store,
        LocalBlobs(tmp_path),
        Staging(tmp_path),
        ME,
        clock,
        UUID7Source(clock),
        50_000_000,
    )

    class Saved:  # The rule store accepts what the library really holds.
        def __contains__(self, key: tuple[UUID, UUID]) -> bool:
            return key[1] in store.data[key[0]].rows

    lab.rule_store.entries = Saved()  # type: ignore[assignment]

    async def give(value):  # noqa: ANN001
        return value

    monkeypatch.setattr(library, "library_for", lambda request, ctx: give(files))
    monkeypatch.setattr(research_rules, "rules", lambda request: give(lab.rules))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(library_slots=Semaphore())))
    draft = {
        "kind": "domain",
        "name": "3DSSG 训练/验证",
        "summary": "训练与验证场景数",
        "text": "# 说明\r\n训练 1061 个场景",
    }
    made = await apply_candidate(request, ME, _row("research.doc.draft", **draft))  # type: ignore[arg-type]
    doc = await lab.rules.store.get_doc(ME, UUID(made["doc_id"]))
    assert (doc.code, doc.kind, doc.summary) == ("D-01", "domain", "训练与验证场景数")
    assert made["code"] == "D-01"
    item = await files.get(doc.entry_id)
    assert (item.name, item.scope_id) == ("3DSSG 训练／验证.md", SCOPE)
    with pytest.raises(NotApplied, match="名称或正文"):
        await apply_candidate(
            request,  # type: ignore[arg-type]
            ME,
            _row("research.doc.draft", **{**draft, "name": "."}),
        )
    assert len(await lab.rules.store.docs(ME, SCOPE)) == 1

    # A second draft with that name: the owner picks what happens, nothing is replaced silently.
    again = _row("research.doc.draft", **{**draft, "summary": "加了测试集", "text": "# 说明\n新"})
    with pytest.raises(NotApplied, match="同名的 D-01"):
        await apply_candidate(request, ME, again)  # type: ignore[arg-type]
    target = await draft_target(request, ME, again)  # type: ignore[arg-type]
    assert target and (target.id, target.code, target.name) == (doc.id, "D-01", "3DSSG 训练／验证")
    assert target.text == "# 说明\n训练 1061 个场景"
    with pytest.raises(NotApplied, match="又改过"):
        await apply_candidate(request, ME, again, "update", target.seq + 1)  # type: ignore[arg-type]
    saved = await apply_candidate(request, ME, again, "update", target.seq)  # type: ignore[arg-type]
    assert (saved["doc_id"], saved["code"]) == (str(doc.id), "D-01")
    after = await lab.rules.store.get_doc(ME, doc.id)
    assert (after.summary, after.version) == ("加了测试集", doc.version + 1)
    versions = await files.versions(doc.entry_id, None, 10)
    assert len(versions) == 2  # The one before stays in the history.
    # Its own document under the next free name.
    for name in ("3DSSG 训练／验证 (2).md", "3DSSG 训练／验证 (3).md"):
        copy = await apply_candidate(request, ME, again, "copy")  # type: ignore[arg-type]
        other = await lab.rules.store.get_doc(ME, UUID(copy["doc_id"]))
        assert (await files.get(other.entry_id)).name == name
    # The bot can say which one it revised, whatever the new name is.
    named = _row("research.doc.draft", **{**draft, "name": "换了名字", "updates": "D-02"})
    found = await draft_target(request, ME, named)  # type: ignore[arg-type]
    assert found and found.code == "D-02"
    unknown = _row("research.doc.draft", **{**draft, "name": "没有的"})
    assert await draft_target(request, ME, unknown) is None  # type: ignore[arg-type]
    with pytest.raises(NotApplied, match="不在了"):
        await apply_candidate(request, ME, unknown, "update", 0)  # type: ignore[arg-type]
