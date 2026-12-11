"""Run the record contract against the fake and PostgreSQL stores."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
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
from mantle.core.trust import origin
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.protocol import Owner, UnitOfWork
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.records_protocol import (
    InvalidRecord,
    Predicate,
    Record,
    RecordConflict,
    RecordDraft,
    RecordForbidden,
    RecordNotFound,
    RecordQuery,
    RecordStore,
    jsonpath_filter,
)
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import Scope, ScopeChanges, ScopeStore

ALICE = UUID(int=2001)
BOB = UUID(int=2002)
LAB = UUID(int=2003)
LAB_ROOT = f"group:{LAB}"
ALICE_ROOT = f"user:{ALICE}"
WRITER = TenantContext(ALICE, (LAB,), (LAB,))
READER = TenantContext(BOB, (LAB,), ())
OUTSIDER = TenantContext(UUID(int=2004))


@dataclass(slots=True)
class Stores:
    records: RecordStore
    scopes: ScopeStore
    events: EventLog
    clock: FakeClock
    work: Callable[[TenantContext], AbstractAsyncContextManager[UnitOfWork]]

    async def project(self) -> str:
        scope = await self.scopes.create(
            WRITER, ALICE_ROOT, "project", "thesis", None, self.clock.now()
        )
        return scope.id


@pytest.fixture
async def record_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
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
            conn.execute("DELETE FROM public.records WHERE owner_id = ANY(%s::uuid[])", (owners,))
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
    ids = UUID7Source(clock)
    if request.param == "postgres":
        db = request.getfixturevalue("record_db")
        events = PostgresEventLog(db, clock)
        return Stores(
            PostgresRecordStore(db, events),
            PostgresScopeStore(db, events, ids),
            events,
            clock,
            db.unit_of_work,
        )
    memory = InMemoryEventLog(clock)
    now = clock.now()
    lab = Scope(LAB_ROOT, Owner.group(LAB), "group", None, None, "active", {}, now, now)
    scopes = InMemoryScopeStore(memory, (lab,), ids=ids)
    return Stores(scopes.records, scopes, memory, clock, memory.unit_of_work)


def _draft(number: int, scope: str, record_type: str = "note", **body: object) -> RecordDraft:
    return RecordDraft(UUID(int=number), scope, record_type, body or {"text": "Idea\nmore"})  # type: ignore[arg-type]


async def test_create_validates_and_versions_records(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    note = await stores.records.create(WRITER, _draft(2010, project), now)
    assert note.title == "Idea" and note.version == 1 and note.owner == Owner.user(ALICE)
    assert note.body == {"text": "Idea\nmore", "tags": []}
    for draft in (
        _draft(2011, project, "unknown", text="x"),
        _draft(2012, project, "note", text=""),
        _draft(2013, project, "todo", text="x", extra=1),
    ):
        with pytest.raises(InvalidRecord):
            await stores.records.create(WRITER, draft, now)
    with pytest.raises(RecordNotFound):
        await stores.records.create(OUTSIDER, _draft(2014, project), now)

    later = now + timedelta(minutes=1)
    edited = await stores.records.update(WRITER, note.id, {"text": "Better idea"}, 1, later)
    assert edited.version == 2 and edited.title == "Better idea" and edited.updated_at == later
    with pytest.raises(RecordConflict) as conflict:
        await stores.records.update(WRITER, note.id, {"text": "Stale"}, 1, later)
    assert conflict.value.current == 2
    history = await stores.records.history(WRITER, note.id)
    assert [(v.version, v.title) for v in history] == [(2, "Better idea"), (1, "Idea")]
    assert await stores.records.get(OUTSIDER, note.id) is None
    with pytest.raises(RecordNotFound):
        await stores.records.history(OUTSIDER, note.id)
    events = [
        event
        for event in await stores.events.list(WRITER, types={"record.created", "record.updated"})
        if event.payload["record_id"] == str(note.id)
    ]
    assert [e.type for e in events] == ["record.created", "record.updated"]
    assert events[0].scope_id == project and events[0].payload["record_id"] == str(note.id)


async def test_record_versions_and_events_keep_their_own_source(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    human = origin("user", f"user:{ALICE}")
    agent = origin("agent", f"token:{UUID(int=2015)}")
    note = await stores.records.create(
        WRITER,
        RecordDraft(UUID(int=2016), project, "note", {"text": "Draft"}, "trusted", human),
        now,
    )
    updated = await stores.records.update(
        WRITER, note.id, {"text": "Imported draft"}, 1, now, trust="untrusted", provenance=agent
    )
    edited = await stores.records.update(
        WRITER, note.id, {"text": "Edited draft"}, 2, now, trust="trusted", provenance=human
    )
    history = await stores.records.history(WRITER, note.id)
    expected = [("trusted", human), ("untrusted", agent), ("untrusted", human)]
    assert [(row.trust, row.provenance) for row in reversed(history)] == expected
    events = [
        event
        for event in await stores.events.list(WRITER, scope_id=project)
        if event.payload.get("record_id") == str(note.id)
    ]
    assert [(event.trust, event.provenance) for event in events] == expected
    assert updated.trust == edited.trust == "untrusted"


async def test_group_records_follow_group_roles(stores: Stores) -> None:
    now = stores.clock.now()
    todo = await stores.records.create(
        WRITER, _draft(2020, LAB_ROOT, "todo", text="Order GPUs"), now
    )
    assert todo.owner == Owner.group(LAB)
    assert (await stores.records.get(READER, todo.id)) == todo
    with pytest.raises(RecordForbidden):
        await stores.records.create(READER, _draft(2021, LAB_ROOT, "todo", text="Mine"), now)
    with pytest.raises(RecordForbidden):
        await stores.records.update(READER, todo.id, {"text": "Mine"}, 1, now)
    with pytest.raises(RecordForbidden):
        await stores.records.delete(READER, todo.id)
    with pytest.raises(RecordNotFound):
        await stores.records.delete(OUTSIDER, todo.id)
    await stores.records.delete(WRITER, todo.id)
    assert await stores.records.get(WRITER, todo.id) is None


async def test_queries_filter_by_scope_type_and_body(stores: Stores) -> None:
    project = await stores.project()
    task = await stores.scopes.create(WRITER, project, "task", "ch1", None, stores.clock.now())
    made = []
    for number, scope, record_type, body in (
        (2030, project, "todo", {"text": "a", "done": True, "tags": ["gpu"]}),
        (2031, project, "todo", {"text": "b", "done": False, "tags": ["cpu"]}),
        (2032, task.id, "todo", {"text": "c", "done": False, "tags": ["gpu"]}),
        (2033, project, "note", {"text": "d", "tags": ["gpu"]}),
    ):
        stores.clock.advance(timedelta(seconds=1))
        made.append(
            await stores.records.create(
                WRITER, RecordDraft(UUID(int=number), scope, record_type, body), stores.clock.now()
            )
        )

    async def ids(query: RecordQuery) -> list[int]:
        return [record.id.int for record in await stores.records.query(WRITER, query)]

    assert await ids(RecordQuery(project, types=("note", "todo"))) == [2033, 2031, 2030]
    assert await ids(RecordQuery(project, descendants=True, types=("todo",))) == [
        2032,
        2031,
        2030,
    ]
    open_gpu = (
        Predicate(path=["done"], op="eq", value=False),
        Predicate(path=["tags"], op="contains", value="gpu"),
    )
    assert await ids(RecordQuery(project, descendants=True, where=open_gpu)) == [2032]
    either = (Predicate(path=["text"], op="in", value=["a", "d"]),)
    assert await ids(RecordQuery(project, where=either)) == [2033, 2030]
    later = (Predicate(path=["text"], op="ge", value="b"),)
    assert await ids(RecordQuery(project, where=later)) == [2033, 2031]
    page = await stores.records.query(WRITER, RecordQuery(project, limit=1))
    rest = RecordQuery(project, types=("note", "todo"), before=(page[0].updated_at, page[0].id))
    assert await ids(rest) == [2031, 2030]
    with pytest.raises(RecordNotFound):
        await stores.records.query(OUTSIDER, RecordQuery(project))
    with pytest.raises(InvalidRecord):
        await stores.records.query(
            WRITER, RecordQuery(project, where=(Predicate(path=["x"], op="in", value=1),))
        )


async def test_links_stay_within_one_owner(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    paper = await stores.records.create(WRITER, _draft(2040, project), now)
    idea = await stores.records.create(WRITER, _draft(2041, project), now)
    shared = await stores.records.create(WRITER, _draft(2042, LAB_ROOT), now)
    link = await stores.records.link(WRITER, idea.id, "cites", paper.id, now)
    again = await stores.records.link(WRITER, idea.id, "cites", paper.id, now + timedelta(1))
    assert again.created_at == link.created_at
    assert [(x.src_id, x.rel) for x in await stores.records.links(WRITER, paper.id)] == [
        (idea.id, "cites")
    ]
    with pytest.raises(RecordNotFound):
        await stores.records.link(WRITER, idea.id, "cites", shared.id, now)
    with pytest.raises(InvalidRecord):
        await stores.records.link(WRITER, idea.id, "Bad-Rel", paper.id, now)
    with pytest.raises(InvalidRecord):
        await stores.records.link(WRITER, idea.id, "self", idea.id, now)
    await stores.records.unlink(WRITER, idea.id, "cites", paper.id)
    with pytest.raises(RecordNotFound):
        await stores.records.unlink(WRITER, idea.id, "cites", paper.id)
    await stores.records.link(WRITER, idea.id, "cites", paper.id, now)
    await stores.records.delete(WRITER, paper.id)
    assert await stores.records.links(WRITER, idea.id) == []


async def test_project_record_tracks_the_scope_and_rolls_back_with_it(stores: Stores) -> None:
    now = stores.clock.now()
    await stores.scopes.roots(WRITER, now)
    path = f"{ALICE_ROOT}/project:thesis"

    async def abort_project_creation() -> None:
        async with stores.work(WRITER) as unit:
            await stores.scopes.create(
                WRITER, ALICE_ROOT, "project", "thesis", None, now, work=unit
            )
            raise RuntimeError("abort test transaction")

    with pytest.raises(RuntimeError, match="abort test transaction"):
        await abort_project_creation()
    assert await stores.scopes.get(WRITER, path) is None
    assert not await stores.events.list(WRITER, scope_id=path)

    project = await stores.project()
    (record,) = await stores.records.query(WRITER, RecordQuery(project, types=("project",)))
    assert (record.id.version, record.title, record.body) == (
        7,
        "thesis",
        {"title": "thesis", "status": "active"},
    )
    await stores.scopes.update(
        WRITER,
        project,
        ScopeChanges(title="New title", status="archived"),
        now + timedelta(seconds=1),
    )
    versions = await stores.records.history(WRITER, record.id)
    assert [version.version for version in versions] == [2, 1]
    assert versions[0].body == {"title": "New title", "status": "archived"}
    with pytest.raises(RecordForbidden):
        await stores.records.delete(WRITER, record.id)


async def test_concurrent_record_updates_append_only_one_new_version(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    record = await stores.records.create(WRITER, _draft(2050, project), now)
    results = await asyncio.gather(
        stores.records.update(WRITER, record.id, {"text": "First"}, record.version, now),
        stores.records.update(WRITER, record.id, {"text": "Second"}, record.version, now),
        return_exceptions=True,
    )
    (winner,) = [value for value in results if isinstance(value, Record)]
    (conflict,) = [value for value in results if isinstance(value, RecordConflict)]
    assert conflict.current == winner.version == 2
    history = await stores.records.history(WRITER, record.id)
    assert [(version.version, version.body) for version in history] == [
        (winner.version, winner.body),
        (record.version, record.body),
    ]


def test_jsonpath_filter_quotes_keys_and_values() -> None:
    hostile = Predicate(path=["title"], op="eq", value='x" || $.a == "y')
    assert jsonpath_filter([hostile]) == '$."title" == "x\\" || $.a == \\"y"'
    assert jsonpath_filter([]) is None
    with pytest.raises(InvalidRecord):
        jsonpath_filter([Predicate(path=["a"], op="eq", value=float("nan"))])
    with pytest.raises(ValueError):
        Predicate(path=['a"b'], op="eq", value=1)


async def test_text_search_handles_chinese_and_mixed_terms(stores: Stores) -> None:
    project = await stores.project()
    now = stores.clock.now()
    vector = await stores.records.create(
        WRITER, _draft(2050, project, "note", text="我们用向量数据库存储嵌入"), now
    )
    other = await stores.records.create(
        WRITER, _draft(2051, project, "note", text="数据清洗在 CPU 上运行"), now
    )
    found = await stores.records.query(WRITER, RecordQuery(project, text="向量数据库"))
    assert [record.id for record in found] == [vector.id]
    mixed = await stores.records.query(WRITER, RecordQuery(project, text="CPU 运行"))
    assert [record.id for record in mixed] == [other.id]
    assert [r.id for r in await stores.records.search(WRITER, "嵌入")] == [vector.id]
    assert await stores.records.search(OUTSIDER, "嵌入") == []
    with pytest.raises(InvalidRecord):
        await stores.records.search(WRITER, " ")
