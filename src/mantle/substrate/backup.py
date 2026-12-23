"""PostgreSQL snapshot used by the offline CLI, separate from tenant requests."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import psycopg

from .backup_protocol import BackupError, Snapshot


def _connection(env: Mapping[str, str]) -> psycopg.Connection[Any]:
    keys = {
        "host": "PGHOST",
        "port": "PGPORT",
        "user": "PGUSER",
        "password": "PGPASSWORD",
        "dbname": "PGDATABASE",
        "sslmode": "PGSSLMODE",
        "sslrootcert": "PGSSLROOTCERT",
    }
    options: dict[str, Any] = {k: env[v] for k, v in keys.items() if v in env}
    return psycopg.connect(connect_timeout=15, **options)


_FILES = "SELECT storage_key,sha256,size FROM public.blobs WHERE refcount>0"
_HERE = "SELECT storage_key,sha256,size FROM public.blobs WHERE refcount>0 AND cached"


class PostgresBackupDatabase:
    @contextmanager
    def snapshot(self, env: Mapping[str, str], schema_head: str) -> Iterator[Snapshot]:
        """Keep the source transaction alive until pg_dump has consumed its snapshot."""
        try:
            with _connection(env) as conn:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                version = conn.execute("SELECT version_num FROM public.alembic_version").fetchall()
                if version != [(schema_head,)]:
                    raise BackupError("Source database does not match this schema version")
                snapshot = conn.execute("SELECT pg_catalog.pg_export_snapshot()").fetchone()
                if not snapshot:
                    raise BackupError("No database snapshot available")
                # The backup before an upgrade reads the older schema, where every file is here.
                spread = conn.execute("SELECT to_regclass('public.blob_copies')").fetchone()
                rows = conn.execute(_HERE if spread and spread[0] else _FILES)
                required = {key: (digest, size) for key, digest, size in rows}
                yield Snapshot(snapshot[0], required)
        except psycopg.Error:
            raise BackupError("Could not read the source database snapshot") from None

    def require_empty(self, env: Mapping[str, str]) -> None:
        try:
            with _connection(env) as conn:
                used = conn.execute("""
                  SELECT 1 FROM pg_catalog.pg_class c
                  JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname NOT IN ('pg_catalog','information_schema')
                    AND n.nspname NOT LIKE 'pg_%' AND c.relkind IN ('r','p','S','v','m','f')
                  LIMIT 1
                """).fetchone()
                if used:
                    raise BackupError("Restore database is not empty")
        except psycopg.Error:
            raise BackupError("Could not check the restore database") from None
