"""The W-08 audit contract and PostgreSQL append-only and partition boundaries."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from test_group_store import OWNER, STRANGER, VIEWER
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.groups_protocol import GroupRole
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.memory_access_log import PostgresMemoryAccessLog
from mantle.substrate.memory_access_log_fakes import InMemoryMemoryAccessLog
from mantle.substrate.memory_access_log_protocol import (
    AccessActor,
    AccessContext,
    AccessEntry,
    AccessFilter,
    AccessForbidden,
    AccessGroupNotFound,
    MemoryAccessLog,
)
from mantle.substrate.protocol import Owner, UnitOfWork

GROUP = UUID(int=8901)
MEMORY = UUID(int=8902)
BOT = UUID(int=8903)
NOW = datetime(2025, 3, 7, 10, tzinfo=UTC)
PERSONAL = TenantContext(OWNER)
OUTSIDER = TenantContext(STRANGER)
GROUP_OWNER = TenantContext(OWNER, (GROUP,), (GROUP,))
GROUP_VIEWER = TenantContext(VIEWER, (GROUP,))


@dataclass(frozen=True, slots=True)
class Backend:
    store: MemoryAccessLog
    begin: Callable[[TenantContext], AbstractAsyncContextManager[UnitOfWork]]
    revoke: Callable[[], Awaitable[None]]


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def audit_db(request: pytest.FixtureRequest) -> tuple[Database, DatabaseUrls] | None:
    if request.param == "postgres":
        return request.getfixturevalue("group_db"), request.getfixturevalue("migrated_database")
    return None


@pytest.fixture
async def backend(audit_db: tuple[Database, DatabaseUrls] | None) -> AsyncIterator[Backend]:
    if audit_db is None:
        roles: dict[UUID, GroupRole] = {OWNER: "owner", VIEWER: "viewer"}
        memory = InMemoryMemoryAccessLog(
            lambda user, group: roles.get(user) if group == GROUP else None
        )

        async def revoke_fake() -> None:
            roles.pop(VIEWER)

        yield Backend(memory, memory.unit_of_work, revoke_fake)
        return

    db, urls = audit_db
    clock = SystemClock()
    groups = PostgresGroupStore(db, PostgresEventLog(db, clock))
    await groups.create(PERSONAL, GROUP, "Audit fixture", clock.now())
    await groups.set_member(GROUP_OWNER, GROUP, "g18_viewer", "viewer", clock.now())

    async def revoke_postgres() -> None:
        await groups.remove_member(GROUP_OWNER, GROUP, VIEWER, clock.now())

    try:
        yield Backend(PostgresMemoryAccessLog(db), db.unit_of_work, revoke_postgres)
    finally:
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            conn.execute(
                "DELETE FROM public.memory_access_log WHERE owner_id=ANY(%s::uuid[])",
                ([OWNER, STRANGER, GROUP],),
            )


def personal(number: int, at: datetime = NOW) -> AccessEntry:
    return AccessEntry(
        UUID(int=number),
        Owner.user(OWNER),
        at,
        AccessActor("user", OWNER),
        "read",
        (MEMORY,),
        f"user:{OWNER}/project:lab",
        AccessContext("run", UUID(int=8904)),
    )


async def test_page_filters_and_keyset_cover_equal_timestamps(backend: Backend) -> None:
    store = backend.store
    one, two, old = personal(8911), personal(8912), personal(8913, NOW - timedelta(days=1))
    for entry in (one, two, old):
        await store.append(PERSONAL, entry)
    filters = AccessFilter(actor=OWNER, op="read", memory_id=MEMORY, start=NOW)
    assert await store.page(PERSONAL, filters, limit=1) == [two]
    assert await store.page(PERSONAL, filters, before=(two.at, two.id)) == [one]
    assert await store.page(PERSONAL, AccessFilter(end=NOW)) == [old]
    assert not await store.page(PERSONAL, AccessFilter(actor=VIEWER))
    assert not await store.page(PERSONAL, AccessFilter(op="forget"))
    assert not await store.page(PERSONAL, AccessFilter(memory_id=BOT))
    assert not await store.page(OUTSIDER, AccessFilter())
    with pytest.raises(AccessForbidden):
        await store.append(OUTSIDER, one)


async def test_group_owner_and_current_members_have_different_visibility(backend: Backend) -> None:
    store = backend.store
    human = AccessEntry(
        UUID(int=8914), Owner.group(GROUP), NOW, AccessActor("user", OWNER), "write"
    )
    bot = AccessEntry(
        UUID(int=8915), Owner.group(GROUP), NOW, AccessActor("member_bot", BOT, VIEWER), "read"
    )
    await store.append(GROUP_OWNER, human)
    await store.append(GROUP_VIEWER, bot)
    page = AccessFilter(group_id=GROUP)
    assert await store.page(GROUP_OWNER, page) == [bot, human]
    assert await store.page(GROUP_VIEWER, page) == [bot]
    assert await store.page(GROUP_OWNER, AccessFilter(actor=VIEWER, group_id=GROUP)) == [bot]
    assert await store.page(GROUP_OWNER, AccessFilter(actor=BOT, group_id=GROUP)) == [bot]
    with pytest.raises(AccessForbidden):
        await store.append(GROUP_VIEWER, human)
    for ctx in (OUTSIDER, TenantContext(STRANGER, (GROUP,)), PERSONAL):
        with pytest.raises(AccessGroupNotFound):
            await store.page(ctx, page)
        with pytest.raises(AccessForbidden):
            await store.append(ctx, bot)

    await backend.revoke()
    with pytest.raises(AccessGroupNotFound):
        await store.page(GROUP_VIEWER, page)
    with pytest.raises(AccessForbidden):
        await store.append(GROUP_VIEWER, bot)
    assert await store.page(GROUP_OWNER, page) == [bot, human]


async def test_append_uses_callers_transaction(backend: Backend) -> None:
    row = personal(8916)
    with pytest.raises(RuntimeError, match="undo"):
        async with backend.begin(PERSONAL) as work:
            await backend.store.append(PERSONAL, row, work=work)
            assert await backend.store.page(PERSONAL, AccessFilter(), work=work) == [row]
            raise RuntimeError("undo")
    assert not await backend.store.page(PERSONAL, AccessFilter())


@pytest.mark.integration
async def test_append_only_grants_and_partition_retention(
    group_db: Database, migrated_database: DatabaseUrls
) -> None:
    now = SystemClock().now()
    old = datetime(2000, 1, 15, tzinfo=UTC)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("""
            CREATE TABLE public.memory_access_log_2000_01 PARTITION OF public.memory_access_log
            FOR VALUES FROM ('2000-01-01+00') TO ('2000-02-01+00');
            ALTER TABLE public.memory_access_log_2000_01 OWNER TO mantle_maintenance;
        """)
    try:
        store = PostgresMemoryAccessLog(group_db)
        for row in (
            personal(8917, old),
            personal(8918, old + timedelta(days=40)),
            personal(8919, now),
        ):
            await store.append(PERSONAL, row)
        for query in (
            "UPDATE public.memory_access_log SET decision='deny'",
            "DELETE FROM public.memory_access_log",
            "TRUNCATE public.memory_access_log",
            "SELECT * FROM public.memory_access_log_default",
            "SELECT admin.rotate_memory_access_partitions()",
        ):
            async with group_db.tenant_transaction(PERSONAL) as conn:
                try:
                    await conn.execute(query)
                except asyncpg.InsufficientPrivilegeError:
                    continue
                pytest.fail(f"Application role could execute {query}")
        await PostgresJobQueue(group_db, kinds=()).maintain_memory_access_partitions()
        assert [row.id for row in await store.page(PERSONAL, AccessFilter())] == [UUID(int=8919)]
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            assert conn.execute(
                "SELECT to_regclass('public.memory_access_log_2000_01'),"
                " NOT has_schema_privilege('mantle_maintenance', 'public', 'CREATE')"
            ).fetchone() == (None, True)
            assert conn.execute(
                "SELECT tableoid::regclass::text FROM public.memory_access_log WHERE id=%s",
                (UUID(int=8919),),
            ).fetchone() == (f"memory_access_log_{now:%Y_%m}",)
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DROP TABLE IF EXISTS public.memory_access_log_2000_01")
            conn.execute("DELETE FROM public.memory_access_log WHERE owner_id=%s", (OWNER,))


@pytest.mark.integration
def test_0089_downgrade_and_reupgrade(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as urls:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", urls.owner)
        command.upgrade(config, "0089")
        command.downgrade(config, "0088")
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            assert conn.execute(
                "SELECT to_regclass('public.memory_access_log'),"
                " to_regprocedure('admin.maintain_memory_access_partitions()')"
            ).fetchone() == (None, None)
        command.upgrade(config, "0089")
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            assert (
                conn.execute(
                    "SELECT count(*) FROM pg_inherits WHERE inhparent='public.memory_access_log'::regclass"
                ).fetchone()[0]
                >= 9
            )
