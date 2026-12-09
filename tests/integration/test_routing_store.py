"""Run the routing profile contract against the fake and PostgreSQL stores."""

from collections.abc import AsyncIterator
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.routing import PostgresRoutingStore
from mantle.substrate.routing_fakes import InMemoryRoutingStore
from mantle.substrate.routing_protocol import ProfileConflict, ProfileNotFound, RoutingStore

ALICE = TenantContext(UUID(int=2901))
BOB = TenantContext(UUID(int=2902))
FIRST = [{"account_id": str(UUID(int=2910)), "model": "sim-chat", "conditions": {}}]
SECOND = [*FIRST, {"account_id": str(UUID(int=2911)), "model": "sim-reasoner"}]


@pytest.fixture
async def routing_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield db
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.routing_profiles WHERE owner_id = ANY(%s::uuid[])",
                ([ALICE.user_id, BOB.user_id],),
            )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> RoutingStore:
    if request.param == "postgres":
        return PostgresRoutingStore(request.getfixturevalue("routing_db"))
    return InMemoryRoutingStore()


async def test_profiles_are_versioned_per_owner(store: RoutingStore) -> None:
    now = SystemClock().now()
    created = await store.put(ALICE, "chat", FIRST, None, now)  # type: ignore[arg-type]
    assert (created.profile, created.version, created.bindings) == ("chat", 1, FIRST)
    with pytest.raises(ProfileConflict) as twice:
        await store.put(ALICE, "chat", FIRST, None, now)  # type: ignore[arg-type]
    assert twice.value.current == 1
    replaced = await store.put(ALICE, "chat", SECOND, 1, now)  # type: ignore[arg-type]
    assert (replaced.version, replaced.bindings) == (2, SECOND)
    with pytest.raises(ProfileConflict) as stale:
        await store.put(ALICE, "chat", FIRST, 1, now)  # type: ignore[arg-type]
    assert stale.value.current == 2
    with pytest.raises(ProfileConflict) as missing:
        await store.put(ALICE, "fast", FIRST, 1, now)  # type: ignore[arg-type]
    assert missing.value.current is None
    await store.put(ALICE, "fast", FIRST, None, now)  # type: ignore[arg-type]
    assert [p.profile for p in await store.profiles(ALICE)] == ["chat", "fast"]

    assert await store.profiles(BOB) == []
    with pytest.raises(ProfileConflict):
        await store.put(BOB, "chat", FIRST, 2, now)  # type: ignore[arg-type]
    with pytest.raises(ProfileNotFound):
        await store.delete(BOB, "chat")
    await store.put(BOB, "chat", FIRST, None, now)  # type: ignore[arg-type]
    await store.delete(ALICE, "chat")
    with pytest.raises(ProfileNotFound):
        await store.delete(ALICE, "chat")
    assert [p.profile for p in await store.profiles(BOB)] == ["chat"]
