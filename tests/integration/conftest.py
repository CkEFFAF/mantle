"""PostgreSQL isolation tests use a disposable, initially empty database."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from secrets import token_hex
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from mantle.substrate.protocol import ScopeOwner

ROOT = Path(__file__).resolve().parents[2]
TEST_ADMIN = "MANTLE_TEST_ADMIN_DATABASE_URL"
TEST_OWNER = "MANTLE_TEST_MIGRATION_DATABASE_URL"
TEST_APP = "MANTLE_TEST_DATABASE_URL"

ALICE = UUID("01937fc9-2900-7000-8000-000000000001")
BOB = UUID("01937fc9-2900-7000-8000-000000000002")
TEAM = UUID("01937fc9-2900-7000-8000-000000000003")
SEED_SCOPES = (
    ScopeOwner("alice-private", "user", ALICE),
    ScopeOwner("bob-private", "user", BOB),
    ScopeOwner("global-settings", "global", ALICE),
    ScopeOwner("team-project", "group", TEAM),
    ScopeOwner("different-group", "group", ALICE),
    ScopeOwner("different-user", "user", TEAM),
)


@dataclass(frozen=True, slots=True)
class DatabaseUrls:
    admin: str
    owner: str
    app: str


def psycopg_url(dsn: str) -> str:
    return make_url(dsn).set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def database_urls() -> Iterator[DatabaseUrls]:
    admin, owner, app = (os.environ.get(key) for key in (TEST_ADMIN, TEST_OWNER, TEST_APP))
    if admin and owner and app:
        yield DatabaseUrls(admin, owner, app)
        return
    if admin or owner or app:
        pytest.fail(f"Configure all of {TEST_ADMIN}, {TEST_OWNER}, and {TEST_APP}")

    required = os.environ.get("MANTLE_REQUIRE_DATABASE_TESTS") == "1"
    try:
        from docker.errors import DockerException
        from testcontainers.postgres import PostgresContainer
    except ImportError:
        if required:
            pytest.fail(
                "PostgreSQL isolation tests need Testcontainers or a configured test database"
            )
        pytest.skip("Testcontainers or a configured PostgreSQL isolation test database is required")
    passwords = {role: token_hex(16) for role in ("postgres", "mantle_owner", "mantle_app")}
    try:
        container = PostgresContainer(
            "pgvector/pgvector:pg16",
            username="postgres",
            password=passwords["postgres"],
            dbname="mantle_tests",
            driver="psycopg",
        )
    except DockerException as error:
        if required:
            pytest.fail(f"Could not connect to Docker for PostgreSQL isolation tests: {error}")
        pytest.skip("Docker or a configured PostgreSQL isolation test database is required")
    container.with_env("MANTLE_OWNER_PASSWORD", passwords["mantle_owner"])
    container.with_env("MANTLE_APP_PASSWORD", passwords["mantle_app"])
    container.with_volume_mapping(
        str(ROOT / "migrations" / "bootstrap.sh"),
        "/docker-entrypoint-initdb.d/10-mantle-roles.sh",
        "ro",
    )

    with container:
        base = make_url(container.get_connection_url())
        yield DatabaseUrls(
            base.render_as_string(hide_password=False),
            base.set(username="mantle_owner", password=passwords["mantle_owner"]).render_as_string(
                hide_password=False
            ),
            base.set(username="mantle_app", password=passwords["mantle_app"]).render_as_string(
                hide_password=False
            ),
        )


@pytest.fixture(scope="session")
def migrated_database(database_urls: DatabaseUrls) -> Iterator[DatabaseUrls]:
    config = Config(str(ROOT / "alembic.ini"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("MANTLE_MIGRATION_DATABASE_URL", database_urls.owner)
        with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
            assert connection.execute("SELECT to_regclass('public.scopes')").fetchone() == (
                None,
            ), "The isolation suite requires an empty, disposable Mantle test database"

        command.upgrade(config, "head")
        try:
            command.downgrade(config, "base")
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                assert connection.execute(
                    "SELECT to_regtype('public.owner_kind'), to_regclass('public.scopes')"
                ).fetchone() == (None, None)

            command.upgrade(config, "head")
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                        "VALUES (%s, %s, %s, 'project')",
                        [(scope.id, scope.owner_kind, scope.owner_id) for scope in SEED_SCOPES],
                    )
            yield database_urls
        finally:
            command.downgrade(config, "base")
