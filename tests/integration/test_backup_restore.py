"""A real backup restores into a new, bootstrapped database with the same data (m16 §8)."""

import hashlib
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding
from psycopg import sql
from sqlalchemy.engine import make_url

from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca, load_device_ca
from mantle.core.roles import SCHEMA_HEAD
from mantle.core.secrets import init_secrets
from mantle.ops.backup import BackupError, KdfParameters, create_backup, restore_backup
from mantle.substrate.backup import PostgresBackupDatabase

PASSPHRASE = "restore drill passphrase"
TABLES = (
    "public.scopes",
    "public.blobs",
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
    uid = uuid4()
    db_name = "mantle_restore_" + uid.hex
    identifier = sql.Identifier(db_name)
    storage, keys = tmp_path / "storage", tmp_path / "secrets"
    storage.mkdir()
    contents = b"library bytes"
    sha = hashlib.sha256(contents).hexdigest()
    path = f"blobs/{uid}/{sha[:2]}/{sha}"
    init_secrets(keys)
    clock = SystemClock()
    init_device_ca(keys, clock)
    original = load_device_ca(keys, clock)
    device = uuid4()
    key = Ed25519PrivateKey.generate()
    csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, None)
    cert = original.issue(
        device, uid, key.public_key().public_bytes_raw(), csr.public_bytes(Encoding.PEM)
    )
    with psycopg.connect(admin) as connection:
        connection.execute(
            "INSERT INTO public.scopes (id,owner_kind,owner_id,kind) VALUES (%s,'user',%s,'project')",
            (f"user:{uid}", uid),
        )
        connection.execute(
            "INSERT INTO public.blobs(owner_kind,owner_id,sha256,size,media_type,storage_key,refcount,created_at) "
            "VALUES ('user',%s,%s,%s,'text/plain',%s,1,now())",
            (uid, sha, len(contents), path),
        )
    created = False
    try:
        with pytest.raises(BackupError, match="missing storage"):
            create_backup(
                database=PostgresBackupDatabase(),
                database_url=psycopg_url(migrated_database.backup),
                storage=storage,
                secrets_dir=None,
                destination=tmp_path / "backups",
                passphrase=None,
                schema_head=SCHEMA_HEAD,
                version="test",
            )
        (storage / path).parent.mkdir(parents=True)
        (storage / path).write_bytes(contents)
        result = create_backup(
            database=PostgresBackupDatabase(),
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

        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} OWNER mantle_owner").format(identifier))
            created = True
        target = make_url(admin).set(database=db_name).render_as_string(hide_password=False)
        with psycopg.connect(target, autocommit=True) as connection:
            connection.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
            connection.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO mantle_app, mantle_backup").format(
                    identifier
                )
            )
        manifest = restore_backup(
            destination=tmp_path / "backups",
            run_id=None,
            database=PostgresBackupDatabase(),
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
        app = make_url(psycopg_url(migrated_database.app)).set(database=db_name)
        with psycopg.connect(app.render_as_string(hide_password=False)) as connection:
            assert connection.execute("SELECT count(*) FROM public.memory_items").fetchone() == (0,)
            assert connection.execute(
                "SELECT count(*) FROM public.blobs WHERE owner_id=%s", (uid,)
            ).fetchone() == (0,)
        assert (tmp_path / "new-storage" / path).read_bytes() == contents
        assert (tmp_path / "new-secrets" / "data_key").read_bytes() == (
            keys / "data_key"
        ).read_bytes()
        restored = load_device_ca(tmp_path / "new-secrets", clock)
        assert restored.identify(x509.load_pem_x509_certificate(cert.pem)).device_id == device
    finally:
        with psycopg.connect(admin, autocommit=True) as connection:
            if created:
                connection.execute(sql.SQL("DROP DATABASE {}").format(identifier))
            connection.execute("DELETE FROM public.blobs WHERE owner_id=%s", (uid,))
            connection.execute("DELETE FROM public.scopes WHERE id=%s", (f"user:{uid}",))
