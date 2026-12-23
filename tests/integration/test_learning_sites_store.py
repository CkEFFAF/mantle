"""Public snapshots are immutable, tenant scoped and revocable."""

from dataclasses import replace
from datetime import timedelta

import pytest
from test_group_store import OWNER
from test_group_store import group_db as group_db
from test_learning_exam_store import ME, NOW, THEM, uid
from test_learning_exam_store import exam_db as exam_db

from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_content_protocol import Book
from mantle.substrate.learning_protocol import LearningConflict, LearningNotFound, Space
from mantle.substrate.learning_sites import PostgresSiteStore, public_site
from mantle.substrate.learning_sites_fakes import InMemorySiteStore
from mantle.substrate.learning_sites_protocol import Site, SiteStore

BOOK = uid(650)
FIRST = Site(uid(651), BOOK, "firstexample12", {"chapters": ["one"]}, NOW)
SECOND = Site(uid(652), BOOK, "secondexample12", {"chapters": ["two"]}, NOW + timedelta(minutes=1))


async def seed(db: Database) -> None:
    space = await PostgresLearningStore(db).save_space(ME, Space(uid(649), "web", "interview"), NOW)
    await PostgresContentStore(db).save_book(ME, Book(BOOK, space.id, "Book"), NOW)


@pytest.fixture
async def postgres_sites(exam_db: Database) -> PostgresSiteStore:
    db = exam_db
    await seed(db)
    return PostgresSiteStore(db)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def sites(request: pytest.FixtureRequest) -> SiteStore:
    if request.param == "postgres":
        return request.getfixturevalue("postgres_sites")
    store = InMemorySiteStore()
    store.books.add((OWNER, BOOK))
    return store


async def test_only_replace_or_withdraw_reviewed_snapshot(sites: SiteStore) -> None:
    assert await sites.publish(ME, FIRST, expected_slug="") == FIRST
    assert await sites.publication(ME, BOOK) == (1, FIRST.slug)
    assert await sites.publication(THEM, BOOK) == (0, "")
    for stale in ("", "unknownslug1"):
        with pytest.raises(LearningConflict):
            await sites.publish(ME, SECOND, expected_slug=stale)
    assert await sites.publish(ME, SECOND, expected_slug=FIRST.slug) == SECOND
    assert not await sites.revoke(ME, BOOK, NOW, expected_slug=FIRST.slug)
    assert (await sites.sites(ME, BOOK))[0] == SECOND
    assert await sites.revoke(ME, BOOK, NOW, expected_slug=SECOND.slug)
    assert await sites.publication(ME, BOOK) == (2, "")
    with pytest.raises(LearningConflict):
        await sites.publish(
            ME,
            replace(FIRST, id=uid(663), slug="stalepreview1"),
            expected_slug="",
            expected_count=0,
        )


async def test_replace_conflict_and_revoke(sites: SiteStore) -> None:
    assert await sites.publish(ME, FIRST) == FIRST
    assert await sites.sites(THEM, BOOK) == []
    assert not await sites.revoke(THEM, BOOK, NOW)
    with pytest.raises(LearningNotFound):
        await sites.publish(THEM, SECOND)
    assert await sites.publish(ME, SECOND) == SECOND
    with pytest.raises(LearningConflict):
        await sites.publish(ME, replace(FIRST, id=uid(653)))
    assert await sites.sites(ME, BOOK) == [SECOND, replace(FIRST, revoked_at=SECOND.published_at)]
    assert await sites.revoke(ME, BOOK, SECOND.published_at)
    assert not await sites.revoke(ME, BOOK, SECOND.published_at)


@pytest.mark.integration
async def test_public_function_only_serves_live_snapshots(exam_db: Database) -> None:
    await seed(exam_db)
    store = PostgresSiteStore(exam_db)
    await store.publish(ME, FIRST)
    assert await public_site(exam_db, FIRST.slug) == (FIRST.manifest, NOW)
    await store.publish(ME, SECOND)
    assert await public_site(exam_db, FIRST.slug) is None
    assert await public_site(exam_db, SECOND.slug) == (SECOND.manifest, SECOND.published_at)
    await store.revoke(ME, BOOK, SECOND.published_at)
    assert await public_site(exam_db, SECOND.slug) is None
