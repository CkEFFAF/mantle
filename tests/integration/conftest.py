"""PostgreSQL isolation tests use a disposable, initially empty database."""

import asyncio
import gc
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from secrets import token_hex
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
from uvicorn import Config as ServerConfig

from mantle.core.roles import SCHEMA_HEAD
from mantle.core.tenancy import GLOBAL_OWNER_ID
from mantle.substrate.protocol import Owner, ScopeOwner

ROOT = Path(__file__).resolve().parents[2]
TEST_ADMIN = "MANTLE_TEST_ADMIN_DATABASE_URL"
TEST_OWNER = "MANTLE_TEST_MIGRATION_DATABASE_URL"
TEST_APP = "MANTLE_TEST_DATABASE_URL"
TEST_BACKUP = "MANTLE_TEST_BACKUP_DATABASE_URL"
POSTGRES_IMAGE = (
    "pgvector/pgvector:pg16@sha256:e6d8e5e37ceb25639628e11ca011b90ff6f2b7beb9c2698b2575f3b0038a4c30"
)

ALICE = UUID("01937fc9-2900-7000-8000-000000000001")
BOB = UUID("01937fc9-2900-7000-8000-000000000002")
TEAM = UUID("01937fc9-2900-7000-8000-000000000003")
ALICE_ROOT = f"user:{ALICE}"
BOB_ROOT = f"user:{BOB}"
GLOBAL_ROOT = f"global:{GLOBAL_OWNER_ID}"
TEAM_ROOT = f"group:{TEAM}"
SEED_SCOPES = (
    ScopeOwner(ALICE_ROOT, Owner.user(ALICE)),
    ScopeOwner(BOB_ROOT, Owner.user(BOB)),
    ScopeOwner(GLOBAL_ROOT, Owner.global_()),
    ScopeOwner(TEAM_ROOT, Owner.group(TEAM)),
    # Same UUIDs under a different owner kind must not match.
    ScopeOwner(f"group:{ALICE}", Owner.group(ALICE)),
    ScopeOwner(f"user:{TEAM}", Owner.user(TEAM)),
)


@dataclass(frozen=True, slots=True)
class DatabaseUrls:
    admin: str
    owner: str
    app: str
    backup: str


def psycopg_url(dsn: str) -> str:
    return make_url(dsn).set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.hookimpl(optionalhook=True)
def pytest_asyncio_loop_factories(
    item: pytest.Item,
) -> dict[str, Callable[[], asyncio.AbstractEventLoop]]:
    if item.path.name not in ("event_delivery_load.py", "library_transfer.py"):
        return {"asyncio": asyncio.new_event_loop}
    mode = os.environ.get("MANTLE_TEST_WORKSPACE_EVENT_LOOP", "auto")
    if mode == "asyncio":
        return {"control": asyncio.new_event_loop}
    if mode != "auto":
        raise pytest.UsageError("MANTLE_TEST_WORKSPACE_EVENT_LOOP must be auto or asyncio")
    factory = ServerConfig("mantle.gateway.app:create_app", log_config=None).get_loop_factory()
    assert factory is not None
    return {"gateway": factory}


@pytest.fixture(scope="module", autouse=True)
def release_module_cycles() -> Iterator[None]:
    """Retire discarded gateways between independent integration modules.

    FastAPI routers and dependency graphs retain cycles after lifespan shutdown.
    Leave the normal collector and every deadline enabled inside each test.
    """
    yield
    gc.collect()


@pytest.fixture(scope="session")
def database_urls() -> Iterator[DatabaseUrls]:
    keys = (TEST_ADMIN, TEST_OWNER, TEST_APP, TEST_BACKUP)
    admin, owner, app, backup = (os.environ.get(key) for key in keys)
    if admin and owner and app and backup:
        yield DatabaseUrls(admin, owner, app, backup)
        return
    if admin or owner or app or backup:
        pytest.fail(f"Configure all of {', '.join(keys)}")

    required = os.environ.get("MANTLE_REQUIRE_DATABASE_TESTS") == "1"
    try:
        from docker.errors import DockerException
        from testcontainers.community.postgres import PostgresContainer
    except ImportError:
        try:
            from docker.errors import DockerException
            from testcontainers.postgres import PostgresContainer
        except ImportError:
            PostgresContainer = None  # type: ignore[assignment,misc]
    if PostgresContainer is None:
        if required:
            pytest.fail(
                "PostgreSQL isolation tests need Testcontainers or a configured test database"
            )
        pytest.skip("Testcontainers or a configured PostgreSQL isolation test database is required")
    roles = ("postgres", "mantle_owner", "mantle_app", "mantle_backup")
    passwords = {role: token_hex(16) for role in roles}
    image = os.environ.get("MANTLE_TEST_POSTGRES_IMAGE", POSTGRES_IMAGE)
    try:
        container = PostgresContainer(
            image,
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
    container.with_env("MANTLE_BACKUP_PASSWORD", passwords["mantle_backup"])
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
            base.set(
                username="mantle_backup", password=passwords["mantle_backup"]
            ).render_as_string(hide_password=False),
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

        command.upgrade(config, "0001")
        try:
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                        "VALUES (%s, %s, %s, 'project')",
                        [(scope.id, scope.owner.kind, scope.owner.id) for scope in SEED_SCOPES],
                    )
            command.upgrade(config, "0004")
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                connection.execute(
                    "INSERT INTO auth.users (id, username, email, password_hash, status, created_at) "
                    "VALUES (%s, 'upgrade_fixture', 'upgrade@example.test', 'fixture-only', "
                    "'active', CURRENT_TIMESTAMP)",
                    (ALICE,),
                )
            command.upgrade(config, "0018")
            old_project = f"{ALICE_ROOT}/project:before-records"
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                connection.execute(
                    "INSERT INTO public.scopes (id, owner_kind, owner_id, kind, parent_id, title) "
                    "VALUES (%s, 'user', %s, 'project', %s, 'Preexisting project')",
                    (old_project, ALICE, ALICE_ROOT),
                )
            command.upgrade(config, "0028")
            old_bot, old_task, old_conversation = (UUID(int=n) for n in (2901, 2902, 2903))
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                connection.execute(
                    "INSERT INTO public.bots "
                    "(id, owner_kind, owner_id, slug, name, avatar_color, role, scope_id, "
                    "permission_mode, created_at, updated_at) "
                    "VALUES (%s, 'user', %s, 'legacy', 'Legacy', '#123456', 'assistant@1', "
                    "%s, '{}', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (old_bot, ALICE, ALICE_ROOT),
                )
                connection.execute(
                    "INSERT INTO public.tasks "
                    "(id, owner_kind, owner_id, bot_id, conversation_id, title, created_by, "
                    "created_at, updated_at) VALUES (%s, 'user', %s, %s, %s, 'Legacy task', "
                    "'{}', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (old_task, ALICE, old_bot, old_conversation),
                )
            command.upgrade(config, "0036a")
            legacy_chat, legacy_first, legacy_second, first_summary, second_summary = (
                UUID(int=n) for n in (2911, 2912, 2913, 2914, 2915)
            )
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                connection.execute(
                    "INSERT INTO public.conversations (id, owner_kind, owner_id, kind, scope_id, "
                    "created_at, updated_at, last_message_at) VALUES "
                    "(%s, 'user', %s, 'direct', %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (legacy_chat, ALICE, ALICE_ROOT),
                )
                for message_id, summary_id, content in (
                    (legacy_first, first_summary, "迁移第一段"),
                    (legacy_second, second_summary, "字" * 301),
                ):
                    connection.execute(
                        "INSERT INTO public.messages (id, owner_kind, owner_id, conversation_id, author_kind, "
                        "author_id, role, content, text, status, created_at) VALUES "
                        "(%s, 'user', %s, %s, 'user', %s, 'user', '[]', %s, 'complete', CURRENT_TIMESTAMP)",
                        (message_id, ALICE, legacy_chat, ALICE, content),
                    )
                    connection.execute(
                        "INSERT INTO public.summaries (id, owner_kind, owner_id, conversation_id, upto_message_id, "
                        "content, kind, created_at, trust) VALUES "
                        "(%s, 'user', %s, %s, %s, %s, 'manual', CURRENT_TIMESTAMP, 'internal')",
                        (summary_id, ALICE, legacy_chat, message_id, content),
                    )
            command.upgrade(config, "head")
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                assert connection.execute(
                    "SELECT version_num FROM public.alembic_version"
                ).fetchone() == (SCHEMA_HEAD,)
                assert connection.execute(
                    "SELECT id, message_ids, summary FROM public.episodes "
                    "WHERE source_id = %s AND legacy_summary ORDER BY through_message_id",
                    (legacy_chat,),
                ).fetchall() == [
                    (first_summary, [legacy_first], "迁移第一段"),
                    (second_summary, [legacy_first, legacy_second], "字" * 300),
                ]
                assert connection.execute(
                    "SELECT payload->>'episode_id' FROM admin.jobs WHERE owner_id = %s "
                    "AND kind = 'memory.embed' AND payload ? 'episode_id' ORDER BY idempotency_key",
                    (ALICE,),
                ).fetchall() == [(str(first_summary),), (str(second_summary),)]
                assert connection.execute(
                    "SELECT count(*) FROM public.summaries WHERE conversation_id = %s",
                    (legacy_chat,),
                ).fetchone() == (2,)
                connection.execute(
                    "DELETE FROM admin.jobs WHERE owner_id = %s AND kind = 'memory.embed' AND payload ? 'episode_id'",
                    (ALICE,),
                )
                connection.execute(
                    "DELETE FROM public.episodes WHERE source_id = %s", (legacy_chat,)
                )
                connection.execute(
                    "DELETE FROM public.summaries WHERE conversation_id = %s", (legacy_chat,)
                )
                connection.execute(
                    "DELETE FROM public.messages WHERE conversation_id = %s", (legacy_chat,)
                )
                connection.execute("DELETE FROM public.conversations WHERE id = %s", (legacy_chat,))
                assert connection.execute(
                    "SELECT conversation_id FROM public.tasks WHERE id = %s", (old_task,)
                ).fetchone() == (old_conversation,)
                with pytest.raises(psycopg.errors.ForeignKeyViolation), connection.transaction():
                    connection.execute(
                        "UPDATE public.tasks SET conversation_id = %s WHERE id = %s",
                        (UUID(int=2904), old_task),
                    )
                connection.execute("DELETE FROM public.tasks WHERE id = %s", (old_task,))
                connection.execute("DELETE FROM public.bots WHERE id = %s", (old_bot,))
                backfill = connection.execute(
                    "SELECT r.id, v.body FROM public.records AS r "
                    "JOIN public.record_versions AS v ON v.record_id = r.id AND v.owner_id = r.owner_id "
                    "WHERE r.scope_id = %s AND r.type = 'project' AND v.version = 1",
                    (old_project,),
                ).fetchone()
                assert backfill is not None and backfill[0].version == 7
                assert backfill[1] == {"title": "Preexisting project", "status": "active"}
                connection.execute("DELETE FROM public.scopes WHERE id = %s", (old_project,))
                rows = connection.execute("SELECT id, owner_kind, owner_id FROM public.scopes")
                assert set(rows.fetchall()) == {
                    (scope.id, scope.owner.kind, scope.owner.id) for scope in SEED_SCOPES
                }
                assert connection.execute(
                    "SELECT username FROM auth.users WHERE id = %s", (ALICE,)
                ).fetchone() == ("upgrade_fixture",)

            command.downgrade(config, "0004")
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                assert connection.execute(
                    "SELECT to_regclass('public.events'), to_regclass('admin.event_cursors'), "
                    "(SELECT username FROM auth.users WHERE id = %s)",
                    (ALICE,),
                ).fetchone() == (None, None, "upgrade_fixture")

            command.downgrade(config, "0001")
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                assert connection.execute(
                    "SELECT to_regnamespace('admin'), count(*) FROM public.scopes"
                ).fetchone() == (None, len(SEED_SCOPES))
            command.upgrade(config, "head")
            yield database_urls
        finally:
            command.downgrade(config, "base")
            with psycopg.connect(psycopg_url(database_urls.admin)) as connection:
                assert connection.execute(
                    "SELECT to_regtype('public.owner_kind'), to_regclass('public.scopes')"
                ).fetchone() == (None, None)
