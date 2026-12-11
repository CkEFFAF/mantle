"""Event log, transactional visibility, and metadata-only outbox contracts."""

import asyncio
from collections.abc import AsyncIterator

import asyncpg
import psycopg
import pytest
from conftest import ALICE, ALICE_ROOT, BOB, BOB_ROOT, TEAM, TEAM_ROOT, DatabaseUrls, psycopg_url
from psycopg import sql

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database, asyncpg_dsn
from mantle.substrate.events import PostgresEventLog, PostgresOutbox
from mantle.substrate.events_fakes import InMemoryEventLog, InMemoryOutbox
from mantle.substrate.events_protocol import (
    EventActor,
    EventDraft,
    EventLog,
    EventPosition,
    ForbiddenEventOwner,
    Outbox,
)
from mantle.substrate.protocol import InvalidUnitOfWork, Owner

ALICE_CONTEXT = TenantContext(ALICE, group_ids=(TEAM,))
BOB_CONTEXT = TenantContext(BOB)
ALICE_EVENT = EventDraft(
    owner=Owner.user(ALICE), actor=EventActor("user", ALICE), type="user.registered", payload={}
)
BOB_EVENT = EventDraft(
    owner=Owner.user(BOB), actor=EventActor("user", BOB), type="user.registered", payload={}
)


def _clear_events(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


@pytest.fixture
async def event_database(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    _clear_events(migrated_database)
    database = await Database.open(migrated_database.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()
        _clear_events(migrated_database)


@pytest.fixture
def event_clock() -> FakeClock:
    return FakeClock(SystemClock().now())


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest, event_clock: FakeClock) -> tuple[EventLog, Outbox]:
    if request.param == "postgres":
        database = request.getfixturevalue("event_database")
        return PostgresEventLog(database, event_clock), PostgresOutbox(database)
    log = InMemoryEventLog(event_clock)
    return log, InMemoryOutbox(log)


async def test_log_filters_pages_and_preserves_tenant_event_metadata(
    stores: tuple[EventLog, Outbox], event_clock: FakeClock
) -> None:
    log, _ = stores
    first = await log.append(ALICE_CONTEXT, ALICE_EVENT)
    scoped = await log.append(
        ALICE_CONTEXT,
        EventDraft(
            owner=Owner.user(ALICE),
            actor=EventActor("user", ALICE),
            type="user.registered",
            payload={"user_id": str(ALICE)},
            scope_id=ALICE_ROOT,
        ),
    )
    bob = await log.append(BOB_CONTEXT, BOB_EVENT)

    assert first.ts == event_clock.now()
    assert scoped.owner == Owner.user(ALICE)
    assert scoped.actor == EventActor("user", ALICE)
    assert scoped.payload == {"user_id": str(ALICE)}
    assert [entry.id for entry in await log.list(ALICE_CONTEXT, limit=1)] == [first.id]
    assert [entry.id for entry in await log.list(ALICE_CONTEXT, after=first.id)] == [scoped.id]
    assert [entry.id for entry in await log.list(ALICE_CONTEXT, scope_id=ALICE_ROOT)] == [scoped.id]
    assert await log.list(BOB_CONTEXT, scope_id=ALICE_ROOT) == []
    assert [entry.id for entry in await log.list(BOB_CONTEXT)] == [bob.id]
    assert await log.list(BOB_CONTEXT, types={"user.registered"}) == [bob]
    assert await log.list(BOB_CONTEXT, types={"user.verified"}) == []


async def test_provenance_survives_replay_and_stays_metadata_only(
    stores: tuple[EventLog, Outbox],
) -> None:
    log, outbox = stores
    source = {"kind": "agent", "ref": f"user:{ALICE}"}
    draft = EventDraft(
        Owner.user(ALICE),
        EventActor("user", ALICE, "pat"),
        "user.registered",
        {},
        provenance={**source, "extra": "fixture content"},
    )
    event = await log.append(ALICE_CONTEXT, draft)
    (listed,) = await log.list(ALICE_CONTEXT)
    (replayed,) = await outbox.events_since(EventPosition(0, 0))
    assert (event.trust, event.provenance) == ("untrusted", source)
    assert listed == replayed.event == event
    assert not await log.list(BOB_CONTEXT)


@pytest.mark.integration
async def test_legacy_events_do_not_claim_a_missing_source(
    event_database: Database,
    event_clock: FakeClock,
) -> None:
    async with event_database.tenant_transaction(ALICE_CONTEXT) as connection:
        event_id = await connection.fetchval(
            """
            INSERT INTO public.events (ts, owner_kind, owner_id, actor, type, payload)
            VALUES ($1, 'user', $2, $3, 'memory.updated', '{}') RETURNING id
            """,
            event_clock.now(),
            ALICE,
            {"kind": "user", "id": str(ALICE), "via": "session"},
        )
    (event,) = await PostgresEventLog(event_database, event_clock).list(ALICE_CONTEXT)
    (replayed,) = await PostgresOutbox(event_database).events_since(EventPosition(0, 0))
    assert replayed.event == event
    assert (event.trust, event.provenance) == (
        "untrusted",
        {"kind": "unknown", "ref": f"event:{event_id}"},
    )


async def test_personal_and_group_event_writes_require_the_owner_permissions(
    stores: tuple[EventLog, Outbox],
) -> None:
    log, _ = stores
    group = EventDraft(
        owner=Owner.group(TEAM),
        actor=EventActor("user", ALICE),
        type="user.registered",
        payload={},
        scope_id=TEAM_ROOT,
    )
    with pytest.raises(ForbiddenEventOwner):
        await log.append(ALICE_CONTEXT, BOB_EVENT)
    with pytest.raises(ForbiddenEventOwner):
        await log.append(ALICE_CONTEXT, group)
    with pytest.raises(ForbiddenEventOwner):
        await log.append(BOB_CONTEXT, group)
    with pytest.raises(ForbiddenEventOwner):
        await log.append(
            ALICE_CONTEXT,
            EventDraft(Owner.global_(), EventActor("system", None), "user.registered", {}),
        )
    assert await log.list(ALICE_CONTEXT) == []
    assert await log.list(BOB_CONTEXT) == []

    editor = TenantContext(ALICE, group_ids=(TEAM,), group_write_ids=(TEAM,))
    event = await log.append(editor, group)
    assert await log.list(ALICE_CONTEXT) == [event]
    assert await log.list(BOB_CONTEXT) == []


async def test_outbox_exposes_only_metadata_and_advances_each_cursor_monotonically(
    stores: tuple[EventLog, Outbox],
) -> None:
    log, outbox = stores
    alice = await log.append(ALICE_CONTEXT, ALICE_EVENT)
    bob = await log.append(BOB_CONTEXT, BOB_EVENT)
    assert await outbox.cursor("audit.index") == 0
    metadata = await outbox.events_after(0, limit=2)
    assert [(entry.id, entry.owner, entry.scope_id, entry.type) for entry in metadata] == [
        (alice.id, Owner.user(ALICE), None, "user.registered"),
        (bob.id, Owner.user(BOB), None, "user.registered"),
    ]
    assert all(not hasattr(entry, "payload") and not hasattr(entry, "actor") for entry in metadata)
    assert await outbox.events_after(alice.id, limit=1) == metadata[1:]
    await asyncio.gather(
        outbox.advance_cursor("audit.index", bob.id), outbox.advance_cursor("audit.index", alice.id)
    )
    assert await outbox.advance_cursor("audit.index", alice.id) == bob.id
    assert await outbox.cursor("audit.index") == bob.id
    assert await outbox.cursor("audit.secondary") == 0


async def test_in_memory_outbox_only_observes_committed_events(event_clock: FakeClock) -> None:
    log = InMemoryEventLog(event_clock)
    outbox = InMemoryOutbox(log)
    with pytest.raises(RuntimeError, match="undo event"):
        async with log.unit_of_work(ALICE_CONTEXT) as uow:
            pending = await log.append(ALICE_CONTEXT, ALICE_EVENT, uow=uow)
            assert await log.list(ALICE_CONTEXT, uow=uow) == [pending]
            assert await outbox.events_after(0) == []
            raise RuntimeError("undo event")
    assert await log.list(ALICE_CONTEXT) == []
    assert await outbox.events_after(0) == []


@pytest.mark.integration
async def test_postgres_rolls_back_business_write_event_and_notification_together(
    migrated_database: DatabaseUrls, event_database: Database, event_clock: FakeClock
) -> None:
    log = PostgresEventLog(event_database, event_clock)
    outbox = PostgresOutbox(event_database)
    listener = await asyncpg.connect(asyncpg_dsn(migrated_database.app))
    notices: asyncio.Queue[str] = asyncio.Queue()

    def receive(_connection: asyncpg.Connection, _pid: int, _channel: str, payload: str) -> None:
        notices.put_nowait(payload)

    await listener.add_listener("mantle_events", receive)
    scope = f"{ALICE_ROOT}/event-rollback"
    try:
        with pytest.raises(RuntimeError, match="rolled back by caller"):
            async with event_database.unit_of_work(ALICE_CONTEXT) as uow:
                connection = uow.connection_for(event_database, ALICE_CONTEXT)
                await connection.execute(
                    "INSERT INTO public.scopes (id, owner_kind, owner_id, kind, parent_id) "
                    "VALUES ($1, 'user', $2, 'project', $3)",
                    scope,
                    ALICE,
                    ALICE_ROOT,
                )
                rolled_back = await log.append(ALICE_CONTEXT, ALICE_EVENT, uow=uow)
                assert await log.list(ALICE_CONTEXT, uow=uow) == [rolled_back]
                assert await outbox.events_after(0) == []
                raise RuntimeError("rolled back by caller")

        async with event_database.tenant_transaction(ALICE_CONTEXT) as connection:
            assert (
                await connection.fetchval("SELECT id FROM public.scopes WHERE id = $1", scope)
                is None
            )
        assert await outbox.events_after(0) == []
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(notices.get(), timeout=0.15)

        committed = await log.append(ALICE_CONTEXT, ALICE_EVENT)
        assert await asyncio.wait_for(notices.get(), timeout=2) == str(committed.id)
        assert [entry.id for entry in await outbox.events_after(0)] == [committed.id]
    finally:
        await listener.close()


@pytest.mark.integration
async def test_cursor_cannot_skip_an_earlier_event_that_commits_later(
    event_database: Database, event_clock: FakeClock
) -> None:
    """Since revision 0022 a later writer no longer waits; the reader holds back instead."""
    log = PostgresEventLog(event_database, event_clock)
    outbox = PostgresOutbox(event_database)
    start = await outbox.watermark()
    async with event_database.unit_of_work(ALICE_CONTEXT) as uow:
        first = await log.append(ALICE_CONTEXT, ALICE_EVENT, uow=uow)
        second = await asyncio.wait_for(log.append(BOB_CONTEXT, BOB_EVENT), timeout=2)
        assert first.id < second.id
        assert await outbox.events_since(start) == []
    delivered = await outbox.events_since(start)
    assert [stream.event.id for stream in delivered] == [first.id, second.id]


@pytest.mark.integration
async def test_unit_of_work_refuses_a_different_tenant_or_closed_transaction(
    event_database: Database, event_clock: FakeClock
) -> None:
    log = PostgresEventLog(event_database, event_clock)
    async with event_database.unit_of_work(ALICE_CONTEXT) as uow:
        with pytest.raises(InvalidUnitOfWork):
            await log.append(BOB_CONTEXT, BOB_EVENT, uow=uow)
    with pytest.raises(InvalidUnitOfWork):
        await log.append(ALICE_CONTEXT, ALICE_EVENT, uow=uow)


@pytest.mark.integration
def test_event_partitions_are_private_and_outbox_sql_has_a_metadata_only_shape(
    migrated_database: DatabaseUrls,
) -> None:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        leaves = connection.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity "
            "FROM pg_partition_tree('public.events') JOIN pg_class ON pg_class.oid = relid "
            "WHERE isleaf"
        ).fetchall()
        assert len(leaves) == 2
        assert all(
            name.startswith("events_") and enabled and forced for name, enabled, forced in leaves
        )
    with psycopg.connect(psycopg_url(migrated_database.app), autocommit=True) as connection:
        for name, _, _ in leaves:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute(sql.SQL("SELECT id FROM public.{}").format(sql.Identifier(name)))
        for statement in (
            "UPDATE public.events SET payload = '{}'",
            "DELETE FROM public.events",
            "SELECT consumer FROM admin.event_cursors",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute(statement)
        query = connection.execute("SELECT * FROM admin.events_after(0, 20)")
        assert query.description is not None
        assert [item.name for item in query.description] == [
            "id",
            "owner_kind",
            "owner_id",
            "scope_id",
            "type",
        ]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("scope", "event_type", "constraint"),
    [
        (BOB_ROOT, "user.registered", "events_scope_path_check"),
        (f"{ALICE_ROOT}/mtl_pat_synthetic", "user.registered", "events_scope_path_check"),
        (f"{ALICE_ROOT}/project:valid\n", "user.registered", "events_scope_path_check"),
        (ALICE_ROOT, "user.invalid/type", "events_type_shape_check"),
    ],
)
async def test_metadata_rejects_a_foreign_scope_and_malformed_identifiers(
    event_database: Database,
    event_clock: FakeClock,
    scope: str,
    event_type: str,
    constraint: str,
) -> None:
    with pytest.raises(asyncpg.CheckViolationError, match=constraint):
        async with event_database.tenant_transaction(ALICE_CONTEXT) as connection:
            await connection.execute(
                "INSERT INTO public.events "
                "(ts, owner_kind, owner_id, scope_id, actor, type, payload) "
                "VALUES ($1, 'user', $2, $3, '{}', $4, '{}')",
                event_clock.now(),
                ALICE,
                scope,
                event_type,
            )


@pytest.mark.integration
async def test_scope_deletion_retains_the_historical_event_reference(
    event_database: Database, event_clock: FakeClock
) -> None:
    log = PostgresEventLog(event_database, event_clock)
    scope = f"{ALICE_ROOT}/event-history"
    event = EventDraft(
        owner=Owner.user(ALICE),
        actor=EventActor("user", ALICE),
        type="user.registered",
        payload={},
        scope_id=scope,
    )
    async with event_database.unit_of_work(ALICE_CONTEXT) as uow:
        connection = uow.connection_for(event_database, ALICE_CONTEXT)
        await connection.execute(
            "INSERT INTO public.scopes (id, owner_kind, owner_id, kind, parent_id) "
            "VALUES ($1, 'user', $2, 'project', $3)",
            scope,
            ALICE,
            ALICE_ROOT,
        )
        appended = await log.append(ALICE_CONTEXT, event, uow=uow)
    async with event_database.tenant_transaction(ALICE_CONTEXT) as connection:
        assert (
            await connection.execute("DELETE FROM public.scopes WHERE id = $1", scope) == "DELETE 1"
        )
    assert await log.list(ALICE_CONTEXT, scope_id=scope) == [appended]


@pytest.mark.integration
async def test_stream_waits_for_earlier_transactions_and_never_skips(
    event_database: Database, event_clock: FakeClock
) -> None:
    log = PostgresEventLog(event_database, event_clock)
    outbox = PostgresOutbox(event_database)
    start = await outbox.watermark()
    async with event_database.unit_of_work(ALICE_CONTEXT) as slow:
        # The slow writer takes its transaction id and event id first, then commits last.
        early = await log.append(ALICE_CONTEXT, ALICE_EVENT, uow=slow)
        late = await log.append(BOB_CONTEXT, BOB_EVENT)
        assert late.id > early.id
        assert await outbox.events_since(start) == []
    delivered = await outbox.events_since(start)
    assert [stream.event.id for stream in delivered] == [early.id, late.id]
    assert [stream.position for stream in delivered] == sorted(
        stream.position for stream in delivered
    )
    assert delivered[0].event == early
    assert await outbox.events_since(delivered[-1].position) == []
    with pytest.raises(ValueError):
        await outbox.events_since(start, limit=501)
