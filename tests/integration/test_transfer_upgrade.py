"""Exercise 0050a → 0050b → 0050a → 0050b on a populated disposable database."""

from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls, psycopg_url
from psycopg import sql
from sqlalchemy.engine import make_url
from test_device_links import _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_library import put

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.files.objects import LocalBlobs, Staging
from mantle.files.service import Library
from mantle.substrate.database import Database
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.transfers import PostgresTransferStore
from mantle.substrate.transfers_protocol import Change, Transfer


@pytest.mark.integration
async def test_nonempty_library_downgrade(
    database_urls: DatabaseUrls, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = "mantle_transfer_" + uuid4().hex
    identifier = sql.Identifier(name)
    config = Config(str(ROOT / "alembic.ini"))
    admin = psycopg_url(database_urls.admin)

    def url(dsn: str) -> str:
        return make_url(psycopg_url(dsn)).set(database=name).render_as_string(hide_password=False)

    monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", url(database_urls.owner))
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} OWNER mantle_owner").format(identifier))
    try:
        with psycopg.connect(url(admin)) as conn:
            conn.execute("CREATE EXTENSION vector WITH SCHEMA public")
            conn.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO mantle_app,mantle_backup").format(
                    identifier
                )
            )
            # Match bootstrap.sh for the new database, reusing the existing cluster roles.
            conn.execute("""
                ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO mantle_maintenance;
                ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
                    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO mantle_maintenance;
                ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
                    GRANT SELECT ON TABLES TO mantle_backup;
                ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
                    GRANT SELECT ON SEQUENCES TO mantle_backup
            """)
        command.upgrade(config, "0050a")
        with psycopg.connect(url(admin)) as conn:
            conn.execute(
                "INSERT INTO auth.users(id,username,email,password_hash,status,created_at)"
                " VALUES (%s,'copy_fixture','copy@example.test','fixture-only','active',now())",
                (OWNER.user_id,),
            )
        clock = FakeClock(SystemClock().now())
        db = await Database.open(url(database_urls.app), min_size=1, max_size=2)
        try:
            await _seed(db, tmp_path / "keys", clock)
            lib = Library(
                PostgresLibraryStore(db, clock),
                LocalBlobs(tmp_path),
                Staging(tmp_path),
                OWNER,
                clock,
                UUID7Source(clock),
                1_000_000,
            )
            entry = await put(lib, "data.txt", b"abcde")
        finally:
            await db.close()
        old = uuid4()
        with psycopg.connect(url(admin)) as conn:
            conn.execute(
                """
                INSERT INTO public.transfers(owner_kind,owner_id,id,source_device,dest_device,
                    source,dest,on_conflict,chunk_size,created_at,updated_at,status,route,bytes_done,revision)
                VALUES('user',%s,%s,%s,%s,jsonb_build_object('device',%s::text,'path','/a'),
                    jsonb_build_object('device',%s::text,'path','/b'),'fail',3,now(),now(),'paused','via_server',0,0)
            """,
                (OWNER.user_id, old, DEVICE, DEVICE, DEVICE, DEVICE),
            )
        command.upgrade(config, "0050b")
        digest = sha256(b"abc").hexdigest()
        db = await Database.open(url(database_urls.app), min_size=1, max_size=2)
        try:
            store = PostgresTransferStore(db)
            legacy = await store.get(OWNER, old)
            assert legacy and legacy.source_device == DEVICE
            row = Transfer(
                uuid4(),
                None,
                entry.name,
                DEVICE,
                "/data.txt",
                "fail",
                3,
                clock.now(),
                clock.now(),
                source_item=entry.id,
                source_version=entry.current_version_id,
            )
            await store.create(OWNER, row)
            for change in (
                Change("running", 5, sha256(b"abcde").hexdigest()),
                Change("running", chunk=digest, length=3),
                Change("paused"),
            ):
                row = await store.change(OWNER, row, change, clock.now())
        finally:
            await db.close()

        command.downgrade(config, "0050a")
        with psycopg.connect(url(database_urls.app)) as conn:
            conn.execute("SELECT set_config('mantle.user_id',%s,true)", (str(OWNER.user_id),))
            assert conn.execute("SELECT id,source_device FROM public.transfers").fetchall() == [
                (old, DEVICE)
            ]
            assert conn.execute("SELECT count(*) FROM public.transfer_chunks").fetchone() == (0,)
            assert (
                conn.execute(
                    "UPDATE public.transfers SET status='cancelled' WHERE id=%s", (row.id,)
                ).rowcount
                == 0
            )
            assert (
                conn.execute(
                    "DELETE FROM public.transfer_chunks WHERE transfer_id=%s", (row.id,)
                ).rowcount
                == 0
            )
            assert (
                conn.execute(
                    "UPDATE public.transfers SET revision=revision WHERE id=%s", (old,)
                ).rowcount
                == 1
            )
        with psycopg.connect(url(database_urls.backup)) as conn:
            assert conn.execute(
                "SELECT id FROM public.transfers WHERE source_device IS NULL"
            ).fetchall() == [(row.id,)]
            assert conn.execute("SELECT sha256 FROM public.transfer_chunks").fetchall() == [
                (digest,)
            ]
        command.upgrade(config, "0050b")
        db = await Database.open(url(database_urls.app), min_size=1, max_size=2)
        try:
            store = PostgresTransferStore(db)
            assert await store.get(OWNER, old) == legacy
            assert await store.get(OWNER, row.id) == row
            assert not await store.recent(OTHER)
            async with db.tenant_transaction(OWNER) as conn:
                assert await conn.fetchval("SELECT sha256 FROM public.transfer_chunks") == digest
            resumed = await store.change(OWNER, row, Change("running"), clock.now())
            assert resumed.bytes_done == 3
        finally:
            await db.close()
        # A full historical downgrade drops 0049 with the rest of its data.
        command.downgrade(config, "0001")
        command.upgrade(config, "0050b")
        with psycopg.connect(url(admin)) as conn:
            assert conn.execute("SELECT version_num FROM public.alembic_version").fetchone() == (
                "0050b",
            )
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {}").format(identifier))
