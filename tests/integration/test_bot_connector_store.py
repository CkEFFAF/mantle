"""Bot connector storage and the populated 0093/0094 migration round trip."""

import asyncio
from collections.abc import AsyncIterator
from uuid import UUID

import asyncpg
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ALICE, BOB, ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from psycopg.types.json import Jsonb

from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bot_connectors import PostgresBotConnectorStore
from mantle.substrate.bot_connectors_protocol import (
    BotConnectorConflict,
    BotConnectorNotFound,
    InvalidBotConnector,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import Event, EventDraft
from mantle.substrate.protocol import UnitOfWork

pytestmark = pytest.mark.integration
OWNER = TenantContext(ALICE)
STRANGER = TenantContext(BOB, group_ids=(ALICE,))
OWN_BOT, OTHER_BOT, OWN_CONNECTOR, OTHER_CONNECTOR = (
    UUID(int=n) for n in (94_021, 94_022, 94_023, 94_024)
)
FIRST, SECOND, THIRD, FOURTH = (UUID(int=n) for n in (94_025, 94_026, 94_027, 94_028))


def _seed(urls: DatabaseUrls) -> None:
    at = SystemClock().now()
    catalog = [
        {"name": name, "description": name, "input_schema_hash": "a" * 64}
        for name in ("lookup", "search", "send")
    ]
    policy = {
        "lookup": {"enabled": True, "action_class": "read"},
        "search": {"enabled": True, "action_class": "read"},
        "send": {"enabled": False},
    }
    with psycopg.connect(psycopg_url(urls.admin)) as conn:
        for owner, bot, connector in (
            (ALICE, OWN_BOT, OWN_CONNECTOR),
            (BOB, OTHER_BOT, OTHER_CONNECTOR),
        ):
            root = f"user:{owner}"
            conn.execute(
                "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) "
                "VALUES (%s,'user',%s,'user') ON CONFLICT (id) DO NOTHING",
                (root, owner),
            )
            conn.execute(
                """
                INSERT INTO public.bots(
                    id,owner_kind,owner_id,slug,name,avatar_color,role,scope_id,
                    permission_mode,created_at,updated_at
                ) VALUES (%s,'user',%s,'grant-test','Test','#123456','assistant@1',%s,'{}',%s,%s)
                """,
                (bot, owner, root, at, at),
            )
            conn.execute(
                """
                INSERT INTO public.connectors(
                    owner_kind,owner_id,id,name,url,auth_kind,tools,tool_policy,status,
                    created_at,updated_at
                ) VALUES ('user',%s,%s,'Grant fixture','https://mcp.example.test','none',
                          %s,%s,'ok',%s,%s)
                """,
                (owner, connector, Jsonb(catalog), Jsonb(policy), at, at),
            )


@pytest.fixture
async def grant_database(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    _seed(migrated_database)
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield db
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.connectors WHERE id=ANY(%s)",
                ([OWN_CONNECTOR, OTHER_CONNECTOR],),
            )
            conn.execute("DELETE FROM public.bots WHERE id=ANY(%s)", ([OWN_BOT, OTHER_BOT],))
            conn.execute(
                "DELETE FROM public.events WHERE type='bot.connector.changed' "
                "AND payload->>'bot_id'=ANY(%s)",
                ([str(OWN_BOT), str(OTHER_BOT)],),
            )


async def test_owner_boundary_for_every_grant_operation(grant_database: Database) -> None:
    events = PostgresEventLog(grant_database, SystemClock())
    grants = PostgresBotConnectorStore(grant_database, events)
    row = await grants.put(
        OWNER,
        OWN_BOT,
        OWN_CONNECTOR,
        grant_id=FIRST,
        tools=("search", "lookup"),
        connector_version=1,
        if_grant_id=None,
    )
    assert row.tools == ("lookup", "search")
    assert await grants.list(OWNER, OWN_BOT) == [row]
    assert await grants.get(OWNER, OWN_BOT, OWN_CONNECTOR) == row
    assert not await grants.list(STRANGER, OWN_BOT)
    assert await grants.get(STRANGER, OWN_BOT, OWN_CONNECTOR) is None
    for bot, connector in ((OWN_BOT, OTHER_CONNECTOR), (OTHER_BOT, OWN_CONNECTOR)):
        with pytest.raises(BotConnectorNotFound):
            await grants.put(
                STRANGER,
                bot,
                connector,
                grant_id=SECOND,
                tools=(),
                connector_version=1,
                if_grant_id=None,
            )
    with pytest.raises(BotConnectorNotFound):
        await grants.delete(STRANGER, OWN_BOT, OWN_CONNECTOR, if_grant_id=FIRST)
    async with grant_database.tenant_transaction(STRANGER) as conn:
        assert not await conn.fetch("SELECT * FROM public.bot_connectors")
    # The SQL policy rejects fabricated owners and the FK rejects a mixed-owner link,
    # independent of repository predicates.
    statement = """
        INSERT INTO public.bot_connectors(owner_id,owner_kind,bot_id,connector_id,grant_id,tools)
        VALUES ($1,'user',$2,$3,$4,'{}')
    """
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with grant_database.tenant_transaction(STRANGER) as conn:
            await conn.execute(statement, ALICE, OWN_BOT, OWN_CONNECTOR, SECOND)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        async with grant_database.tenant_transaction(STRANGER) as conn:
            await conn.execute(statement, BOB, OTHER_BOT, OWN_CONNECTOR, SECOND)
    assert await grants.list(OWNER, OWN_BOT) == [row]
    other = await grants.put(
        STRANGER,
        OTHER_BOT,
        OTHER_CONNECTOR,
        grant_id=SECOND,
        tools=(),
        connector_version=1,
        if_grant_id=None,
    )
    assert await grants.list(STRANGER, OTHER_BOT) == [other]
    assert await grants.get(OWNER, OTHER_BOT, OTHER_CONNECTOR) is None
    assert [
        event.payload for event in await events.list(OWNER, types={"bot.connector.changed"})
    ] == [
        {
            "bot_id": str(OWN_BOT),
            "connector_id": str(OWN_CONNECTOR),
            "grant_id": str(FIRST),
            "operation": "created",
        }
    ]


async def test_connector_version_and_grant_identity_serialize_writes(
    grant_database: Database,
) -> None:
    grants = PostgresBotConnectorStore(
        grant_database, PostgresEventLog(grant_database, SystemClock())
    )
    await grants.put(
        OWNER,
        OWN_BOT,
        OWN_CONNECTOR,
        grant_id=FIRST,
        tools=(),
        connector_version=1,
        if_grant_id=None,
    )
    with pytest.raises(BotConnectorConflict):
        await grants.put(
            OWNER,
            OWN_BOT,
            OWN_CONNECTOR,
            grant_id=FIRST,
            tools=("lookup",),
            connector_version=1,
            if_grant_id=FIRST,
        )
    outcomes = await asyncio.gather(
        *(
            grants.put(
                OWNER,
                OWN_BOT,
                OWN_CONNECTOR,
                grant_id=key,
                tools=("lookup",),
                connector_version=1,
                if_grant_id=FIRST,
            )
            for key in (SECOND, THIRD)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, BotConnectorConflict) for outcome in outcomes) == 1
    row = await grants.get(OWNER, OWN_BOT, OWN_CONNECTOR)
    assert row is not None and row.grant_id in {SECOND, THIRD}
    async with grant_database.tenant_transaction(OWNER) as conn:
        await conn.execute(
            "UPDATE public.connectors SET version=version+1, tool_policy='{}' "
            "WHERE owner_id=$1 AND id=$2",
            ALICE,
            OWN_CONNECTOR,
        )
    with pytest.raises(BotConnectorConflict):
        await grants.put(
            OWNER,
            OWN_BOT,
            OWN_CONNECTOR,
            grant_id=FOURTH,
            tools=(),
            connector_version=1,
            if_grant_id=row.grant_id,
        )
    with pytest.raises(InvalidBotConnector):
        await grants.put(
            OWNER,
            OWN_BOT,
            OWN_CONNECTOR,
            grant_id=FOURTH,
            tools=("lookup",),
            connector_version=2,
            if_grant_id=row.grant_id,
        )
    await grants.delete(OWNER, OWN_BOT, OWN_CONNECTOR, if_grant_id=row.grant_id)
    replacement = await grants.put(
        OWNER,
        OWN_BOT,
        OWN_CONNECTOR,
        grant_id=FOURTH,
        tools=(),
        connector_version=2,
        if_grant_id=None,
    )
    with pytest.raises(BotConnectorConflict):
        await grants.delete(OWNER, OWN_BOT, OWN_CONNECTOR, if_grant_id=row.grant_id)
    assert await grants.get(OWNER, OWN_BOT, OWN_CONNECTOR) == replacement


async def test_grant_and_audit_event_roll_back_together(grant_database: Database) -> None:
    class AuditFailure(RuntimeError):
        pass

    class FailingLog(PostgresEventLog):
        async def append(
            self, ctx: TenantContext | None, event: EventDraft, *, uow: UnitOfWork | None = None
        ) -> Event:
            await super().append(ctx, event, uow=uow)
            raise AuditFailure

    events = PostgresEventLog(grant_database, SystemClock())
    live = PostgresBotConnectorStore(grant_database, events)
    faulty = PostgresBotConnectorStore(grant_database, FailingLog(grant_database, SystemClock()))
    original = await live.put(
        OWNER,
        OWN_BOT,
        OWN_CONNECTOR,
        grant_id=FIRST,
        tools=(),
        connector_version=1,
        if_grant_id=None,
    )
    with pytest.raises(AuditFailure):
        await faulty.put(
            OWNER,
            OWN_BOT,
            OWN_CONNECTOR,
            grant_id=SECOND,
            tools=("lookup",),
            connector_version=1,
            if_grant_id=FIRST,
        )
    with pytest.raises(AuditFailure):
        await faulty.delete(OWNER, OWN_BOT, OWN_CONNECTOR, if_grant_id=FIRST)
    assert await live.get(OWNER, OWN_BOT, OWN_CONNECTOR) == original
    visible = await events.list(OWNER, types={"bot.connector.changed"})
    assert [event.payload["operation"] for event in visible] == ["created"]


async def _write_grant(urls: DatabaseUrls, grant_id: UUID) -> None:
    db = await Database.open(urls.app, min_size=1, max_size=1)
    try:
        grants = PostgresBotConnectorStore(db, PostgresEventLog(db, SystemClock()))
        assert not await grants.list(OWNER, OWN_BOT)
        created = await grants.put(
            OWNER,
            OWN_BOT,
            OWN_CONNECTOR,
            grant_id=grant_id,
            tools=("lookup",),
            connector_version=1,
            if_grant_id=None,
        )
        assert await grants.get(OWNER, OWN_BOT, OWN_CONNECTOR) == created
    finally:
        await db.close()


async def test_populated_0094_0095_preserves_http_and_grants(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as urls:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", urls.owner)
        command.upgrade(config, "0094")
        _seed(urls)
        await _write_grant(urls, FIRST)
        for revision in ("0095", "0094", "0095"):
            if revision == "0094":
                command.downgrade(config, revision)
            else:
                command.upgrade(config, revision)
            with psycopg.connect(psycopg_url(urls.admin)) as conn:
                assert conn.execute(
                    "SELECT version_num FROM public.alembic_version"
                ).fetchone() == (revision,)
                assert conn.execute(
                    "SELECT c.transport,c.url,b.grant_id FROM public.connectors c "
                    "JOIN public.bot_connectors b ON b.connector_id=c.id AND b.owner_id=c.owner_id "
                    "WHERE c.owner_id=%s AND c.id=%s",
                    (ALICE, OWN_CONNECTOR),
                ).fetchone() == ("http", "https://mcp.example.test", FIRST)


async def test_populated_0093_0094_round_trip(
    database_urls: DatabaseUrls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as urls:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", urls.owner)
        command.upgrade(config, "0093")
        _seed(urls)
        command.upgrade(config, "0094")
        await _write_grant(urls, FIRST)
        command.downgrade(config, "0093")
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            assert conn.execute("SELECT to_regclass('public.bot_connectors')").fetchone() == (None,)
            assert conn.execute(
                "SELECT id FROM public.bots WHERE id=%s AND owner_id=%s", (OWN_BOT, ALICE)
            ).fetchone() == (OWN_BOT,)
            assert conn.execute(
                "SELECT version FROM public.connectors WHERE id=%s AND owner_id=%s",
                (OWN_CONNECTOR, ALICE),
            ).fetchone() == (1,)
        command.upgrade(config, "0094")
        await _write_grant(urls, SECOND)
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            assert conn.execute("SELECT version_num FROM public.alembic_version").fetchone() == (
                "0094",
            )
