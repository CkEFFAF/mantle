"""Run every registered tenant read against two users and both implementations."""

import asyncio
from collections.abc import Awaitable, Callable

import asyncpg
import psycopg
import pytest
from conftest import ALICE, BOB, SEED_SCOPES, TEAM, DatabaseUrls, psycopg_url

from mantle.core.tenancy import TenantContext
from mantle.substrate.database import TenantRepository, check_database
from mantle.substrate.fakes import InMemoryScopeRepository
from mantle.substrate.protocol import MissingTenantContext, ScopeRepository
from mantle.substrate.repository import PostgresScopeRepository

ALICE_CONTEXT = TenantContext(user_id=ALICE, group_ids=(TEAM,))
BOB_CONTEXT = TenantContext(user_id=BOB, group_ids=())

TENANT_READS: dict[str, Callable[[ScopeRepository, TenantContext], Awaitable[list[str]]]] = {
    "list_ids": lambda repository, context: repository.list_ids(context),
}


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def scope_repository(request: pytest.FixtureRequest) -> ScopeRepository:
    if request.param == "postgres":
        database = request.getfixturevalue("migrated_database")
        return PostgresScopeRepository(database.app)
    return InMemoryScopeRepository(SEED_SCOPES)


@pytest.mark.parametrize("query_name", TENANT_READS)
def test_registered_read_isolated(scope_repository: ScopeRepository, query_name: str) -> None:
    async def run() -> None:
        query = TENANT_READS[query_name]
        assert await query(scope_repository, ALICE_CONTEXT) == [
            "alice-private",
            "global-settings",
            "team-project",
        ]
        assert await query(scope_repository, BOB_CONTEXT) == ["bob-private", "global-settings"]

    asyncio.run(run())


def test_scope_list_bounds_and_context(scope_repository: ScopeRepository) -> None:
    async def run() -> None:
        with pytest.raises(MissingTenantContext):
            await scope_repository.list_ids(None)
        with pytest.raises(ValueError):
            await scope_repository.list_ids(ALICE_CONTEXT, limit=0)
        assert await scope_repository.list_ids(BOB_CONTEXT, limit=1) == ["bob-private"]

    asyncio.run(run())


def test_transaction_refuses_missing_context_before_opening_connection() -> None:
    async def run() -> None:
        repository = TenantRepository("not-a-connection-url")
        with pytest.raises(MissingTenantContext):
            async with repository.transaction(None):
                pytest.fail("The body of a tenant transaction requires a context")

    asyncio.run(run())


@pytest.mark.integration
def test_catalog_forces_isolation_on_all_application_tables(
    migrated_database: DatabaseUrls,
) -> None:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        extensions = connection.execute("SELECT extname FROM pg_extension").fetchall()
        assert {"vector", "pg_trgm", "citext"} <= {extension[0] for extension in extensions}
        columns = connection.execute(
            """
            SELECT relation.relname, relation.relrowsecurity, relation.relforcerowsecurity,
              EXISTS (SELECT FROM pg_attribute WHERE attrelid = relation.oid
                      AND attname = 'owner_id' AND NOT attisdropped),
              EXISTS (SELECT FROM pg_attribute WHERE attrelid = relation.oid
                      AND attname = 'owner_kind' AND NOT attisdropped),
              EXISTS (SELECT FROM pg_policy WHERE polrelid = relation.oid AND polname = 'tenant')
            FROM pg_class AS relation JOIN pg_namespace AS schema ON schema.oid = relation.relnamespace
            WHERE schema.nspname = 'public' AND relation.relkind IN ('r', 'p')
              AND relation.relname <> 'alembic_version'
            """
        ).fetchall()
        assert any(table[0] == "scopes" for table in columns)
        for name, *checks in columns:
            assert all(checks), f"{name} lacks an owner column or its forced tenant policy"
        assert connection.execute(
            """
            SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolreplication,
                   pg_has_role(rolname, 'mantle_owner', 'MEMBER')
            FROM pg_roles WHERE rolname = 'mantle_app'
            """
        ).fetchone() == (False, False, False, False, False, False)


@pytest.mark.integration
def test_role_access_and_database_readiness(migrated_database: DatabaseUrls) -> None:
    for dsn in (migrated_database.owner, migrated_database.app):
        with psycopg.connect(psycopg_url(dsn)) as connection:
            assert connection.execute("SELECT id FROM public.scopes").fetchall() == []
    assert asyncio.run(check_database(migrated_database.app))
    assert not asyncio.run(check_database(migrated_database.owner))
    repository = PostgresScopeRepository(migrated_database.admin)
    with pytest.raises(RuntimeError, match="require the mantle_app database role"):
        asyncio.run(repository.list_ids(ALICE_CONTEXT))


@pytest.mark.integration
def test_database_enforces_writes_and_rolls_back(migrated_database: DatabaseUrls) -> None:
    async def run() -> None:
        repository = PostgresScopeRepository(migrated_database.app)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with repository.transaction(ALICE_CONTEXT) as connection:
                await connection.execute(
                    "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                    "VALUES ('other-write', 'user', $1, 'project')",
                    BOB,
                )

        with pytest.raises(RuntimeError, match="rollback sample transaction"):
            async with repository.transaction(ALICE_CONTEXT) as connection:
                assert (
                    await connection.execute(
                        "DELETE FROM public.scopes WHERE id = 'global-settings'"
                    )
                    == "DELETE 0"
                )
                assert (
                    await connection.execute(
                        "UPDATE public.scopes SET title = 'updated' WHERE id = 'bob-private'"
                    )
                    == "UPDATE 0"
                )
                await connection.execute(
                    "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                    "VALUES ('rollback-target', 'user', $1, 'project')",
                    ALICE,
                )
                raise RuntimeError("rollback sample transaction")

        assert "rollback-target" not in await repository.list_ids(ALICE_CONTEXT)

    asyncio.run(run())


@pytest.mark.integration
def test_tenant_settings_expire_at_the_transaction_boundary(
    migrated_database: DatabaseUrls,
) -> None:
    with psycopg.connect(psycopg_url(migrated_database.app), autocommit=True) as connection:
        with connection.transaction():
            connection.execute("SELECT set_config('mantle.user_id', %s, true)", (str(ALICE),))
            connection.execute("SELECT set_config('mantle.group_ids', %s, true)", (f"{{{TEAM}}}",))
            assert len(connection.execute("SELECT id FROM public.scopes").fetchall()) == 3
        assert connection.execute("SELECT id FROM public.scopes").fetchall() == []
