"""Checked quotes get the project's next number, and connect a text with its sources (0112)."""

import asyncio
import hashlib
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import DEVICE, LATER, ME, NOW, RUN, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db
from test_research_refs import BASE, CLAIM, DOC, ENTRIES, FIND, OTHER, PAPER
from test_research_refs import refs_db as refs_db

from mantle.substrate.database import Database
from mantle.substrate.research_citations import PostgresCitationStore
from mantle.substrate.research_citations_fakes import InMemoryCitationStore
from mantle.substrate.research_citations_protocol import Citation, CitationStore, Material
from mantle.substrate.research_protocol import InvalidResearch
from mantle.substrate.research_refs import PostgresResearchRefs
from mantle.substrate.research_refs_protocol import parse_ref


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> CitationStore:
    if request.param == "postgres":
        return PostgresCitationStore(request.getfixturevalue("refs_db"))
    texts = {"finding": "尾部召回下降，见", "doc": "依据 [[F-01]]", "paper": "We gate the loss."}
    return InMemoryCitationStore(
        {
            (ME.user_id, SCOPE): [
                Material(e, (("s-1-p2" if e.kind == "paper" else "", texts.get(e.kind, e.title)),))
                for e in ENTRIES
            ]
        }
    )


def quote(n: int, words: str = "尾部召回下降", scope: str = SCOPE, **more: object) -> Citation:
    return replace(Citation(uid(900 + n), scope, None, words, NOW, ref="F-01"), **more)  # type: ignore[arg-type]


async def test_numbers_run_through_the_project_and_a_quote_keeps_its_own(
    store: CitationStore,
) -> None:
    first = await store.keep(ME, quote(1))
    second = await store.keep(ME, quote(2, "见"))
    file = quote(3, "x = 1", ref="", path="/w/a.py", line=3, sha256="a" * 64)
    file = replace(file, device_id=DEVICE, device_name="GPU")
    third = await store.keep(ME, file)
    assert [c.number for c in (first, second, third)] == [1, 2, 3]
    assert third == replace(file, number=3)
    again = await store.keep(
        ME, replace(file, id=uid(904), line=5, sha256="b" * 64, checked_at=LATER)
    )
    assert again == replace(third, line=5, sha256="b" * 64, checked_at=LATER)
    # Another project counts for itself, and does not see these.
    assert (await store.keep(ME, quote(5, scope=OTHER))).number == 1
    assert [c.number for c in await store.numbered(ME, SCOPE, [3, 1, 9])] == [1, 3]
    assert [c.id for c in await store.numbered(ME, OTHER, [1, 2, 3])] == [uid(905)]


async def test_whole_files_are_kept_once_and_go_with_their_last_quote(
    store: CitationStore,
) -> None:
    def file(n: int, words: str, text: str, scope: str = SCOPE) -> Citation:
        sha = hashlib.sha256(text.encode()).hexdigest()
        return quote(
            n, words, scope, ref="", path="/w/a.py", device_id=DEVICE, device_name="GPU", sha256=sha
        )

    old, new = "x = 1\ny = 2", "y = 2\n"
    first = await store.keep(ME, file(1, "x = 1", old), text=old)
    second = await store.keep(ME, file(2, "y = 2", old), text=old)
    assert first.kept and second.kept
    assert (await store.copy(ME, SCOPE, 1))[1] == old
    # Quoted again from a changed file: the other quote still needs the older text.
    assert (await store.keep(ME, file(3, "y = 2", new), text=new)).number == 2
    assert [(await store.copy(ME, SCOPE, n))[1] for n in (1, 2)] == [old, new]
    await store.keep(ME, file(4, "x = 1", "x = 1"), text="x = 1")
    again = await store.keep(ME, file(5, "z", old, OTHER))
    assert not again.kept  # The older text went with its last quote.
    assert not (await store.keep(ME, file(6, "nul", "\x00"), text="\x00")).kept
    for scope, number in ((SCOPE, 3), (SCOPE, 9), (OTHER, 2)):
        with pytest.raises(LookupError):
            await store.copy(ME, scope, number)
    theirs = SCOPE.replace(str(ME.user_id), str(THEM.user_id))
    with pytest.raises(LookupError):
        await store.copy(THEM, theirs, 1)
    with pytest.raises(InvalidResearch):
        await store.copy(THEM, SCOPE, 1)


async def test_what_can_be_quoted_from_each_object(store: CitationStore) -> None:
    raws = ("F-01", "D-01", f"paper:{PAPER}#s-1-p2", "F-07", f"paper:{PAPER}")
    refs = [ref for raw in raws if (ref := parse_ref(raw))]
    finding, doc, part, missing, paper = await store.material(ME, SCOPE, refs)
    assert missing is None and finding and doc and part and paper
    assert [m.entry.id for m in (finding, doc, part)] == [FIND, DOC, PAPER]
    assert any("尾部召回下降" in text for _, text in finding.parts)
    assert any("依据 [[F-01]]" in text for _, text in doc.parts)
    assert paper.parts == (("s-1-p2", "We gate the loss."),)


async def test_the_refs_of_a_project_are_listed_by_kind(store: CitationStore) -> None:
    assert await store.listed(ME, SCOPE, ["finding"]) == ["F-01"]
    assert set(await store.listed(ME, SCOPE, ["finding", "doc"])) == {"F-01", "D-01"}
    theirs = SCOPE.replace(str(ME.user_id), str(THEM.user_id))
    assert await store.listed(THEM, theirs, ["finding", "doc"]) == []


async def test_other_owners_are_refused(store: CitationStore) -> None:
    await store.keep(ME, quote(1))
    for call in (
        store.keep(THEM, quote(2)),
        store.numbered(THEM, SCOPE, [1]),
        store.material(THEM, SCOPE, []),
        store.listed(THEM, SCOPE, ["finding"]),
    ):
        with pytest.raises(InvalidResearch):
            await call
    assert await store.numbered(THEM, SCOPE.replace(str(ME.user_id), str(THEM.user_id)), [1]) == []


@pytest.mark.integration
async def test_simultaneous_quotes_get_different_numbers(refs_db: Database) -> None:
    store = PostgresCitationStore(refs_db)
    rows = await asyncio.gather(*(store.keep(ME, quote(n, f"第 {n} 句")) for n in range(8)))
    assert sorted(c.number for c in rows) == list(range(1, 9))
    same = await asyncio.gather(*(store.keep(ME, quote(20 + n, "同一句")) for n in range(4)))
    assert {c.number for c in same} == {9}


@pytest.mark.integration
async def test_a_run_is_quoted_by_the_name_of_its_numbers(refs_db: Database) -> None:
    async with refs_db.tenant_transaction(ME) as conn:
        await conn.execute(
            """INSERT INTO public.research_runs(owner_kind,owner_id,experiment_id,variant_id,
                end_note,updated_at) VALUES ('user',$1,$2,$3,'尾部仍低',$4)
            ON CONFLICT (owner_id,owner_kind,experiment_id) DO UPDATE
              SET variant_id=excluded.variant_id,end_note=excluded.end_note""",
            ME.user_id,
            RUN,
            VARIANT,
            NOW,
        )
        await conn.execute(
            """UPDATE public.experiments SET config='{"optim":{"lr":0.001,"name":"adamw"}}'::jsonb,
                notes='第一次' WHERE id=$1""",
            RUN,
        )
        await conn.executemany(
            """INSERT INTO public.experiment_metrics(owner_kind,owner_id,experiment_id,key,step,
                value,at) VALUES ('user',$1,$2,'val/mR',$3,$4,$5)""",
            [
                (ME.user_id, RUN, s, v, NOW + timedelta(s))
                for s, v in ((1, 0.3), (2, 0.5), (3, 0.4))
            ],
        )
    ref = parse_ref(f"run:{RUN}")
    assert ref
    [run] = await PostgresCitationStore(refs_db).material(ME, SCOPE, [ref])
    assert run and run.values["val/mR"] == (0.4, 0.3, 0.5)
    assert run.values["optim.lr"] == (0.001,)
    texts = [text for _, text in run.parts]
    assert {"第一次", "尾部仍低", "optim.name = adamw"} <= set(texts)


@pytest.mark.integration
async def test_a_mark_in_a_text_connects_it_with_the_source(
    refs_db: Database, migrated_database: DatabaseUrls
) -> None:
    store, refs = PostgresCitationStore(refs_db), PostgresResearchRefs(refs_db)
    await store.keep(ME, quote(1, "He 2016", ref="B-01"))
    await store.keep(ME, quote(2, "We gate", ref=f"paper:{PAPER}#s-1-p2"))
    await store.keep(ME, quote(3, "x", ref="", path="/w/a.py", device_id=DEVICE))
    async with refs_db.tenant_transaction(ME) as conn:
        await conn.execute(
            "UPDATE public.research_claims SET note=$2 WHERE owner_id=$1 AND id=$3",
            ME.user_id,
            "门控有效[^s2]，脚本[^s3]，所以[^推论:s1,s2]。[^9] [^s77]",
            CLAIM,
        )

    async def around(kind, key: UUID):
        card = await refs.card(ME, SCOPE, kind, key)
        return [[(r.entry.id, r.rel, r.anchor) for r in rows] for rows in (card.out, card.into)]

    out, _ = await around("claim", CLAIM)
    assert (BASE, "mentions", "") in out and (PAPER, "mentions", "s-1-p2") in out
    assert (CLAIM, "mentions", "") in (await around("baseline", BASE))[1]
    assert (CLAIM, "mentions", "s-1-p2") in (await around("paper", PAPER))[1]
    # A device that is removed leaves the quote, without a place to open it.
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("DELETE FROM public.devices WHERE id=%s", (DEVICE,))
    [left] = await store.numbered(ME, SCOPE, [3])
    assert left.device_id is None and left.path == "/w/a.py"
