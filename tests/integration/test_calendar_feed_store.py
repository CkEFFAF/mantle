"""Calendar feed store contract: fake and PostgreSQL (0056)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.tenancy import TenantContext
from mantle.substrate.calendar_feeds import PostgresFeedStore, feed_identity
from mantle.substrate.calendar_feeds_fakes import InMemoryFeedStore
from mantle.substrate.calendar_feeds_protocol import FeedStore
from mantle.substrate.database import Database

ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 19, 2, tzinfo=UTC)


@pytest.fixture
async def feed_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.daily_calendar_feeds WHERE owner_id=ANY(%s::uuid[])",
                ([OWNER, STRANGER],),
            )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> FeedStore:
    if request.param == "postgres":
        return PostgresFeedStore(request.getfixturevalue("feed_db"))
    return InMemoryFeedStore()


async def test_one_active_feed_rotation_and_isolation(store: FeedStore) -> None:
    assert await store.active(ME) is None
    first = await store.rotate(ME, UUID(int=1), b"a" * 32, NOW)
    second = await store.rotate(ME, UUID(int=2), b"b" * 32, NOW)
    assert (await store.active(ME)) == second and first.id != second.id
    assert await store.active(THEM) is None
    await store.touch(THEM, second.id, NOW)  # another account cannot touch it
    assert (await store.active(ME)).last_used_at is None  # type: ignore[union-attr]
    await store.touch(ME, second.id, NOW + timedelta(minutes=1))
    assert (await store.active(ME)).last_used_at == NOW + timedelta(minutes=1)  # type: ignore[union-attr]
    assert not await store.revoke(THEM, NOW)
    assert await store.active(ME) is not None
    assert await store.revoke(ME, NOW) and await store.active(ME) is None


@pytest.mark.integration
async def test_identity_finds_only_active_feeds(feed_db: Database) -> None:
    store = PostgresFeedStore(feed_db)
    old = await store.rotate(ME, UUID(int=11), b"a" * 32, NOW)
    new = await store.rotate(ME, UUID(int=12), b"b" * 32, NOW)
    assert await feed_identity(feed_db, old.id) is None
    assert await feed_identity(feed_db, new.id) == (OWNER, b"b" * 32)
    await store.revoke(ME, NOW)
    assert await feed_identity(feed_db, new.id) is None
    assert await feed_identity(feed_db, UUID(int=99)) is None
