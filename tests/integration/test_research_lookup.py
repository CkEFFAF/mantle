"""R-12 archive reads use an active project and typed endpoints, never just an object id."""

from collections.abc import AsyncIterator
from dataclasses import replace

import asyncpg
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import group_db as group_db
from test_research_store import ME, NOW, SCOPE, THEM, uid
from test_research_store import archive_db as archive_db

from mantle.substrate.database import Database
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_lookup import PostgresResearchLookup
from mantle.substrate.research_lookup_fakes import InMemoryResearchLookup
from mantle.substrate.research_lookup_protocol import ResearchEntry, ResearchLookup
from mantle.substrate.research_protocol import Idea, Link, ResearchNotFound, Variant

OTHER = SCOPE + "2"
CLOSED = SCOPE + "3"
IDEA = ResearchEntry("idea", uid(310), "vision", "Vision", "idea", "loss curve")
VARIANT = ResearchEntry("variant", uid(311), "v1", "Model", "idea", "loss improved", IDEA.id)
FINDING = ResearchEntry("finding", uid(312), "F-01", "Recall", "open", "loss: " + "a " * 220)
CLAIM = ResearchEntry("claim", uid(312), "C-01", "Claim", "unverified", "loss changed")
DOC = ResearchEntry("doc", uid(313), "D-01", "Notes", "domain", "loss by class")
OUTSIDE = ResearchEntry("idea", uid(314), "outside", "Other", "idea", "loss hidden")
PRIVATE = ResearchEntry("idea", uid(315), "hidden", "/private/file", "idea", "password=do-not-leak")
EXTRA = [
    ResearchEntry("idea", uid(350 + i), f"extra-{i}", "More", "idea", "counted") for i in range(33)
]
LINKS = [
    Link(uid(320), "variant", VARIANT.id, "idea", "source", dst_id=IDEA.id),
    Link(uid(321), "idea", OUTSIDE.id, "idea", "source", dst_id=IDEA.id),
    Link(uid(322), "idea", IDEA.id, "idea", "source", dst_id=OUTSIDE.id),
    Link(uid(323), "claim", VARIANT.id, "idea", "source", dst_id=IDEA.id),
    Link(uid(324), "variant", VARIANT.id, "finding", "mentions", dst_id=FINDING.id),
]


@pytest.fixture
async def lookup_db(
    archive_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    store = PostgresResearchStore(archive_db)
    owner = ME.user_id
    try:
        async with archive_db.tenant_transaction(ME) as conn:
            for scope in (SCOPE, OTHER, CLOSED):
                await conn.execute(
                    """INSERT INTO public.scopes(id,owner_kind,owner_id,kind,status)
                    VALUES ($1,'user',$2,'project',$3)""",
                    scope,
                    owner,
                    "archived" if scope == CLOSED else "active",
                )
            await conn.execute(
                """INSERT INTO public.research_findings
                (owner_kind,owner_id,id,scope_id,code,kind,title,body,status,created_at,updated_at)
                VALUES('user',$1,$2,$3,'F-01','result','Recall',$4,'open',$5,$5)""",
                owner,
                FINDING.id,
                SCOPE,
                FINDING.summary,
                NOW,
            )
            await conn.execute(
                """INSERT INTO public.research_claims
                (owner_kind,owner_id,id,scope_id,code,paper_kind,paper_id,statement,status,note,created_at,updated_at)
                VALUES('user',$1,$2,$3,'C-01','library','ref','Claim','unverified',$4,$5,$5)""",
                owner,
                CLAIM.id,
                SCOPE,
                CLAIM.summary,
                NOW,
            )
            for idx, scope in enumerate((SCOPE, OTHER)):
                entry = uid(330 + idx)
                await conn.execute(
                    """INSERT INTO public.library_items
                    (owner_kind,owner_id,id,scope_id,name,kind,url,tags,trust,provenance,version,created_at,updated_at)
                    VALUES ('user',$1,$2,$3,'Notes','link','https://example.test/private','{}','untrusted','{}',1,$4,$4)""",
                    owner,
                    entry,
                    scope,
                    NOW,
                )
                await conn.execute(
                    """INSERT INTO public.research_docs
                    (owner_kind,owner_id,id,scope_id,entry_id,code,kind,summary,revised_at,created_at)
                    VALUES('user',$1,$2,$3,$4,$5,'domain',$6,$7,$7)""",
                    owner,
                    DOC.id if not idx else uid(335),
                    SCOPE,
                    entry,
                    f"D-0{idx + 1}",
                    DOC.summary,
                    NOW,
                )
        for row in [IDEA, PRIVATE, OUTSIDE, *EXTRA]:
            scope = OTHER if row == OUTSIDE else SCOPE
            await store.save_idea(
                ME, Idea(row.id, scope, row.code, row.title, origin=row.summary), NOW
            )
        await store.save_variant(
            ME,
            Variant(
                VARIANT.id,
                IDEA.id,
                "v1",
                "Model",
                change_summary=VARIANT.summary,
                config={"path": "/private/training", "value": "unlisted"},
            ),
            NOW,
        )
        for link in LINKS:
            await store.add_link(ME, link, NOW)
        yield archive_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for stmt in (
                "DELETE FROM public.research_findings WHERE owner_id=%s",
                "DELETE FROM public.research_claims WHERE owner_id=%s",
                "DELETE FROM public.library_items WHERE owner_id=%s",
            ):
                conn.execute(stmt, (owner,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def lookup(request: pytest.FixtureRequest) -> ResearchLookup:
    if request.param == "postgres":
        return PostgresResearchLookup(request.getfixturevalue("lookup_db"))
    archive = InMemoryResearchLookup()
    archive.active.update({(ME.user_id, SCOPE), (ME.user_id, OTHER)})
    archive.entries[ME.user_id, SCOPE] = [IDEA, VARIANT, FINDING, CLAIM, DOC, PRIVATE, *EXTRA]
    archive.entries[ME.user_id, OTHER] = [OUTSIDE]
    archive.links[ME.user_id] = LINKS
    return archive


async def test_project_projection_and_search(lookup: ResearchLookup) -> None:
    assert await lookup.lookup(ME, SCOPE, "research.ideas") == [
        IDEA,
        replace(PRIVATE, title="", summary=""),
        *EXTRA[:28],
    ]
    assert await lookup.lookup(ME, SCOPE, "research.idea", key=IDEA.id) == [IDEA, VARIANT]
    assert await lookup.lookup(ME, SCOPE, "research.variant", key=VARIANT.id) == [VARIANT]
    assert await lookup.lookup(ME, SCOPE, "research.search", query="LOSS") == [
        CLAIM,
        DOC,
        replace(FINDING, summary=FINDING.summary[:320]),
        IDEA,
        VARIANT,
    ]
    assert await lookup.lookup(ME, SCOPE, "research.search", query="counted") == EXTRA[:30]
    for query in ("unlisted", "private", "do-not-leak", "%", "_", "' OR true --"):
        assert await lookup.lookup(ME, SCOPE, "research.search", query=query) == []


async def test_backlinks_require_same_scope_and_an_unambiguous_type(lookup: ResearchLookup) -> None:
    async def links(key, kind=None):
        return await lookup.lookup(ME, SCOPE, "research.backlinks", key=key, query=kind)

    assert await links(IDEA.id) == [replace(VARIANT, rel="source")]
    assert await links(VARIANT.id) == []
    assert await links(FINDING.id, "finding") == [replace(VARIANT, rel="mentions")]
    assert await links(CLAIM.id, "claim") == []
    for key, kind in [
        (OUTSIDE.id, None),
        (FINDING.id, None),
        (IDEA.id, "variant"),
        (IDEA.id, "bad"),
    ]:
        with pytest.raises(ResearchNotFound):
            await links(key, kind)


async def test_project_and_tenant_isolation(lookup: ResearchLookup) -> None:
    for operation, args in [
        ("research.ideas", {}),
        ("research.idea", {"key": IDEA.id}),
        ("research.variant", {"key": VARIANT.id}),
        ("research.search", {"query": "loss"}),
        ("research.backlinks", {"key": IDEA.id}),
    ]:
        for ctx, scope in [(THEM, SCOPE), (ME, CLOSED), (ME, SCOPE + "/task:x"), (ME, SCOPE + "4")]:
            with pytest.raises(ResearchNotFound):
                await lookup.lookup(ctx, scope, operation, **args)
    for operation, args in [
        ("research.idea", {"key": OUTSIDE.id}),
        ("research.variant", {"key": IDEA.id}),
        ("research.ideas", {"query": "x"}),
        ("research.idea", {}),
        ("research.search", {"query": " "}),
        ("research.search", {"query": "q" * 201}),
        ("research.backlinks", {"key": "bad"}),
        ("research.search", {"query": "\0"}),
        ("research.queue.submit", {}),
    ]:
        with pytest.raises(ResearchNotFound):
            await lookup.lookup(ME, SCOPE, operation, **args)


@pytest.mark.integration
async def test_uses_existing_tenant_transaction(lookup_db: Database) -> None:
    async with lookup_db.unit_of_work(ME) as work:
        assert await PostgresResearchLookup(lookup_db).lookup(
            ME, SCOPE, "research.variant", key=VARIANT.id, work=work
        ) == [VARIANT]
        # A concurrent project archive must wait for this transaction's final
        # authorization check. NOWAIT avoids depending on scheduling or sleeps.
        with pytest.raises(asyncpg.LockNotAvailableError):
            async with lookup_db.tenant_transaction(ME) as conn:
                await conn.fetchval(
                    "SELECT id FROM public.scopes WHERE owner_id=$1 AND id=$2 FOR UPDATE NOWAIT",
                    ME.user_id,
                    SCOPE,
                )
    async with lookup_db.tenant_transaction(ME) as conn:
        await conn.execute(
            "UPDATE public.scopes SET status='archived' WHERE owner_id=$1 AND id=$2",
            ME.user_id,
            SCOPE,
        )
    with pytest.raises(ResearchNotFound):
        await PostgresResearchLookup(lookup_db).lookup(ME, SCOPE, "research.ideas")
