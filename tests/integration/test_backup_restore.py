"""A real backup restores into a new, bootstrapped database with the same data (m16 §8)."""

from pathlib import Path

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from sqlalchemy.engine import make_url

from mantle.core.roles import SCHEMA_HEAD
from mantle.ops.backup import KdfParameters, create_backup, restore_backup

PASSPHRASE = "restore drill passphrase"
TARGET = "mantle_restore_drill"
TABLES = (
    "public.scopes",
    "public.events",
    "public.memory_items",
    "auth.users",
    "admin.instance_settings",
    "admin.role_templates",
)


def _counts(url: str) -> dict[str, int]:
    with psycopg.connect(url) as connection:
        found = {}
        for table in TABLES:
            row = connection.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608
            assert row is not None
            found[table] = int(row[0])
        return found


@pytest.mark.integration
def test_the_backup_role_can_read_every_table(migrated_database: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        unreadable = connection.execute(
            """
            SELECT n.nspname || '.' || c.relname FROM pg_catalog.pg_class AS c
            JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname IN ('public', 'auth', 'admin') AND c.relkind IN ('r', 'p', 'S')
              AND NOT pg_catalog.has_table_privilege('mantle_backup', c.oid, 'SELECT')
            ORDER BY 1
            """
        ).fetchall()
    assert unreadable == []


@pytest.mark.integration
def test_backup_restores_into_a_new_instance(
    migrated_database: DatabaseUrls, tmp_path: Path
) -> None:
    admin = psycopg_url(migrated_database.admin)
    with psycopg.connect(admin) as connection:
        connection.execute(
            "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
            "VALUES ('user:00000000-0000-0000-0000-00000000bac0', 'user', "
            "'00000000-0000-0000-0000-00000000bac0', 'project') ON CONFLICT DO NOTHING"
        )
    storage, keys = tmp_path / "storage", tmp_path / "secrets"
    (storage / "library").mkdir(parents=True)
    (storage / "library" / "blob").write_bytes(b"library bytes")
    keys.mkdir()
    (keys / "data_key").write_bytes(b"d" * 32)

    result = create_backup(
        database_url=psycopg_url(migrated_database.backup),
        storage=storage,
        secrets_dir=keys,
        destination=tmp_path / "backups",
        passphrase=PASSPHRASE,
        schema_head=SCHEMA_HEAD,
        version="test",
        kdf=KdfParameters(time_cost=1, memory_cost=1024, parallelism=1),
    )
    assert result.blobs == 1

    # Bootstrap a new database the way migrations/bootstrap.sh does (roles already exist).
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{TARGET}"')
        connection.execute(f'CREATE DATABASE "{TARGET}" OWNER mantle_owner')
    target = make_url(admin).set(database=TARGET).render_as_string(hide_password=False)
    with psycopg.connect(target, autocommit=True) as connection:
        connection.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        connection.execute(f'GRANT CONNECT ON DATABASE "{TARGET}" TO mantle_app, mantle_backup')
    try:
        manifest = restore_backup(
            destination=tmp_path / "backups",
            run_id=None,
            superuser_url=target,
            storage=tmp_path / "new-storage",
            secrets_dir=tmp_path / "new-secrets",
            passphrase=PASSPHRASE,
        )
        assert manifest["run_id"] == result.run_id
        assert _counts(target) == _counts(admin)
        with psycopg.connect(target) as connection:
            assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
                SCHEMA_HEAD,
            )
        # The application role still sees only its tenant's rows after restore.
        app = make_url(psycopg_url(migrated_database.app)).set(database=TARGET)
        with psycopg.connect(app.render_as_string(hide_password=False)) as connection:
            assert connection.execute("SELECT count(*) FROM public.memory_items").fetchone() == (0,)
        assert (tmp_path / "new-storage" / "library" / "blob").read_bytes() == b"library bytes"
        assert (tmp_path / "new-secrets" / "data_key").read_bytes() == b"d" * 32
    finally:
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(f'DROP DATABASE IF EXISTS "{TARGET}" WITH (FORCE)')
            # The test database is shared: leave it as this test found it.
            connection.execute(
                "DELETE FROM public.scopes WHERE id = 'user:00000000-0000-0000-0000-00000000bac0'"
            )
