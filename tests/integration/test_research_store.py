"""Archive contract including concurrent per-project numbering."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_fakes import InMemoryResearchStore
from mantle.substrate.research_protocol import (
    Idea,
    InvalidResearch,
    Link,
    Repo,
    ResearchConflict,
    ResearchInUse,
    ResearchNotFound,
    ResearchStore,
    Variant,
)

ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
SCOPE = f"user:{OWNER}/project:study"
NOW = datetime(2026, 12, 19, tzinfo=UTC)


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 71000 + n)


@pytest.fixture
async def archive_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for stmt in (
                "DELETE FROM public.research_ideas WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_links WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_repos WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_counters WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(stmt, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def archive(request: pytest.FixtureRequest) -> ResearchStore:
    if request.param == "postgres":
        return PostgresResearchStore(request.getfixturevalue("archive_db"))
    return InMemoryResearchStore()


async def test_archive_edit_links_and_isolation(archive: ResearchStore) -> None:
    idea = await archive.save_idea(ME, Idea(uid(1), SCOPE, "vision", "Vision"), NOW)
    assert await archive.ideas(ME, SCOPE) == [idea]
    with pytest.raises(ResearchConflict):
        await archive.save_idea(ME, replace(idea, id=uid(2)), NOW)
    edited = await archive.save_idea(ME, replace(idea, status="active"), NOW, expected=1)
    assert edited.version == 2 and await archive.get_idea(ME, idea.id) == edited
    with pytest.raises(ResearchConflict):
        await archive.save_idea(ME, idea, NOW, expected=1)
    draft = Variant(uid(3), idea.id, "v1", "Model", config={"lr": 0.01})
    with pytest.raises(InvalidResearch):
        await archive.save_variant(ME, replace(draft, code_refs=({"commit": "HEAD"},)), NOW)
    v = await archive.save_variant(ME, draft, NOW)
    assert await archive.get_variant(ME, v.id) == v
    assert await archive.variants(ME, idea.id) == [v]
    repo = await archive.save_repo(ME, Repo(uid(4), SCOPE, "train", None, "/src"), NOW)
    assert await archive.repos(ME, SCOPE) == [repo]
    link = await archive.add_link(
        ME, Link(uid(5), "variant", v.id, "idea", "source", dst_id=idea.id), NOW
    )
    assert await archive.add_link(ME, replace(link, id=uid(6)), NOW) == link
    assert await archive.links(ME, dst_id=idea.id) == [link]
    assert await archive.links(THEM, src_id=v.id) == []
    assert await archive.ideas(THEM) == [] and await archive.repos(THEM) == []
    assert await archive.variants(THEM, idea.id) == []
    with pytest.raises(ResearchNotFound):
        await archive.get_idea(THEM, idea.id)
    with pytest.raises(ResearchNotFound):
        await archive.save_variant(THEM, draft, NOW)
    with pytest.raises(ResearchNotFound):
        await archive.get_variant(THEM, v.id)
    with pytest.raises(ResearchNotFound):
        await archive.save_repo(THEM, repo, NOW, expected=1)
    with pytest.raises(ResearchNotFound):
        await archive.delete_link(THEM, link.id)
    await archive.delete_link(ME, link.id)
    assert await archive.links(ME, src_id=v.id) == []


async def test_deleting_takes_links_along_and_leaves_what_was_derived(
    archive: ResearchStore,
) -> None:
    idea = await archive.save_idea(ME, Idea(uid(21), SCOPE, "drop", "Drop"), NOW)
    first = await archive.save_variant(ME, Variant(uid(22), idea.id, "v1", "One"), NOW)
    child = await archive.save_variant(
        ME, Variant(uid(23), idea.id, "v2", "Two", parent_id=first.id), NOW
    )
    await archive.add_link(
        ME, Link(uid(24), "variant", first.id, "idea", "source", dst_id=idea.id), NOW
    )
    for call in (archive.delete_variant(THEM, first.id, 1), archive.delete_idea(THEM, idea.id, 1)):
        with pytest.raises(ResearchNotFound):
            await call
    for call in (archive.delete_variant(ME, first.id, 9), archive.delete_idea(ME, idea.id, 9)):
        with pytest.raises(ResearchConflict):
            await call
    await archive.delete_variant(ME, first.id, 1)
    with pytest.raises(ResearchNotFound):
        await archive.get_variant(ME, first.id)
    assert await archive.links(ME, dst_id=idea.id) == []
    left = await archive.get_variant(ME, child.id)
    assert left.parent_id is None
    busy = await archive.save_variant(
        ME, replace(left, status="queued"), NOW, expected=left.version
    )
    with pytest.raises(ResearchInUse):
        await archive.delete_variant(ME, busy.id, busy.version)
    with pytest.raises(ResearchInUse):
        await archive.delete_idea(ME, idea.id, 1)
    free = await archive.save_variant(ME, replace(busy, status="done"), NOW, expected=busy.version)
    await archive.delete_idea(ME, idea.id, 1)
    assert await archive.ideas(ME, SCOPE) == [] and await archive.variants(ME, idea.id) == []
    with pytest.raises(ResearchNotFound):
        await archive.get_variant(ME, free.id)


async def test_numbering_is_atomic_per_project_kind_and_owner(archive: ResearchStore) -> None:
    values = await asyncio.gather(*(archive.next_code(ME, SCOPE, "F") for _ in range(12)))
    assert sorted(values) == list(range(1, 13))
    assert await archive.next_code(ME, SCOPE, "C") == 1
    assert await archive.next_code(ME, SCOPE + "2", "F") == 1
    assert await archive.next_code(THEM, SCOPE, "F") == 1
