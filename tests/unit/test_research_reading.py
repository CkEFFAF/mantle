"""A bot reads one archive entry in full, with what it needs to suggest a change (0023 §4)."""

from types import SimpleNamespace
from uuid import UUID

import pytest

from mantle.gateway.research_reading import MAX_READ, ResearchReading
from mantle.research.boards import Boards
from mantle.substrate.research_boards_fakes import InMemoryBoardStore
from mantle.substrate.research_boards_protocol import Board
from mantle.substrate.research_findings_protocol import Claim, Finding
from mantle.substrate.research_protocol import ResearchNotFound
from mantle.substrate.research_refs_protocol import RefEntry, RefKind
from tests.unit.test_research_services import ME, OTHER, SCOPE, Lab

BOARD = UUID(int=501)


class Texts:
    def __init__(self) -> None:
        self.rows: dict[str, SimpleNamespace] = {}

    def add(self, kind: RefKind, key: UUID, ref: str, title: str, text: str) -> None:
        entry = RefEntry(kind, key, ref, title)
        self.rows[ref] = SimpleNamespace(entry=entry, parts=(("", title), ("", text)))

    async def material(self, ctx: object, scope: str, refs: list[object]) -> list[object]:
        if (ctx, scope) != (ME, SCOPE):
            return [None for _ in refs]
        by_id = {(row.entry.kind, row.entry.id): row for row in self.rows.values()}
        return [self.rows.get(r.raw) or by_id.get((r.kind, r.id)) for r in refs]  # type: ignore[attr-defined]

    async def listed(self, ctx: object, scope: str, kinds: tuple[RefKind, ...]) -> list[str]:
        rows = self.rows.values() if (ctx, scope) == (ME, SCOPE) else ()
        return [row.entry.ref for row in rows if row.entry.kind in kinds]


@pytest.fixture
async def desk() -> tuple[Lab, Texts, ResearchReading]:
    lab, texts, store = Lab(), Texts(), InMemoryBoardStore()
    boards = SimpleNamespace(
        store=store, archive=lab.archive, runs=lab.run_store, findings=lab.finding_store
    )
    await store.save_board(ME, Board(BOARD, SCOPE, "对比", {"widgets": []}), lab.clock.now())
    return lab, texts, ResearchReading(boards, texts)  # type: ignore[arg-type]


type Desk = tuple[Lab, Texts, ResearchReading]


async def test_ideas_and_variants_come_whole_with_id_and_version(desk: Desk) -> None:
    lab, _, reading = desk
    long = "现象很长。" * 900
    idea = await lab.archive.create_idea(ME, SCOPE, "edge", "Edge", origin=long)
    variant = await lab.archive.derive(ME, idea.id, "v1", "Base", change_summary="lr 1e-4")
    text = await reading.read(ME, SCOPE, "[[edge]]")
    assert long in text and f"id {idea.id}, version 1" in text and "edge/v1: Base" in text
    text = await reading.read(ME, SCOPE, "edge/v1")
    assert f"id {variant.id}, version 1" in text and "lr 1e-4" in text
    assert "--- result_summary\n(empty)" in text and "--- runs\nnone" in text


async def test_findings_claims_and_documents_say_how_to_revise_them(desk: Desk) -> None:
    lab, texts, reading = desk
    now = lab.clock.now()
    finding = Finding(UUID(int=601), SCOPE, "F-01", "problem", "震荡", "正文")
    claim = Claim(UUID(int=602), SCOPE, "C-01", "library", "paper-1", "s-3", "提高召回")
    await lab.finding_store.save_finding(ME, finding, now)
    await lab.finding_store.save_claim(ME, claim, now)
    texts.add("finding", finding.id, "F-01", "震荡", "正文 token=ghp_" + "a" * 36)
    texts.add("claim", claim.id, "C-01", "提高召回", "说明")
    texts.add("doc", UUID(int=603), "D-02", "数据集", "字" * (MAX_READ + 50))
    said = await reading.read(ME, SCOPE, "F-01")
    assert "version 1, problem, open" in said and said.count("震荡") == 1
    assert "正文" in said and "a" * 36 not in said
    assert "paper paper-1#s-3" in await reading.read(ME, SCOPE, "C-01")
    said = await reading.read(ME, SCOPE, "D-02")
    assert "updates=D-02" in said and said.endswith("more characters]")


async def test_boards_come_with_what_can_be_drawn(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def found(boards: Boards, *_: object) -> dict[str, object]:
        return {"metrics": ["val/mR@50"]}

    monkeypatch.setattr("mantle.gateway.research_reading.catalog", found)
    reading = desk[2]
    reading._boards.results = None  # type: ignore[assignment]
    said = await reading.read(ME, SCOPE, "boards")
    assert f"对比: board:{BOARD}, version 1" in said and "val/mR@50" in said and '"query"' in said
    assert '"widgets": []' in await reading.read(ME, SCOPE, f"board:{BOARD}")


async def test_an_empty_project_is_told_what_to_register_first(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing(*_: object) -> dict[str, object]:
        return {"metrics": [], "results": []}

    monkeypatch.setattr("mantle.gateway.research_reading.catalog", nothing)
    lab, _, reading = desk
    reading._boards.results = None  # type: ignore[assignment]
    said = await reading.read(ME, SCOPE, "boards")
    assert "research.baseline.register" in said and "reported" in said
    await lab.findings.register_baseline(
        ME, SCOPE, "OCRL", "reported", metrics={"mR@50": 0.21}, citation="[[D-03]]"
    )
    said = await reading.read(ME, SCOPE, "boards")
    assert "B-01 OCRL (reported, val)" in said and "0.21" in said
    assert "nothing to draw" not in said


@pytest.mark.parametrize("ref", ["nothing", "edge/v9", "F-99", "随便", f"board:{UUID(int=9)}"])
async def test_what_is_not_there_is_not_found(desk: Desk, ref: str) -> None:
    with pytest.raises(LookupError):
        await desk[2].read(ME, SCOPE, ref)


@pytest.mark.parametrize("ref", ["D-2", "d-02", "D2", "[[d-2]]", str(UUID(int=603))])
async def test_a_near_miss_finds_what_was_meant(desk: Desk, ref: str) -> None:
    desk[1].add("doc", UUID(int=603), "D-02", "数据集", "全文")
    assert "全文" in await desk[2].read(ME, SCOPE, ref)


async def test_a_miss_says_what_can_be_read(desk: Desk) -> None:
    desk[1].add("doc", UUID(int=603), "D-02", "数据集", "全文")
    said = await desk[2].missing(ME, SCOPE, "B-01")
    assert '"B-01"' in said and "boards, D-02." in said and "数据集" not in said
    assert "D-02" not in await desk[2].missing(OTHER, SCOPE, "B-01")


async def test_other_projects_and_owners_stay_hidden(desk: Desk) -> None:
    lab, _, reading = desk
    await lab.archive.create_idea(ME, SCOPE, "edge", "Edge")
    for ref in ("edge", f"board:{BOARD}"):
        with pytest.raises(LookupError):
            await reading.read(ME, SCOPE + "2", ref)
        with pytest.raises((LookupError, ResearchNotFound)):
            await reading.read(OTHER, SCOPE, ref)
