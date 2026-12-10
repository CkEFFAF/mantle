"""Run the scope tree contract against the fake and PostgreSQL stores."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.protocol import Owner
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import (
    InvalidScope,
    Scope,
    ScopeChanges,
    ScopeExists,
    ScopeForbidden,
    ScopeNotFound,
    ScopeStore,
)

ALICE = UUID(int=1901)
BOB = UUID(int=1902)
LAB = UUID(int=1903)
LAB_ROOT = f"group:{LAB}"
ALICE_ROOT = f"user:{ALICE}"
WRITER = TenantContext(ALICE, (LAB,), (LAB,))
READER = TenantContext(BOB, (LAB,), ())
OUTSIDER = TenantContext(UUID(int=1904))


@dataclass(slots=True)
class Scopes:
    store: ScopeStore
    events: EventLog
    clock: FakeClock


@pytest.fixture
async def scope_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(
            "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) VALUES (%s, 'group', %s, 'group')",
            (LAB_ROOT, LAB),
        )
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield db
    finally:
        await db.close()
        owners = [ALICE, BOB, LAB, OUTSIDER.user_id]
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) AND parent_id IS NOT NULL "
                "AND id LIKE '%%/%%/%%'",
                (owners,),
            )
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) AND parent_id IS NOT NULL",
                (owners,),
            )
            conn.execute("DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def scopes(request: pytest.FixtureRequest) -> Scopes:
    clock = FakeClock(SystemClock().now())
    ids = UUID7Source(clock)
    if request.param == "postgres":
        db = request.getfixturevalue("scope_db")
        events = PostgresEventLog(db, clock)
        return Scopes(PostgresScopeStore(db, events, ids), events, clock)
    memory = InMemoryEventLog(clock)
    now = clock.now()
    lab = Scope(LAB_ROOT, Owner.group(LAB), "group", None, None, "active", {}, now, now)
    return Scopes(InMemoryScopeStore(memory, (lab,), ids=ids), memory, clock)


async def test_roots_include_the_personal_root_and_group_roots(scopes: Scopes) -> None:
    now = scopes.clock.now()
    roots = await scopes.store.roots(WRITER, now)
    assert [scope.id for scope in roots if scope.id in (ALICE_ROOT, LAB_ROOT)] == [
        LAB_ROOT,
        ALICE_ROOT,
    ]
    assert all(scope.owner.id in (ALICE, LAB) or scope.owner.kind == "global" for scope in roots)
    again = await scopes.store.roots(WRITER, now + timedelta(minutes=1))
    assert [s.created_at for s in again if s.id == ALICE_ROOT] == [now]
    assert LAB_ROOT not in [scope.id for scope in await scopes.store.roots(OUTSIDER, now)]


async def test_projects_and_tasks_nest_under_writable_roots(scopes: Scopes) -> None:
    now = scopes.clock.now()
    project = await scopes.store.create(WRITER, ALICE_ROOT, "project", "thesis", "Thesis", now)
    assert project.id == f"{ALICE_ROOT}/project:thesis" and project.owner == Owner.user(ALICE)
    task = await scopes.store.create(WRITER, project.id, "task", "chapter-1", None, now)
    assert task.parent_id == project.id
    with pytest.raises(ScopeExists):
        await scopes.store.create(WRITER, ALICE_ROOT, "project", "thesis", None, now)
    for kind, slug, parent in (
        ("task", "loose", ALICE_ROOT),
        ("project", "Bad_Slug", ALICE_ROOT),
        ("domain", "inner", project.id),
    ):
        with pytest.raises(InvalidScope):
            await scopes.store.create(WRITER, parent, kind, slug, None, now)  # type: ignore[arg-type]
    children = await scopes.store.children(WRITER, ALICE_ROOT)
    assert [scope.id for scope in children] == [project.id]
    with pytest.raises(ScopeNotFound):
        await scopes.store.children(OUTSIDER, ALICE_ROOT)
    assert await scopes.store.get(OUTSIDER, project.id) is None
    events = await scopes.events.list(WRITER, types={"scope.created"})
    assert [event.scope_id for event in events] == [project.id, task.id]


async def test_group_viewers_read_but_cannot_change(scopes: Scopes) -> None:
    now = scopes.clock.now()
    project = await scopes.store.create(WRITER, LAB_ROOT, "project", "survey", "Survey", now)
    assert project.owner == Owner.group(LAB)
    assert (await scopes.store.get(READER, project.id)) == project
    with pytest.raises(ScopeForbidden):
        await scopes.store.create(READER, LAB_ROOT, "project", "other", None, now)
    with pytest.raises(ScopeForbidden):
        await scopes.store.update(READER, project.id, ScopeChanges(title="Mine"), now)
    with pytest.raises(ScopeNotFound):
        await scopes.store.update(OUTSIDER, project.id, ScopeChanges(title="Mine"), now)

    later = now + timedelta(minutes=1)
    archived = await scopes.store.update(
        WRITER, project.id, ScopeChanges(status="archived", settings={"budget": 3}), later
    )
    assert archived.status == "archived" and archived.settings == {"budget": 3}
    assert archived.title == "Survey" and archived.updated_at == later
    with pytest.raises(InvalidScope):
        await scopes.store.create(WRITER, project.id, "task", "late", None, later)
    with pytest.raises(InvalidScope):
        await scopes.store.update(WRITER, LAB_ROOT, ScopeChanges(status="archived"), later)
    with pytest.raises(InvalidScope):
        await scopes.store.update(
            WRITER, project.id, ScopeChanges(settings={"x": "y" * 17_000}), later
        )
