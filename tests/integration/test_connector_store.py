"""W-04 connector contract against the in-memory and PostgreSQL stores."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ALICE, BOB, ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from pydantic import SecretBytes, SecretStr
from test_group_store import group_db as group_db
from test_research_inbox import ME, THEM, queued
from test_research_inbox import notice_db as notice_db

from mantle.auth.credential_cipher import CredentialCipher
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.connectors import PostgresConnectorStore
from mantle.substrate.connectors_fakes import InMemoryConnectorStore
from mantle.substrate.connectors_protocol import (
    Connector,
    ConnectorConflict,
    ConnectorCredentialUnavailable,
    ConnectorDraft,
    ConnectorNotFound,
    ConnectorPatch,
    ConnectorStore,
    ConnectorTool,
    DeviceStdio,
    InvalidConnector,
    ToolPolicy,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.inbox_delivery import schedule_notice
from mantle.substrate.inbox_protocol import NoticeSource
from mantle.worker import inbox_worker

OWNER = TenantContext(ALICE)
STRANGER = TenantContext(BOB)
ALICE_WORKSPACE = UUID(int=90_501)
BOB_WORKSPACE = UUID(int=90_502)
WORKSPACES = {ALICE: (ALICE_WORKSPACE,), BOB: (BOB_WORKSPACE,)}
KEY = "c-connector-store"
ID = UUID(int=90_503)
OTHER_ID = UUID(int=90_500)
DEVICE = UUID(int=90_505)
NOW = FakeClock().now()
SECRET = SecretStr("fixture-token-for-storage-test")
URL = "https://mcp.example.test/v1"
READ_TOOL = ConnectorTool(name="get", description="Read an entry", input_schema_hash="a" * 64)
SEND_TOOL = ConnectorTool(name="send", description="Send an entry", input_schema_hash="b" * 64)
NEW_TOOL = ConnectorTool(name="search", description="Find an entry", input_schema_hash="c" * 64)
READ_POLICY = ToolPolicy(enabled=True, action_class="read")


def _postgres_store(db: Database) -> PostgresConnectorStore:
    return PostgresConnectorStore(
        db,
        PostgresEventLog(db, FakeClock(SystemClock().now())),
        CredentialCipher(KeyRing(SecretBytes(b"d" * 32), {})),
        UUID7Source(),
    )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
async def store(request: pytest.FixtureRequest) -> AsyncIterator[ConnectorStore]:
    if request.param == "fake":
        yield InMemoryConnectorStore(workspaces=WORKSPACES, devices={ALICE: (DEVICE,)})
        return

    urls: DatabaseUrls = request.getfixturevalue("migrated_database")
    with psycopg.connect(psycopg_url(urls.admin)) as conn:
        conn.execute(
            "INSERT INTO auth.users(id,username,email,password_hash,status,created_at) "
            "VALUES (%s,'stdio_connector','stdio@example.test','fixture-only','active',%s)",
            (ALICE, NOW),
        )
        conn.execute(
            """
            INSERT INTO public.devices (
                id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,
                excluded,public_key,cert_serial,cert_expires_at,enrolled_at,
                last_inventory_at,protocol_version,client_version
            ) VALUES (%s,'user',%s,'Test','{}','{}','{}',%s,'{}',%s,'f095',%s,%s,%s,4,'0.1.0')
            """,
            (DEVICE, ALICE, b"s" * 32, b"p" * 32, NOW.replace(year=NOW.year + 1), NOW, NOW),
        )
        for user, (workspace,) in WORKSPACES.items():
            scope = f"user:{user}/domain:{KEY}"
            conn.execute(
                "INSERT INTO public.scopes (id,owner_kind,owner_id,kind,parent_id) "
                "VALUES (%s,'user',%s,'domain',%s)",
                (scope, user, f"user:{user}"),
            )
            conn.execute(
                "INSERT INTO public.workspaces "
                "(owner_kind,owner_id,id,key,scope_id,title,icon,idx,hidden,created_at,updated_at) "
                "VALUES ('user',%s,%s,%s,%s,'Connector fixture','folder',0,false,%s,%s)",
                (user, workspace, KEY, scope, NOW, NOW),
            )
    db = await Database.open(urls.app, min_size=1, max_size=2)
    try:
        yield _postgres_store(db)
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            conn.execute("DELETE FROM public.connectors WHERE id=ANY(%s)", ([ID, OTHER_ID],))
            conn.execute("DELETE FROM public.devices WHERE id=%s", (DEVICE,))
            conn.execute(
                "DELETE FROM auth.users WHERE id=%s AND username='stdio_connector'", (ALICE,)
            )
            conn.execute(
                "DELETE FROM public.events WHERE payload->>'connector_id' = ANY(%s)",
                ([str(ID), str(OTHER_ID)],),
            )
            conn.execute(
                "DELETE FROM public.scopes WHERE id=ANY(%s)",
                ([f"user:{user}/domain:{KEY}" for user in WORKSPACES],),
            )


def _draft(*, workspaces: tuple[UUID, ...] = (ALICE_WORKSPACE,)) -> ConnectorDraft:
    return ConnectorDraft(ID, "Example", URL, "bearer", SECRET, workspaces, (SEND_TOOL, READ_TOOL))


async def test_device_reference_requires_same_owner_and_cannot_acquire_credentials(
    store: ConnectorStore,
) -> None:
    target = DeviceStdio(DEVICE, "papers.local")
    draft = ConnectorDraft(ID, "Papers", "", stdio=target, tools=(READ_TOOL,))
    with pytest.raises(ConnectorNotFound):
        await store.create(STRANGER, draft, NOW)
    for invalid in (replace(draft, url=URL), replace(draft, auth_kind="bearer", secret=SECRET)):
        with pytest.raises(InvalidConnector):
            await store.create(OWNER, invalid, NOW)
    item = await store.create(OWNER, draft, NOW)
    assert item.transport == "device_stdio" and item.stdio == target
    assert await store.get(OWNER, ID) == item
    assert await store.list(STRANGER) == []
    assert not item.tool_policy["get"].enabled
    assert await store.credential(OWNER, ID, 1) is None
    with pytest.raises(InvalidConnector):
        await store.update(
            OWNER, ID, ConnectorPatch(auth_kind="bearer", secret=SECRET), NOW, if_version=1
        )
    changed = await store.refresh(OWNER, ID, (NEW_TOOL,), "ok", NOW, if_version=1)
    assert changed.stdio == target and not changed.tool_policy["search"].enabled
    await store.delete(OWNER, ID, if_version=changed.version)


async def test_owner_boundary_for_every_operation(store: ConnectorStore) -> None:
    initial = await store.create(OWNER, _draft(), NOW)
    assert await store.list(OWNER) == [initial]
    assert await store.get(OWNER, ID) == initial
    assert await store.credential(OWNER, ID, if_version=1) == SECRET
    assert initial.owner.id == ALICE and initial.workspaces == (ALICE_WORKSPACE,)
    assert await store.assigned(OWNER, ALICE_WORKSPACE) == (ID,)
    assert not await store.assigned(OWNER, BOB_WORKSPACE)
    assert initial.tools == (READ_TOOL, SEND_TOOL) and initial.checked_at == NOW
    assert initial.tool_policy == {"get": ToolPolicy(), "send": ToolPolicy()}

    assert await store.get(STRANGER, ID) is None
    assert not await store.list(STRANGER)
    assert not await store.assigned(STRANGER, ALICE_WORKSPACE)
    with pytest.raises(ConnectorNotFound):
        await store.credential(STRANGER, ID, if_version=1)
    with pytest.raises(ConnectorNotFound):
        await store.create(STRANGER, _draft(), NOW)
    with pytest.raises(ConnectorNotFound):
        await store.update(STRANGER, ID, ConnectorPatch(name="Edited"), NOW, if_version=1)
    with pytest.raises(ConnectorNotFound):
        await store.refresh(STRANGER, ID, (), "ok", NOW, if_version=1)
    with pytest.raises(ConnectorNotFound):
        await store.changes(STRANGER, ID)
    with pytest.raises(ConnectorNotFound):
        await store.delete(STRANGER, ID, if_version=1)
    with pytest.raises(ConnectorNotFound):
        await store.update(
            OWNER, ID, ConnectorPatch(workspaces=(BOB_WORKSPACE,)), NOW, if_version=1
        )
    assert await store.get(OWNER, ID) == initial
    assert not await store.list(STRANGER)
    own = await store.create(STRANGER, _draft(workspaces=(BOB_WORKSPACE,)), NOW)
    assert own.owner.id == BOB and await store.list(STRANGER) == [own]
    assert await store.assigned(STRANGER, BOB_WORKSPACE) == (ID,)
    assert not await store.assigned(STRANGER, ALICE_WORKSPACE)
    assert await store.get(OWNER, ID) == initial
    with pytest.raises(ConnectorConflict):
        await store.create(OWNER, replace(_draft(), id=OTHER_ID), NOW)
    await store.create(OWNER, replace(_draft(), id=OTHER_ID, name="Another"), NOW)
    assert await store.assigned(OWNER, ALICE_WORKSPACE) == (OTHER_ID, ID)


async def test_refresh_disables_changed_tools_and_preserves_review_history(
    store: ConnectorStore,
) -> None:
    await store.create(OWNER, _draft(), NOW)
    enabled = {"get": READ_POLICY, "send": ToolPolicy(enabled=True, action_class="external.send")}
    await store.update(OWNER, ID, ConnectorPatch(tool_policy=enabled), NOW, if_version=1)
    changed_tool = ConnectorTool(
        name="get", description="Read an entry", input_schema_hash="d" * 64
    )
    changed = await store.refresh(OWNER, ID, (changed_tool, NEW_TOOL), "ok", NOW, if_version=2)
    assert changed.tool_policy == {"get": ToolPolicy(), "search": ToolPolicy()}
    (change,) = await store.changes(OWNER, ID)
    assert (change.added, change.removed, change.changed) == (("search",), ("send",), ("get",))
    assert not change.acknowledged
    with pytest.raises(ConnectorConflict) as stale:
        await store.update(OWNER, ID, ConnectorPatch(acknowledge_changes=True), NOW, if_version=2)
    assert stale.value.current == changed.version
    assert await store.changes(OWNER, ID) == [change]
    await store.update(
        OWNER,
        ID,
        ConnectorPatch(tool_policy={"get": READ_POLICY}, acknowledge_changes=True),
        NOW,
        if_version=3,
    )
    assert await store.changes(OWNER, ID) == [replace(change, acknowledged=True)]
    failed = await store.refresh(OWNER, ID, None, "unreachable", NOW, if_version=4)
    assert failed.tools == changed.tools and failed.tool_policy["get"] == READ_POLICY
    assert await store.assigned(OWNER, ALICE_WORKSPACE) == (ID,)
    with pytest.raises(InvalidConnector):
        await store.update(
            OWNER, ID, ConnectorPatch(tool_policy={"search": READ_POLICY}), NOW, if_version=5
        )
    assert await store.get(OWNER, ID) == failed
    await store.delete(OWNER, ID, if_version=5)
    assert await store.get(OWNER, ID) is None
    assert not await store.assigned(OWNER, ALICE_WORKSPACE)
    with pytest.raises(ConnectorNotFound):
        await store.changes(OWNER, ID)


async def test_rotating_credentials_invalidates_reviews_even_for_identical_tools(
    store: ConnectorStore,
) -> None:
    row = await store.create(OWNER, _draft(), NOW)
    enabled = await store.update(
        OWNER,
        ID,
        ConnectorPatch(tool_policy={"get": READ_POLICY}, acknowledge_changes=True),
        NOW,
        if_version=row.version,
    )
    assert enabled.tool_policy["get"].enabled
    changed = await store.update(
        OWNER,
        ID,
        ConnectorPatch(secret=SecretStr("rotated-fixture-token")),
        NOW,
        if_version=enabled.version,
    )
    assert changed.status == "disabled" and changed.checked_at is None
    assert changed.tool_policy["get"] == ToolPolicy()
    refreshed = await store.refresh(OWNER, ID, row.tools, "ok", NOW, if_version=changed.version)
    assert refreshed.tool_policy["get"] == ToolPolicy()


async def test_versions_and_credential_rotation(store: ConnectorStore) -> None:
    await store.create(OWNER, _draft(), NOW)
    rotated_secret = SecretStr("rotated-fixture-token")
    attempts = await asyncio.gather(
        store.update(OWNER, ID, ConnectorPatch(secret=rotated_secret), NOW, if_version=1),
        store.update(OWNER, ID, ConnectorPatch(name="Concurrent"), NOW, if_version=1),
        return_exceptions=True,
    )
    assert sum(isinstance(item, ConnectorConflict) for item in attempts) == 1
    assert sum(isinstance(item, Connector) for item in attempts) == 1
    with pytest.raises(ConnectorConflict):
        await store.credential(OWNER, ID, if_version=1)
    rotated = await store.update(
        OWNER, ID, ConnectorPatch(secret=rotated_secret), NOW, if_version=2
    )
    assert rotated.status == "disabled" and rotated.checked_at is None
    assert await store.assigned(OWNER, ALICE_WORKSPACE) == (ID,)
    assert await store.credential(OWNER, ID, if_version=3) == rotated_secret
    cleared = await store.update(OWNER, ID, ConnectorPatch(auth_kind="none"), NOW, if_version=3)
    assert cleared.auth_kind == "none"
    assert await store.credential(OWNER, ID, if_version=4) is None
    with pytest.raises(InvalidConnector):
        await store.update(OWNER, ID, ConnectorPatch(auth_kind="bearer"), NOW, if_version=4)


@pytest.mark.integration
async def test_tool_changes_queue_private_notices_atomically(
    notice_db: Database, migrated_database: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock(SystemClock().now())
    db = notice_db
    store = _postgres_store(db)
    inbox = PostgresInboxStore(db, PostgresEventLog(db, clock))
    worker = inbox_worker(db, clock)
    now = clock.now()
    row = await store.create(ME, _draft(workspaces=()), now)

    async def fail(*args: object) -> None:
        raise RuntimeError("No queue")

    try:
        with monkeypatch.context() as patch:
            patch.setattr("mantle.substrate.connectors.schedule_notice", fail)
            with pytest.raises(RuntimeError, match="No queue"):
                await store.refresh(ME, ID, (READ_TOOL,), "ok", now, if_version=row.version)
        assert await store.get(ME, ID) == row
        assert not await store.changes(ME, ID) and not queued(migrated_database)
        saved = await store.refresh(ME, ID, (READ_TOOL,), "ok", now, if_version=row.version)
        (change,) = await store.changes(ME, ID)
        assert queued(migrated_database) == [{"source": "connector", "target": str(change.id)}]
        async with db.unit_of_work(THEM) as unit:
            await schedule_notice(db, unit, now, "connector", change.id)
        await worker.run_once()
        assert await worker.run_once() == 0
        assert await inbox.page(THEM, "inbox", now) == ([], 0)
        [item], count = await inbox.page(ME, "inbox", now)
        assert item.kind == "connector.tools_changed" and item.count == count == 1
        assert item.source == NoticeSource(connector_change_id=change.id)
        assert item.delivered.in_app and not item.delivered.external
        for private in (URL, SECRET.get_secret_value(), SEND_TOOL.description):
            assert private not in item.model_dump_json()
        # Acknowledgement before the next worker lease suppresses the stale reminder.
        pending = await store.refresh(ME, ID, (), "ok", now, if_version=saved.version)
        await store.update(
            ME, ID, ConnectorPatch(acknowledge_changes=True), now, if_version=pending.version
        )
        await worker.run_once()
        assert await inbox.page(ME, "inbox", now) == ([item], 1)
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.connectors WHERE owner_id=%s AND id=%s", (ME.user_id, ID)
            )


@pytest.mark.integration
async def test_stored_secret_is_bound_to_endpoint(
    migrated_database: DatabaseUrls,
) -> None:
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    connector_store = _postgres_store(db)
    try:
        row = await connector_store.create(OWNER, _draft(workspaces=()), NOW)
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            encrypted = conn.execute(
                "SELECT secret, secret_kid FROM public.connectors WHERE owner_id=%s AND id=%s",
                (ALICE, row.id),
            ).fetchone()
            assert encrypted is not None and len(encrypted[0]) > len(SECRET.get_secret_value())
            assert SECRET.get_secret_value().encode() not in encrypted[0]
            data = conn.execute(
                "SELECT payload FROM public.events WHERE owner_id=%s "
                "AND payload->>'connector_id'=%s",
                (ALICE, str(row.id)),
            ).fetchone()
            assert data is not None and data[0] == {
                "connector_id": str(ID),
                "operation": "created",
                "version": 1,
            }
            conn.execute(
                "UPDATE public.connectors SET url=%s WHERE owner_id=%s AND id=%s",
                ("https://other.example.test/v1", ALICE, row.id),
            )
        with pytest.raises(ConnectorCredentialUnavailable):
            await connector_store.credential(OWNER, row.id, row.version)
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.connectors WHERE owner_id=%s AND id=%s", (ALICE, ID))
            conn.execute(
                "DELETE FROM public.events WHERE owner_id=%s AND payload->>'connector_id'=%s",
                (ALICE, str(ID)),
            )


@pytest.mark.integration
def test_0090_can_downgrade_and_reupgrade(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as urls:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", urls.owner)
        command.upgrade(config, "0090")
        command.downgrade(config, "0089")
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            assert conn.execute(
                "SELECT to_regclass('public.connectors'), "
                "to_regclass('public.connector_workspaces'), "
                "to_regclass('public.connector_tool_changes'), "
                "to_regclass('public.memory_access_log') IS NOT NULL"
            ).fetchone() == (None, None, None, True)
        command.upgrade(config, "0090")
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            assert conn.execute("SELECT version_num FROM public.alembic_version").fetchone() == (
                "0090",
            )
