"""Papers store contract: fake and PostgreSQL (0096)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import SecretBytes
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.papers import PostgresPaperStore
from mantle.substrate.papers_fakes import InMemoryPaperStore
from mantle.substrate.papers_protocol import (
    STALE_PARSE,
    Block,
    InvalidPaper,
    Mark,
    Media,
    Paper,
    PaperConflict,
    PaperExists,
    PaperNotFound,
    PaperStore,
    Parsed,
    ReadingState,
    Reply,
)

ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 22, 2, tzinfo=UTC)
PNG = b"\x89PNG fixture"


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 96_000 + n)


def parsed(*texts: str, media: UUID | None = None) -> Parsed:
    blocks = [
        Block(seq=0, kind="heading", anchor="s-1", text="Introduction", section_no="1", level=1)
    ]
    for i, text in enumerate(texts, 1):
        blocks.append(
            Block(seq=i, kind="para", anchor=f"s-1-p{i}", text=text, section_no="1", page=1)
        )
    if media:
        blocks.append(
            Block(
                seq=len(blocks),
                kind="figure",
                anchor="fig-1",
                number="1",
                caption="Pipeline",
                section_no="1",
                media_id=media,
                bbox=(0, 0, 10.5, 20),
            )
        )
    images = (
        (Media(id=media, media_type="image/png", width=4, height=3, data=PNG),) if media else ()
    )
    return Parsed(
        parser="latex", blocks=tuple(blocks), media=images, title="Gated", authors=("A. Lee",)
    )


@pytest.fixture
async def papers_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.papers WHERE owner_id=ANY(%s::uuid[])", ([OWNER, STRANGER],)
            )
            conn.execute("DELETE FROM admin.jobs WHERE kind='paper.parse'")
            conn.execute(
                "DELETE FROM public.paper_settings WHERE owner_id=ANY(%s::uuid[])",
                ([OWNER, STRANGER],),
            )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> PaperStore:
    if request.param == "postgres":
        db = request.getfixturevalue("papers_db")
        return PostgresPaperStore(db, PostgresEventLog(db, SystemClock()))
    return InMemoryPaperStore()


async def test_add_is_unique_and_private(store: PaperStore) -> None:
    paper = await store.add(ME, Paper(id=uid(1), title="arXiv", arxiv_id="2004.03967"), NOW)
    assert (paper.parse_status, paper.version, paper.created_at) == ("pending", 1, NOW)
    with pytest.raises(PaperExists) as error:
        await store.add(ME, Paper(id=uid(2), title="again", arxiv_id="2004.03967"), NOW)
    assert error.value.paper_id == paper.id
    # The same paper in another account is not a duplicate and never leaks its id.
    await store.add(THEM, Paper(id=uid(3), title="theirs", arxiv_id="2004.03967"), NOW)
    assert [r.paper.id for r in await store.papers(ME)] == [paper.id]
    with pytest.raises(PaperNotFound):
        await store.add(
            ME,
            Paper(id=uid(4), title="x", arxiv_id="2004.00001", scope_id="user:x/project:no"),
            NOW,
        )
    for call in (
        store.get(THEM, paper.id),
        store.delete(THEM, paper.id),
        store.outline(THEM, paper.id),
        store.blocks(THEM, paper.id),
        store.find_blocks(THEM, paper.id, ("s-1",)),
        store.marks(THEM, paper.id),
        store.reading_state(THEM, paper.id),
        store.save_reading_state(THEM, paper.id, ReadingState(), NOW),
        store.translations(THEM, paper.id, "zh", ("s-1",)),
        store.translated(THEM, paper.id, "zh"),
        store.save_translations(THEM, paper.id, "zh", {"s-1": "x"}, "bot", NOW),
        store.progress(THEM, paper.id, NOW, status="ready", stage="save", fraction=1),
        store.finish(THEM, paper.id, parsed("x"), NOW, attempts=()),
        store.requeue(THEM, paper.id, NOW, uid(5)),
        store.assist(THEM, paper.id, "keys", {"status": "running"}, NOW, queue=uid(6)),
        store.update(THEM, replace(paper, title="stolen"), NOW, expected=1),
    ):
        with pytest.raises(PaperNotFound):
            await call


async def test_concurrent_imports_create_one_paper(store: PaperStore) -> None:
    async def add(n: int) -> UUID:
        try:
            return (await store.add(ME, Paper(id=uid(n), title="p", arxiv_id="2101.00001"), NOW)).id
        except PaperExists as error:
            return error.paper_id

    assert len(set(await asyncio.gather(*(add(n) for n in range(10, 18))))) == 1


async def test_stale_work_can_start_again(store: PaperStore) -> None:
    key = (await store.add(ME, Paper(id=uid(1), title="t", arxiv_id="2004.03967"), NOW)).id
    later = NOW + STALE_PARSE + timedelta(seconds=1)
    assert (await store.requeue(ME, key, later, uid(9))).parse_status == "pending"

    running = {"status": "running", "done": 0, "total": 0}

    async def begin(n: int) -> bool:
        try:
            await store.assist(ME, key, "keys", running, NOW, queue=uid(n))
        except PaperConflict:
            return False
        return True

    assert sorted(await asyncio.gather(*(begin(n) for n in range(30, 34)))) == [False] * 3 + [True]
    await store.assist(ME, key, "translate", running, NOW, queue=uid(40))  # Independent.
    await store.assist(ME, key, "keys", {**running, "done": 4}, NOW)
    seen = (await store.get(ME, key)).assist
    assert seen["keys"]["done"] == 4 and seen["translate"]["status"] == "running"
    await store.assist(ME, key, "keys", running, later, queue=uid(41))
    await store.assist(ME, key, "keys", {**running, "status": "done"}, later)
    await store.assist(ME, key, "keys", running, later, queue=uid(42))


async def test_parse_replaces_blocks_and_moves_marks(store: PaperStore) -> None:
    key = (await store.add(ME, Paper(id=uid(1), title="t", arxiv_id="2004.03967"), NOW)).id
    with pytest.raises(PaperConflict):
        await store.requeue(ME, key, NOW, uid(9))
    attempt = {"route": "latex", "ok": True}
    await store.progress(
        ME, key, NOW, status="parsing", stage="fetch", fraction=0.25, attempts=(attempt,)
    )
    assert (await store.get(ME, key)).parse_progress == 0.25
    first = await store.finish(
        ME, key, parsed("We gate messages.", "A tail."), NOW, attempts=(attempt,)
    )
    assert (first.title, first.authors, first.structure_version) == ("Gated", ("A. Lee",), 1)
    assert first.parse_attempts == (attempt,)

    quote = Mark(
        id=uid(20), paper_id=key, anchor="s-1-p1", kind="highlight", start=3, end=7, quote="gate"
    )
    await store.save_mark(ME, quote, NOW)
    lost = replace(quote, id=uid(21), anchor="s-1-p2", start=2, end=6, quote="tail")
    await store.save_mark(ME, lost, NOW)
    figure = Mark(id=uid(22), paper_id=key, anchor="s-1", kind="comment", body="check")
    await store.save_mark(ME, figure, NOW)
    assert await store.save_translations(ME, key, "zh", {"s-1-p2": "尾", "no": "x"}, "b", NOW) == 1
    assert await store.save_translations(ME, key, "zh", {"s-1-p1": "门"}, "b", NOW) == 1
    assert await store.translated(ME, key, "zh") == (2, 2)

    await store.requeue(ME, key, NOW, uid(9))
    image = uid(30)
    await store.finish(
        ME, key, parsed("New first.", "Now we gate messages.", media=image), NOW, attempts=()
    )
    marks = {m.id: m for m in await store.marks(ME, key)}
    assert (marks[uid(20)].anchor, marks[uid(20)].start, marks[uid(20)].orphaned) == (
        "s-1-p2",
        7,
        False,
    )
    assert marks[uid(21)].orphaned and not marks[uid(22)].orphaned
    # A translation of text that changed must not appear under the new paragraph.
    assert await store.translations(ME, key, "zh", ("s-1-p1", "s-1-p2")) == {}
    outline = await store.outline(ME, key)
    assert [b.anchor for b in outline.headings] == ["s-1"]
    assert outline.artifacts[0].bbox == (0, 0, 10.5, 20)
    assert (await store.media(ME, key, image)).data == PNG
    with pytest.raises(PaperNotFound):
        await store.media(THEM, key, image)
    assert [b.seq for b in await store.blocks(ME, key, start=2, limit=1)] == [2]
    assert [h.anchor for h in await store.search(ME, "GATE messages")] == ["s-1-p2"]
    assert await store.search(THEM, "gate") == []
    assert await store.search(ME, " ") == []


async def test_marks_are_checked_versioned_and_private(store: PaperStore) -> None:
    key = (await store.add(ME, Paper(id=uid(1), title="t", arxiv_id="2004.03967"), NOW)).id
    await store.finish(ME, key, parsed("We gate messages."), NOW, attempts=())
    good = Mark(
        id=uid(2),
        paper_id=key,
        anchor="s-1-p1",
        kind="key",
        category="method",
        summary="门控",
        start=3,
        end=7,
        quote="gate",
        status="proposed",
        created_by={"kind": "bot", "id": "b"},
    )
    for bad in (
        replace(good, quote="gat3"),
        replace(good, end=99),
        replace(good, category=None),
        replace(good, summary=" "),
        replace(good, kind="highlight"),
        replace(good, end=None),
    ):
        with pytest.raises(InvalidPaper):
            await store.save_mark(ME, bad, NOW)
    with pytest.raises(PaperNotFound):
        await store.save_mark(ME, replace(good, anchor="s-9"), NOW)
    with pytest.raises(PaperNotFound):
        await store.save_mark(THEM, good, NOW)
    saved = await store.save_mark(ME, good, NOW)
    assert (await store.papers(ME))[0].proposed == 1
    ok = await store.save_mark(ME, replace(saved, status="accepted"), NOW, expected=1)
    assert (ok.version, ok.status, ok.created_by) == (2, "accepted", {"kind": "bot", "id": "b"})
    with pytest.raises(PaperConflict):
        await store.save_mark(ME, saved, NOW, expected=1)
    with pytest.raises(PaperNotFound):
        await store.save_mark(THEM, saved, NOW, expected=2)
    reply = Reply(id=uid(5), author={"kind": "user"}, body="why")
    with pytest.raises(PaperNotFound):
        await store.add_reply(ME, saved.id, reply, NOW)
    note = await store.save_mark(
        ME, Mark(id=uid(3), paper_id=key, anchor="s-1-p1", kind="comment", body="n"), NOW
    )
    assert note.quote == "We gate messages."
    assert (await store.add_reply(ME, note.id, reply, NOW)).replies[0].body == "why"
    with pytest.raises(PaperNotFound):
        await store.add_reply(THEM, note.id, replace(reply, id=uid(6)), NOW)
    assert [(n.mark.id, n.title, n.section_no) for n in await store.notes(ME)] == [
        (note.id, "Gated", "1")
    ]
    assert await store.notes(THEM) == []
    for call in (store.get_mark(THEM, note.id), store.delete_mark(THEM, note.id)):
        with pytest.raises(PaperNotFound):
            await call
    await store.save_mark(ME, replace(ok, status="rejected"), NOW, expected=2)
    assert [m.id for m in await store.marks(ME, key)] == [note.id]
    await store.delete_mark(ME, note.id)
    assert await store.marks(ME, key) == []


async def test_the_formula_key_is_private_and_sealed(
    store: PaperStore, request: pytest.FixtureRequest
) -> None:
    db = None
    if isinstance(store, PostgresPaperStore):
        db = request.getfixturevalue("papers_db")
        db.action_keys = KeyRing(SecretBytes(b"k" * 32), {})
    try:
        assert await store.formula_key(ME) is None
        await store.save_formula_key(ME, "synthetic-formula-key-1", NOW)
        await store.save_formula_key(ME, "synthetic-formula-key-2", NOW)
        assert await store.formula_key(ME) == "synthetic-formula-key-2"
        assert await store.formula_key(THEM) is None
        await store.save_formula_key(THEM, None, NOW)
        assert await store.formula_key(ME) == "synthetic-formula-key-2"
        if db is not None:
            async with db.tenant_transaction(ME) as conn:
                kept = str(await conn.fetchval("SELECT formula_key FROM public.paper_settings"))
            assert "synthetic" not in kept
            ring, db.action_keys = db.action_keys, KeyRing(SecretBytes(b"o" * 32), {})
            assert await store.formula_key(ME) is None  # Another instance key: ask again.
            db.action_keys = ring
        await store.save_formula_key(ME, None, NOW)
        assert await store.formula_key(ME) is None
    finally:
        if db is not None:
            db.action_keys = None


async def test_queue_order_edit_and_reading_state(store: PaperStore) -> None:
    for n in (1, 2, 3):
        await store.add(
            ME,
            Paper(id=uid(n), title=f"Paper {n}", arxiv_id=f"2004.0000{n}"),
            NOW + timedelta(minutes=n),
        )
    assert await store.reading_state(ME, uid(1)) == ReadingState()
    await store.save_reading_state(ME, uid(1), ReadingState(last_anchor="s-1", progress=0.5), NOW)
    done = await store.get(ME, uid(3))
    done = await store.update(
        ME, replace(done, reading_status="read", title="Done"), NOW, expected=1
    )
    with pytest.raises(PaperConflict):
        await store.update(ME, done, NOW, expected=1)
    rows = await store.papers(ME)
    assert [(r.paper.id, r.paper.reading_status) for r in rows] == [
        (uid(1), "reading"),
        (uid(2), "unread"),
        (uid(3), "read"),
    ]
    assert (rows[0].progress, rows[0].read_at) == (0.5, NOW)
    assert [r.paper.id for r in await store.papers(ME, status="read")] == [uid(3)]
    assert [r.paper.id for r in await store.papers(ME, query="paper 2")] == [uid(2)]
    assert len(await store.papers(ME, limit=2)) == 2
    await store.delete(ME, uid(1))
    with pytest.raises(PaperNotFound):
        await store.get(ME, uid(1))


async def test_the_list_shows_the_pipeline_figure(store: PaperStore) -> None:
    key = (await store.add(ME, Paper(id=uid(1), title="t", arxiv_id="2004.03967"), NOW)).id
    assert (await store.papers(ME))[0].figure is None

    def figures(*captions: str) -> Parsed:
        return Parsed(
            parser="latex",
            media=tuple(
                Media(id=uid(50 + i), media_type="image/png", width=4, height=3, data=PNG)
                for i in range(len(captions))
            ),
            blocks=tuple(
                Block(seq=i, kind="figure", anchor=f"fig-{i}", caption=text, media_id=uid(50 + i))
                for i, text in enumerate(captions)
            ),
        )

    late = "x" * 200 + " pipeline"
    for captions, chosen in (
        (("A teaser", "The Overview of X", "Our pipeline"), 1),
        (("示例", "方法流程"), 1),
        (("A teaser", late), 0),
    ):
        await store.finish(ME, key, figures(*captions), NOW, attempts=())
        assert (await store.papers(ME))[0].figure == uid(50 + chosen)
