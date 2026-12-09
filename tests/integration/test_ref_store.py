"""Run the reference and pin contract against the fake and PostgreSQL stores."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.protocol import Owner
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.refs_fakes import InMemoryRefStore
from mantle.substrate.refs_protocol import (
    MAX_PINS,
    InvalidRef,
    RefDraft,
    RefForbidden,
    RefNotFound,
    RefStore,
)
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import Scope, ScopeStore

ALICE = UUID(int=2201)
BOB = UUID(int=2202)
LAB = UUID(int=2203)
LAB_ROOT = f"group:{LAB}"
ALICE_ROOT = f"user:{ALICE}"
WRITER = TenantContext(ALICE, (LAB,), (LAB,))
READER = TenantContext(BOB, (LAB,), ())
OUTSIDER = TenantContext(UUID(int=2204))
URL = "https://arxiv.org/abs/2401.00001"


@dataclass(slots=True)
class Stores:
    refs: RefStore
    scopes: ScopeStore
    events: EventLog
    clock: FakeClock

    def draft(self, number: int, scope: str, target: str = URL) -> RefDraft:
        return RefDraft(UUID(int=number), scope, "url", target, {"title": target})


@pytest.fixture
async def ref_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(
            "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
            "VALUES (%s, 'group', %s, 'group')",
            (LAB_ROOT, LAB),
        )
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield db
    finally:
        await db.close()
        owners = [ALICE, BOB, LAB, OUTSIDER.user_id]
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.pins WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.refs WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) "
                "AND parent_id IS NOT NULL",
                (owners,),
            )
            conn.execute("DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("ref_db")
        events = PostgresEventLog(db, clock)
        return Stores(PostgresRefStore(db, events), PostgresScopeStore(db, events), events, clock)
    memory = InMemoryEventLog(clock)
    now = clock.now()
    lab = Scope(LAB_ROOT, Owner.group(LAB), "group", None, None, "active", {}, now, now)
    scopes = InMemoryScopeStore(memory, (lab,))
    return Stores(InMemoryRefStore(memory, scopes), scopes, memory, clock)


async def test_refs_belong_to_their_scope_owner(stores: Stores) -> None:
    now = stores.clock.now()
    project = await stores.scopes.create(WRITER, ALICE_ROOT, "project", "p", None, now)
    mine = await stores.refs.create(WRITER, stores.draft(2210, project.id), now)
    shared = await stores.refs.create(WRITER, stores.draft(2211, LAB_ROOT), now)
    assert mine.owner == Owner.user(ALICE) and shared.owner == Owner.group(LAB)
    assert await stores.refs.get(READER, shared.id) == shared
    assert await stores.refs.get(READER, mine.id) is None
    with pytest.raises(RefForbidden):
        await stores.refs.create(READER, stores.draft(2212, LAB_ROOT), now)
    with pytest.raises(RefNotFound):
        await stores.refs.create(OUTSIDER, stores.draft(2213, project.id), now)
    assert [ref.id for ref in await stores.refs.backlinks(WRITER, "url", URL)] == [
        shared.id,
        mine.id,
    ]
    assert [ref.id for ref in await stores.refs.backlinks(READER, "url", URL)] == [shared.id]
    assert [ref.id for ref in await stores.refs.get_many(READER, (mine.id, shared.id))] == [
        shared.id
    ]
    with pytest.raises(InvalidRef):
        await stores.refs.get_many(WRITER, ())


async def test_pins_order_and_limits(stores: Stores) -> None:
    now = stores.clock.now()
    await stores.scopes.roots(WRITER, now)
    first = await stores.refs.create(WRITER, stores.draft(2220, LAB_ROOT), now)
    second = await stores.refs.create(WRITER, stores.draft(2221, LAB_ROOT, URL + "v2"), now)
    personal = await stores.refs.create(WRITER, stores.draft(2222, ALICE_ROOT), now)
    await stores.refs.pin(WRITER, LAB_ROOT, first.id, 5, now)
    await stores.refs.pin(WRITER, LAB_ROOT, second.id, 1, now + timedelta(seconds=1))
    moved = await stores.refs.pin(WRITER, LAB_ROOT, first.id, 0, now + timedelta(seconds=2))
    assert moved.position == 0 and moved.created_at == now
    assert [pin.ref.id for pin in await stores.refs.pins(READER, LAB_ROOT)] == [first.id, second.id]
    with pytest.raises(RefNotFound):
        await stores.refs.pin(WRITER, LAB_ROOT, personal.id, 0, now)
    with pytest.raises(RefForbidden):
        await stores.refs.pin(READER, LAB_ROOT, first.id, 0, now)
    with pytest.raises(InvalidRef):
        await stores.refs.pin(WRITER, LAB_ROOT, first.id, 1000, now)
    with pytest.raises(RefNotFound):
        await stores.refs.pins(OUTSIDER, LAB_ROOT)
    await stores.refs.unpin(WRITER, LAB_ROOT, second.id)
    with pytest.raises(RefNotFound):
        await stores.refs.unpin(WRITER, LAB_ROOT, second.id)
    for number in range(MAX_PINS - 1):
        extra = await stores.refs.create(
            WRITER, stores.draft(2300 + number, LAB_ROOT, f"{URL}#{number}"), now
        )
        await stores.refs.pin(WRITER, LAB_ROOT, extra.id, 10, now)
    with pytest.raises(InvalidRef):
        await stores.refs.pin(WRITER, LAB_ROOT, second.id, 0, now)
    events = await stores.events.list(READER, types={"ref.pinned", "ref.unpinned"}, limit=200)
    assert [event.type for event in events[:3]] == ["ref.pinned", "ref.pinned", "ref.unpinned"]
