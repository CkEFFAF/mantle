"""Every research object can be named, and is connected both ways within its project (0019 §3)."""

from collections.abc import AsyncIterator
from dataclasses import replace

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import IDEA, LATER, ME, NOW, RUN, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.substrate.database import Database
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_boards import PostgresBoardStore
from mantle.substrate.research_boards_protocol import Board, Snapshot
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_findings_protocol import (
    Baseline,
    Claim,
    Finding,
    FindingNotFound,
)
from mantle.substrate.research_lookup import PostgresResearchLookup
from mantle.substrate.research_protocol import InvalidResearch, Link, ResearchNotFound
from mantle.substrate.research_refs import PostgresResearchRefs
from mantle.substrate.research_refs_fakes import InMemoryResearchRefs
from mantle.substrate.research_refs_protocol import (
    Excerpt,
    RefCard,
    RefEntry,
    ResearchRefs,
    parse_ref,
)

OTHER = SCOPE + "-other"
PAPER, HIDDEN, FIND, CLAIM, BASE, SNAP, OLD, BOARD, ITEM, DOC, OUTSIDE, REPORT = (
    uid(700 + n) for n in range(12)
)
PART = f"paper:{PAPER}#s-1-p2"
FINDING_TEXT = f"尾部召回下降，见 [[{PART}]] 和 [[tail/v1]]；[[F-99]] 不存在，矩阵 [[1, 2]]。"
DOC_TEXT = "# 笔记\n依据 [[F-01]]、[[F-01]] 与 [[B-01]]。外项目的 [[F-07]]。"

ENTRIES = (
    RefEntry("idea", IDEA, "tail", "Tail recall", "idea", "", NOW),
    RefEntry("variant", VARIANT, "tail/v1", "Baseline", "idea", "", NOW),
    RefEntry("finding", FIND, "F-01", "Tail loss", "open", FINDING_TEXT, NOW),
    RefEntry("claim", CLAIM, "C-01", "门控有效", "unverified", "", NOW),
    RefEntry("baseline", BASE, "B-01", "ResNet", "reported", "He 2016", NOW),
    RefEntry("doc", DOC, "D-01", "笔记", "domain", "读后", NOW),
    RefEntry("paper", PAPER, f"paper:{PAPER}", "Gated Fusion", "unread", "CVPR · 2024", NOW),
)


@pytest.fixture
async def refs_db(
    research_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    owner, admin = ME.user_id, psycopg_url(migrated_database.admin)
    try:
        with psycopg.connect(admin) as conn:
            for scope in (SCOPE, OTHER):
                conn.execute(
                    "INSERT INTO public.scopes(id,owner_kind,owner_id,kind)"
                    " VALUES (%s,'user',%s,'project')",
                    (scope, owner),
                )
            for key, scope, title, arxiv in (
                (PAPER, None, "Gated Fusion", "2101.00001"),
                (HIDDEN, OTHER, "Elsewhere", "2101.00002"),
            ):
                conn.execute(
                    """INSERT INTO public.papers(owner_kind,owner_id,id,scope_id,title,venue,year,
                        arxiv_id,created_at,updated_at)
                    VALUES ('user',%s,%s,%s,%s,'CVPR',2024,%s,%s,%s)""",
                    (owner, key, scope, title, arxiv, NOW, NOW),
                )
                conn.execute(
                    """INSERT INTO public.paper_blocks(owner_kind,owner_id,paper_id,seq,kind,
                        anchor,text,page,source)
                    VALUES ('user',%s,%s,0,'para','s-1-p2','We gate the loss.',3,'latex')""",
                    (owner, key),
                )
            conn.execute(
                """INSERT INTO public.blobs(owner_kind,owner_id,sha256,size,media_type,storage_key,
                    refcount,created_at,extracted_text)
                VALUES ('user',%s,%s,1,'text/markdown','synthetic',1,%s,%s)""",
                (owner, "b" * 64, NOW, DOC_TEXT),
            )
            conn.execute(
                """INSERT INTO public.library_items(owner_kind,owner_id,id,scope_id,name,kind,
                    current_version_id,tags,trust,provenance,version,created_at,updated_at)
                VALUES ('user',%s,%s,%s,'笔记.md','file',%s,'{}','internal','{}',1,%s,%s)""",
                (owner, ITEM, SCOPE, uid(720), NOW, NOW),
            )
            conn.execute(
                """INSERT INTO public.file_versions(owner_kind,owner_id,item_id,id,blob_sha256,
                    author,message,created_at)
                VALUES ('user',%s,%s,%s,%s,'{}','synthetic',%s)""",
                (owner, ITEM, uid(720), "b" * 64, NOW),
            )
            conn.execute(
                """INSERT INTO public.research_docs(owner_kind,owner_id,id,scope_id,entry_id,code,
                    kind,summary,revised_at,created_at)
                VALUES ('user',%s,%s,%s,%s,'D-01','domain','读后',%s,%s)""",
                (owner, DOC, SCOPE, ITEM, NOW, NOW),
            )
        findings = PostgresFindingStore(research_db)
        await findings.save_finding(
            ME, Finding(FIND, SCOPE, "F-01", "problem", "Tail loss", FINDING_TEXT), NOW
        )
        await findings.save_finding(
            ME, Finding(OUTSIDE, OTHER, "F-07", "problem", "Other project"), NOW
        )
        await findings.save_claim(
            ME, Claim(CLAIM, SCOPE, "C-01", "record", str(PAPER), "s-1-p2", "门控有效"), NOW
        )
        await findings.save_baseline(
            ME,
            Baseline(
                BASE, SCOPE, "B-01", "ResNet", "reported", "official", "val", citation="He 2016"
            ),
            NOW,
        )
        # A draft names the document in the library, not its entry among the research documents.
        await PostgresResearchStore(research_db).add_link(
            ME, Link(uid(730), "doc", ITEM, "variant", "source", dst_id=VARIANT), NOW
        )
        yield research_db
    finally:
        with psycopg.connect(admin) as conn:
            for stmt in (
                "DELETE FROM public.research_reports WHERE owner_id=%s",
                "DELETE FROM public.research_boards WHERE owner_id=%s",
                "DELETE FROM public.research_snapshots WHERE owner_id=%s",
                "DELETE FROM public.research_links WHERE owner_id=%s",
                "DELETE FROM public.papers WHERE owner_id=%s",
                "DELETE FROM public.library_items WHERE owner_id=%s",
                "DELETE FROM public.blobs WHERE owner_id=%s",
            ):
                conn.execute(stmt, (owner,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def refs(request: pytest.FixtureRequest) -> ResearchRefs:
    if request.param == "postgres":
        return PostgresResearchRefs(request.getfixturevalue("refs_db"))
    bodies = {"finding": FINDING_TEXT, "doc": DOC_TEXT}
    return InMemoryResearchRefs(
        cards={
            (ME.user_id, SCOPE): [RefCard(e, bodies.get(e.kind, "")) for e in ENTRIES],
            (ME.user_id, OTHER): [RefCard(RefEntry("finding", OUTSIDE, "F-07", "Other project"))],
        },
        links={
            ME.user_id: [
                Link(uid(730), "doc", DOC, "variant", "source", dst_id=VARIANT),
                Link(uid(731), "claim", CLAIM, "paper", "about", dst_id=PAPER),
            ]
        },
        excerpts={(ME.user_id, PAPER, "s-1-p2"): Excerpt("We gate the loss.", 3)},
    )


async def test_search_covers_every_kind_and_only_this_project(refs: ResearchRefs) -> None:
    assert {(e.kind, e.ref) for e in await refs.search(ME, SCOPE, "")} == {
        (e.kind, e.ref) for e in ENTRIES
    }
    assert [e.ref for e in await refs.search(ME, SCOPE, " f-01 ")] == ["F-01"]
    assert [e.kind for e in await refs.search(ME, SCOPE, "gated")] == ["paper"]
    assert [e.kind for e in await refs.search(ME, SCOPE, "tail", ["variant"])] == ["variant"]
    # A name in the title comes before the same word in a description.
    assert [e.ref for e in await refs.search(ME, SCOPE, "tail", ["idea", "finding"])] == [
        "tail",
        "F-01",
    ]
    for query in ("F-07", "Elsewhere", "%", "' OR true --"):
        assert await refs.search(ME, SCOPE, query) == []


async def test_references_resolve_with_the_paragraph(refs: ResearchRefs) -> None:
    raws = ["F-01", "tail/v1", PART, f"paper:{PAPER}#gone", f"paper:{HIDDEN}#s-1-p2", "F-07", "D-9"]
    asked = [ref for raw in raws if (ref := parse_ref(raw)) is not None]
    found = await refs.resolve(ME, SCOPE, asked)
    assert [row.raw for row in found] == raws
    assert [row.entry.id if row.entry else None for row in found] == [
        FIND,
        VARIANT,
        PAPER,
        PAPER,
        None,
        None,
        None,
    ]
    cuts = [row.excerpt.text if row.excerpt else None for row in found]
    assert cuts == [None, None, "We gate the loss.", None, None, None, None]


async def test_connections_are_seen_from_both_ends(refs: ResearchRefs) -> None:
    async def around(kind, key):
        card = await refs.card(ME, SCOPE, kind, key)
        return tuple(
            [(r.entry.kind, r.entry.id, r.rel) for r in rows] for rows in (card.out, card.into)
        )

    assert await around("finding", FIND) == (
        [("paper", PAPER, "mentions"), ("variant", VARIANT, "mentions")],
        [("doc", DOC, "mentions")],
    )
    assert await around("doc", DOC) == (
        [
            ("baseline", BASE, "mentions"),
            ("finding", FIND, "mentions"),
            ("variant", VARIANT, "source"),
        ],
        [],
    )
    assert await around("paper", PAPER) == (
        [],
        [("claim", CLAIM, "about"), ("finding", FIND, "mentions")],
    )
    assert (await around("variant", VARIANT))[1] == [
        ("doc", DOC, "source"),
        ("finding", FIND, "mentions"),
    ]
    card = await refs.card(ME, SCOPE, "finding", FIND)
    assert card.body == FINDING_TEXT
    assert card.out[0].anchor == "s-1-p2"


async def test_other_projects_and_owners_are_not_found(refs: ResearchRefs) -> None:
    for scope, kind, key in (
        (SCOPE, "finding", OUTSIDE),
        (SCOPE, "claim", FIND),
        (SCOPE, "paper", uid(799)),
        (OTHER, "finding", FIND),
    ):
        with pytest.raises(ResearchNotFound):
            await refs.card(ME, scope, kind, key)
    with pytest.raises(InvalidResearch):
        await refs.search(THEM, SCOPE, "")
    with pytest.raises(InvalidResearch):
        await refs.resolve(THEM, SCOPE, [])
    with pytest.raises(InvalidResearch):
        await refs.card(THEM, SCOPE, "finding", FIND)


@pytest.mark.integration
async def test_runs_boards_reports_and_old_versions(refs_db: Database) -> None:
    refs = PostgresResearchRefs(refs_db)
    boards = PostgresBoardStore(refs_db)
    await boards.save_board(ME, Board(BOARD, SCOPE, "主表", {}, BASE), NOW)
    first = Snapshot(OLD, SCOPE, "G-01", "figure", {"title": "消融"}, (), "d" * 64)
    await boards.save_snapshot(ME, first, NOW)
    await boards.save_snapshot(
        ME, replace(first, id=SNAP, input_hash="e" * 64), LATER, previous_id=OLD
    )
    async with refs_db.tenant_transaction(ME) as conn:
        await conn.execute(
            """INSERT INTO public.research_runs(owner_kind,owner_id,experiment_id,variant_id,
                end_note,updated_at) VALUES ('user',$1,$2,$3,'见 [[C-01]]',$4)
            ON CONFLICT (owner_id,owner_kind,experiment_id) DO UPDATE
              SET variant_id=excluded.variant_id,end_note=excluded.end_note""",
            ME.user_id,
            RUN,
            VARIANT,
            NOW,
        )
        await conn.execute(
            """INSERT INTO public.research_reports(owner_kind,owner_id,id,scope_id,period_start,
                period_end,template_version,body,sources,created_at)
            VALUES ('user',$1,$2,$3,$4,$5,1,'本周 [[G-01]]',$6::jsonb,$5)""",
            ME.user_id,
            REPORT,
            SCOPE,
            NOW,
            LATER,
            [str(FIND)],
        )
    # The newest version of a figure stands for its code.
    [figure] = await refs.search(ME, SCOPE, "G-01", ["snapshot"])
    assert (figure.id, figure.title) == (SNAP, "消融")
    into = (await refs.card(ME, SCOPE, "variant", VARIANT)).into
    assert ("run", RUN, "run_of") in {(r.entry.kind, r.entry.id, r.rel) for r in into}
    into = (await refs.card(ME, SCOPE, "baseline", BASE)).into
    assert ("board", BOARD, "compares") in {(r.entry.kind, r.entry.id, r.rel) for r in into}
    report = await refs.card(ME, SCOPE, "report", REPORT)
    assert {(r.entry.kind, r.entry.id) for r in report.out} == {
        ("finding", FIND),
        ("snapshot", SNAP),
    }
    run = await refs.card(ME, SCOPE, "run", RUN)
    assert ("claim", CLAIM) in {(r.entry.kind, r.entry.id) for r in run.out}
    for kind, key in (("board", BOARD), ("snapshot", SNAP)):
        assert (await refs.card(ME, SCOPE, kind, key)).entry.id == key


@pytest.mark.integration
async def test_claims_take_papers_of_this_project_only(refs_db: Database) -> None:
    store = PostgresFindingStore(refs_db)
    claim = Claim(uid(740), SCOPE, "C-02", "record", str(HIDDEN), "", "别的项目")
    with pytest.raises(FindingNotFound):
        await store.save_claim(ME, claim, NOW)


@pytest.mark.integration
async def test_bots_see_what_mentions_an_object(refs_db: Database) -> None:
    lookup = PostgresResearchLookup(refs_db)
    rows = await lookup.lookup(ME, SCOPE, "research.backlinks", key=FIND, query="finding")
    assert [(row.kind, row.id, row.rel) for row in rows] == [("doc", DOC, "mentions")]
    papers = await lookup.lookup(ME, SCOPE, "research.search", query="gated")
    assert [(row.kind, row.id) for row in papers] == [("paper", PAPER)]
