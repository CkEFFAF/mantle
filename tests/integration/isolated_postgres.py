"""Empty named database on the disposable integration cluster, with bootstrap privileges."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from conftest import DatabaseUrls, psycopg_url
from psycopg import sql
from sqlalchemy.engine import make_url


def assert_bootstrap_privileges(conn: psycopg.Connection) -> None:
    access = conn.execute("""
        SELECT has_database_privilege('mantle_app', d.oid, 'CONNECT'),
               has_database_privilege('mantle_backup', d.oid, 'CONNECT'),
               NOT EXISTS (
                   SELECT FROM aclexplode(COALESCE(d.datacl, acldefault('d', d.datdba))) acl
                   WHERE acl.grantee = 0 AND acl.privilege_type IN ('CONNECT', 'TEMPORARY')
               ),
               NOT has_schema_privilege('mantle_app', 'public', 'CREATE'),
               NOT has_schema_privilege('mantle_backup', 'public', 'CREATE')
        FROM pg_database d WHERE d.datname = current_database()
    """).fetchone()
    assert access == (True, True, True, True, True)


@contextmanager
def isolated_database(database_urls: DatabaseUrls) -> Iterator[DatabaseUrls]:
    name = "mantle_test_" + uuid4().hex
    identifier = sql.Identifier(name)
    admin = psycopg_url(database_urls.admin)

    def url(dsn: str) -> str:
        return make_url(psycopg_url(dsn)).set(database=name).render_as_string(hide_password=False)

    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} OWNER mantle_owner").format(identifier))
    try:
        with psycopg.connect(url(admin)) as conn:
            conn.execute("CREATE EXTENSION vector WITH SCHEMA public")
            conn.execute(
                sql.SQL("REVOKE CONNECT, TEMPORARY ON DATABASE {} FROM PUBLIC").format(identifier)
            )
            conn.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO mantle_app,mantle_backup").format(
                    identifier
                )
            )
            # Match bootstrap.sh for the new database, reusing the existing cluster roles.
            conn.execute("""
                REVOKE CREATE ON SCHEMA public FROM PUBLIC;
                GRANT USAGE ON SCHEMA public TO mantle_app, mantle_maintenance, mantle_backup;
                ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO mantle_maintenance;
                ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
                    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO mantle_maintenance;
                ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
                    GRANT SELECT ON TABLES TO mantle_backup;
                ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
                    GRANT SELECT ON SEQUENCES TO mantle_backup
            """)
            assert_bootstrap_privileges(conn)
        yield DatabaseUrls(
            url(admin), url(database_urls.owner), url(database_urls.app), url(database_urls.backup)
        )
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {}").format(identifier))
