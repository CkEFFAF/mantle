"""Account export and deletion against PostgreSQL: whole-schema coverage and tenant isolation."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

import asyncpg
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr

from mantle.auth.account import DELETION_WAIT
from mantle.auth.sessions import CSRF_HEADER
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.files.account_purge import purge_accounts
from mantle.files.objects import LocalBlobs
from mantle.gateway.app import create_app
from mantle.substrate.account_export import PostgresAccountExport
from mantle.substrate.account_export_fakes import InMemoryAccountExport
from mantle.substrate.account_export_protocol import (
    EXPORTED,
    NOT_EXPORTED,
    AccountExportStore,
    ExportedFile,
)
from mantle.substrate.auth import PostgresAccountClosure, PostgresAuthStore
from mantle.substrate.auth_protocol import UserRecord
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog

NOW = datetime(2026, 12, 22, tzinfo=UTC)
ADMIN = UserRecord(
    UUID(int=0x9901), "x99_admin", "admin@x99.test", "fixture", "active", NOW, is_admin=True
)
LEAVER = UserRecord(UUID(int=0x9902), "x99_bob", "bob@x99.test", "fixture", "active", NOW)
FOLDER, FILE, VERSION = UUID(int=0x9921), UUID(int=0x9922), UUID(int=0x9923)
DATA = b"notes about birds"
SHA = sha256(DATA).hexdigest()
TENANT_TABLES = """
    SELECT c.relname::text FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
      AND EXISTS (SELECT FROM pg_attribute AS a WHERE a.attrelid = c.oid AND a.attname = 'owner_kind')
"""


def _listed() -> list[str]:
    return [table for group in EXPORTED.values() for table in group.split()]


def _reset(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        for table in ("library_items", "blobs", "conversations", "scopes"):
            connection.execute(
                psycopg.sql.SQL("DELETE FROM public.{} WHERE owner_id = ANY(%s)").format(
                    psycopg.sql.Identifier(table)
                ),
                ([ADMIN.id, LEAVER.id],),
            )
        connection.execute(
            "DELETE FROM public.groups WHERE created_by = ANY(%s)", ([ADMIN.id, LEAVER.id],)
        )
        connection.execute("DELETE FROM auth.users WHERE left(username::text, 4) = 'x99_'")
        connection.execute("TRUNCATE public.events, admin.event_cursors RESTART IDENTITY")


def _seed(urls: DatabaseUrls, owner: UUID, n: int) -> None:
    """A folder with one file, and one chat with a message, for one owner."""
    ids = [UUID(int=value.int + n) for value in (FOLDER, FILE, VERSION)]
    scope, chat = f"user:{owner}", UUID(int=0x9930 + n)
    with psycopg.connect(psycopg_url(urls.admin)) as c:
        c.execute(
            "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
            "VALUES (%s, 'user', %s, 'user') ON CONFLICT DO NOTHING",
            (scope, owner),
        )
        c.execute(
            "INSERT INTO public.blobs (owner_kind, owner_id, sha256, size, media_type, "
            "storage_key, refcount, created_at) VALUES ('user', %s, %s, %s, 'text/plain', %s, 1, %s)",
            (owner, SHA, len(DATA), f"blobs/{owner}/{SHA[:2]}/{SHA}", NOW),
        )
        c.execute(
            "INSERT INTO public.library_items (owner_kind, owner_id, id, scope_id, name, kind, tags, "
            "trust, provenance, version, created_at, updated_at) VALUES "
            "('user', %s, %s, %s, '笔记', 'folder', '{}', 'trusted', '{}', 1, %s, %s)",
            (owner, ids[0], scope, NOW, NOW),
        )
        c.execute(
            "INSERT INTO public.library_items (owner_kind, owner_id, id, scope_id, parent_id, name, "
            "kind, current_version_id, tags, trust, provenance, version, created_at, updated_at) VALUES "
            "('user', %s, %s, %s, %s, 'birds.txt', 'file', %s, '{}', 'trusted', '{}', 1, %s, %s)",
            (owner, ids[1], scope, ids[0], ids[2], NOW, NOW),
        )
        c.execute(
            "INSERT INTO public.file_versions (owner_kind, owner_id, item_id, id, blob_sha256, "
            "author, message, created_at) VALUES ('user', %s, %s, %s, %s, '{}', '', %s)",
            (owner, ids[1], ids[2], SHA, NOW),
        )
        c.execute(
            "INSERT INTO public.conversations (owner_kind, owner_id, id, kind, scope_id, title, "
            "created_at, updated_at) VALUES ('user', %s, %s, 'quick', %s, 'chat', %s, %s)",
            (owner, chat, scope, NOW, NOW),
        )


@pytest.fixture
def clean(migrated_database: DatabaseUrls) -> Iterator[DatabaseUrls]:
    _reset(migrated_database)
    try:
        yield migrated_database
    finally:
        _reset(migrated_database)


@pytest.fixture
async def database(clean: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(clean.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def exports(request: pytest.FixtureRequest) -> AccountExportStore:
    if request.param == "postgres":
        database: Database = request.getfixturevalue("database")
        for n, owner in enumerate((ADMIN.id, LEAVER.id)):
            _seed(request.getfixturevalue("clean"), owner, n * 16)
        return PostgresAccountExport(database)
    fake = InMemoryAccountExport()
    for owner in (ADMIN.id, LEAVER.id):
        fake.library[owner] = [ExportedFile("笔记/birds.txt", SHA, len(DATA))]
        fake.owned[(owner, "conversations")] = [
            json.dumps({"title": "chat", "scope_id": f"user:{owner}"})
        ]
    return fake


async def test_export_reads_only_the_callers_rows(exports: AccountExportStore) -> None:
    for owner in (ADMIN.id, LEAVER.id):
        ctx = TenantContext(owner)
        assert await exports.files(ctx) == [ExportedFile("笔记/birds.txt", SHA, len(DATA))]
        size = await exports.size(ctx)
        assert (size.files, size.bytes) == (1, len(DATA))
        rows = [json.loads(r) async for page in exports.rows(ctx, "conversations") for r in page]
        assert [(row["title"], row["scope_id"]) for row in rows] == [("chat", f"user:{owner}")]
        assert "owner_id" not in rows[0]
    stranger = TenantContext(UUID(int=0x99FF))
    assert await exports.files(stranger) == []
    assert [page async for page in exports.rows(stranger, "conversations")] == []


@pytest.mark.integration
async def test_every_tenant_table_is_exported_or_left_out_for_a_reason(
    clean: DatabaseUrls, database: Database
) -> None:
    with psycopg.connect(psycopg_url(clean.admin)) as connection:
        tables = {row[0] for row in connection.execute(TENANT_TABLES)}
    left_out = {table for group in NOT_EXPORTED for table in group.split()}
    assert tables == set(_listed()) | left_out
    store = PostgresAccountExport(database)
    for table in _listed():
        assert [page async for page in store.rows(TenantContext(ADMIN.id), table)] == [], table


@pytest.mark.integration
async def test_export_and_deletion_over_http(clean: DatabaseUrls, tmp_path: Path) -> None:
    init_secrets(tmp_path / "secrets")
    app = create_app(
        Settings(
            database_url=SecretStr(clean.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=tmp_path / "secrets",
            storage_path=tmp_path / "data",
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            features=frozenset({"m1", "m2", "m4"}),
        )
    )
    clock = FakeClock(NOW)
    app.state.login_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.99", 12345))
    password = "synthetic fresh yellow river"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="https://mantle.example.test") as admin,
        AsyncClient(transport=transport, base_url="https://mantle.example.test") as leaver,
        asyncio.timeout(40),
    ):
        while (database := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        csrf = {}
        for user, client in ((ADMIN, admin), (LEAVER, leaver)):
            hashed = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await PostgresAuthStore(database).create_user(replace(user, password_hash=hashed))
            assert (await client.get("/v1/me/export")).status_code == 401
            assert (await client.post("/v1/me/delete", json={"username": "x"})).status_code == 401
            reply = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": password}
            )
            csrf[user.id] = {CSRF_HEADER: reply.json()["csrf_token"]}
            reply = await client.post(
                "/v1/auth/step-up", json={"password": password}, headers=csrf[user.id]
            )
            assert reply.status_code == 204, reply.text
            csrf[user.id] = {CSRF_HEADER: reply.headers["X-CSRF-Token"]}
        objects = LocalBlobs(tmp_path / "data")
        for n, user in enumerate((ADMIN, LEAVER)):
            _seed(clean, user.id, n * 16)
            path = tmp_path / "data" / "blobs" / str(user.id) / SHA[:2] / SHA
            path.parent.mkdir(parents=True)
            path.write_bytes(DATA)

        size = await leaver.get("/v1/me/export/size")
        assert size.json() == {"files": 1, "bytes": len(DATA)}
        reply = await leaver.get("/v1/me/export")
        assert reply.status_code == 200
        assert "mantle-export-2026-12-22.zip" in reply.headers["Content-Disposition"]
        with ZipFile(BytesIO(reply.content)) as archive:
            assert archive.read("files/笔记/birds.txt") == DATA
            assert json.loads(archive.read("manifest.json"))["rows"]["conversations"] == 1
            everything = b"".join(archive.read(name) for name in archive.namelist())
        assert str(ADMIN.id).encode() not in everything

        url, name = "/v1/me/delete", {"username": "X99_Bob"}
        assert (await leaver.post(url, json=name)).status_code == 403
        wrong = await leaver.post(url, json={"username": "bob"}, headers=csrf[LEAVER.id])
        assert wrong.status_code == 422
        last = await admin.post(url, json={"username": ADMIN.username}, headers=csrf[ADMIN.id])
        assert last.status_code == 409
        assert last.json()["error"]["details"] == {"reason": "last_admin"}
        made = await leaver.post("/v1/groups", json={"name": "lab"}, headers=csrf[LEAVER.id])
        assert made.status_code == 201, made.text
        group = made.json()["id"]
        member = f"/v1/groups/{group}/members/"
        joined = await leaver.put(
            member + ADMIN.username, json={"role": "viewer"}, headers=csrf[LEAVER.id]
        )
        assert joined.status_code == 200, joined.text
        blocked = await leaver.post(url, json=name, headers=csrf[LEAVER.id])
        assert blocked.json()["error"]["details"] == {"reason": "group_owner"}
        left = await leaver.delete(member + str(ADMIN.id), headers=csrf[LEAVER.id])
        assert left.status_code == 200, left.text

        reply = await leaver.post(url, json=name, headers=csrf[LEAVER.id])
        assert reply.status_code == 202, reply.text
        after = (NOW + DELETION_WAIT).isoformat().replace("+00:00", "Z")
        assert reply.json() == {"delete_after": after}
        assert (await leaver.get("/v1/me")).json()["delete_after"] == after
        cancel = await leaver.post(url + "/cancel", headers=csrf[LEAVER.id])
        assert cancel.status_code == 204
        assert (await leaver.get("/v1/me")).json()["delete_after"] is None
        await leaver.post(url, json=name, headers=csrf[LEAVER.id])

        closure = PostgresAccountClosure(database, PostgresEventLog(database, clock))
        assert await purge_accounts(closure, objects, clock) == 0
        # The database refuses an account that is not due, whatever the caller asks for.
        with pytest.raises(asyncpg.PostgresError):
            await closure.close(LEAVER.id, clock.now())
        with pytest.raises(asyncpg.PostgresError):
            await closure.purge(ADMIN.id, clock.now())
        clock.advance(DELETION_WAIT + timedelta(minutes=1))
        assert await purge_accounts(closure, objects, clock) == 1
        assert (await leaver.get("/v1/me")).status_code == 401
        assert not (tmp_path / "data" / "blobs" / str(LEAVER.id) / SHA[:2] / SHA).exists()
        assert (tmp_path / "data" / "blobs" / str(ADMIN.id) / SHA[:2] / SHA).exists()

    with psycopg.connect(psycopg_url(clean.admin)) as connection:
        tables = [row[0] for row in connection.execute(TENANT_TABLES)]
        for table in tables:
            count = connection.execute(
                psycopg.sql.SQL("SELECT count(*) FROM public.{} WHERE owner_id = ANY(%s)").format(
                    psycopg.sql.Identifier(table)
                ),
                ([LEAVER.id, UUID(group)],),
            ).fetchone()
            assert count == (0,), table
        kept = connection.execute(
            "SELECT count(*) FROM public.library_items WHERE owner_id = %s", (ADMIN.id,)
        ).fetchone()
        assert kept == (2,)
