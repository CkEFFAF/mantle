"""Exercise 0050a → 0050b → 0050a → 0050b on a populated disposable database."""

import json
import os
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls
from isolated_postgres import isolated_database
from psycopg import sql
from sqlalchemy.exc import IntegrityError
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


def _transfer_state(target: DatabaseUrls) -> dict[str, object]:
    """Read the DDL and all three views of the same rows over fresh connections."""
    with psycopg.connect(target.owner) as conn:
        state: dict[str, object] = {
            "revision": conn.execute("SELECT version_num FROM public.alembic_version").fetchall(),
            "columns": conn.execute("""
                SELECT attname, attnotnull FROM pg_attribute
                WHERE attrelid='public.transfers'::regclass AND attnum>0 AND NOT attisdropped
                ORDER BY attname
            """).fetchall(),
            "constraints": conn.execute("""
                SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conrelid='public.transfers'::regclass ORDER BY conname
            """).fetchall(),
            "indexes": conn.execute("""
                SELECT indexdef FROM pg_indexes WHERE schemaname='public'
                  AND tablename='transfers' ORDER BY indexname
            """).fetchall(),
            "row_security": conn.execute("""
                SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class
                WHERE oid IN ('public.transfers'::regclass,'public.transfer_chunks'::regclass)
                ORDER BY relname
            """).fetchall(),
            "policies": conn.execute("""
                SELECT tablename, policyname, permissive, roles, cmd, qual, with_check
                FROM pg_policies WHERE schemaname='public'
                  AND tablename IN ('transfers','transfer_chunks') ORDER BY tablename, policyname
            """).fetchall(),
        }
    for name, url, tenant in (
        ("backup", target.backup, None),
        ("owner", target.app, OWNER),
        ("other", target.app, OTHER),
    ):
        with psycopg.connect(url) as conn:
            if tenant is not None:
                conn.execute(
                    "SELECT set_config('mantle.user_id', %s, true)", (str(tenant.user_id),)
                )
            state[name] = (
                conn.execute("SELECT * FROM public.transfers ORDER BY owner_id, id").fetchall(),
                conn.execute(
                    "SELECT * FROM public.transfer_chunks ORDER BY transfer_id"
                ).fetchall(),
            )
    assert state["row_security"] == [("transfer_chunks", True, True), ("transfers", True, True)]
    assert state["other"] == ([], [])
    return state


def _verify_rollback(
    config: Config, target: DatabaseUrls, direction: Literal["upgrade", "downgrade"]
) -> str:
    # Alembic writes the revision after executing all the migration's DDL.
    if direction == "upgrade":
        source, destination, migrate = "0050a", "0050b", command.upgrade
    else:
        source, destination, migrate = "0050b", "0050a", command.downgrade
    before = _transfer_state(target)
    assert before["revision"] == [(source,)]
    with psycopg.connect(target.owner) as conn:
        conn.execute(
            sql.SQL(
                "ALTER TABLE public.alembic_version ADD CONSTRAINT test_reject_revision "
                "CHECK (version_num <> {})"
            ).format(sql.Literal(destination))
        )
    try:
        with pytest.raises(IntegrityError) as failure:
            migrate(config, destination)
        error = failure.value.orig
        assert isinstance(error, psycopg.errors.CheckViolation)
        assert error.diag.table_name == "alembic_version"
        assert error.diag.constraint_name == "test_reject_revision"
    finally:
        with psycopg.connect(target.owner) as conn:
            conn.execute("ALTER TABLE public.alembic_version DROP CONSTRAINT test_reject_revision")
    assert _transfer_state(target) == before
    return destination


@pytest.mark.integration
@pytest.mark.parametrize("inject_failure", [False, True], ids=["normal", "revision-failure"])
async def test_nonempty_library_downgrade(
    database_urls: DatabaseUrls,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inject_failure: bool,
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    failed_targets = []
    with isolated_database(database_urls) as target:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", target.owner)
        command.upgrade(config, "0050a")
        with psycopg.connect(target.admin) as conn:
            conn.execute(
                "INSERT INTO auth.users(id,username,email,password_hash,status,created_at)"
                " VALUES (%s,'copy_fixture','copy@example.test','fixture-only','active',now())",
                (OWNER.user_id,),
            )
        clock = FakeClock(SystemClock().now())
        db = await Database.open(target.app, min_size=1, max_size=2)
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
        with psycopg.connect(target.admin) as conn:
            conn.execute(
                """
                INSERT INTO public.transfers(owner_kind,owner_id,id,source_device,dest_device,
                    source,dest,on_conflict,chunk_size,created_at,updated_at,status,route,bytes_done,revision)
                VALUES('user',%s,%s,%s,%s,jsonb_build_object('device',%s::text,'path','/a'),
                    jsonb_build_object('device',%s::text,'path','/b'),'fail',3,now(),now(),'paused','via_server',0,0)
            """,
                (OWNER.user_id, old, DEVICE, DEVICE, DEVICE, DEVICE),
            )
        if inject_failure:
            failed_targets.append(_verify_rollback(config, target, "upgrade"))
        command.upgrade(config, "0050b")
        digest = sha256(b"abc").hexdigest()
        db = await Database.open(target.app, min_size=1, max_size=2)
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

        if inject_failure:
            failed_targets.append(_verify_rollback(config, target, "downgrade"))
        command.downgrade(config, "0050a")
        with psycopg.connect(target.app) as conn:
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
        with psycopg.connect(target.backup) as conn:
            assert conn.execute(
                "SELECT id FROM public.transfers WHERE source_device IS NULL"
            ).fetchall() == [(row.id,)]
            assert conn.execute("SELECT sha256 FROM public.transfer_chunks").fetchall() == [
                (digest,)
            ]
        if inject_failure:
            failed_targets.append(_verify_rollback(config, target, "upgrade"))
        command.upgrade(config, "0050b")
        db = await Database.open(target.app, min_size=1, max_size=2)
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
        with psycopg.connect(target.admin) as conn:
            assert conn.execute("SELECT version_num FROM public.alembic_version").fetchone() == (
                "0050b",
            )
    if inject_failure:
        assert failed_targets == ["0050b", "0050a", "0050b"]
        if report := os.getenv("MANTLE_TEST_ROLLBACK_REPORT"):
            with Path(report).open("x", encoding="utf-8") as handle:
                json.dump(
                    {
                        "fixture": "synthetic-transfer-migration",
                        "initial_revision": "0050a",
                        "failed_targets": failed_targets,
                        "failure": "alembic_version_check_violation",
                        "verified_rollbacks": len(failed_targets),
                        "schema_and_policies_preserved": True,
                        "tenant_and_backup_views_preserved": True,
                        "retries_succeeded": True,
                        "resumed_bytes": resumed.bytes_done,
                    },
                    handle,
                    indent=2,
                )
