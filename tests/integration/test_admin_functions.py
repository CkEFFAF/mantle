"""Instance administration functions, owner immutability and their catalog guarantees."""

import asyncio
import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg
import psycopg
import pytest
from conftest import ALICE, ALICE_ROOT, BOB, TEAM, TEAM_ROOT, DatabaseUrls, psycopg_url

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.admin_protocol import InstanceAdmin, InvalidSetting
from mantle.substrate.database import Database

APP_ADMIN_FUNCTIONS = {
    "trigger_position",
    "advance_trigger_position",
    "recover_workflow_wakes",
    "advance_cursor",
    "background_owners",
    "claim_first_admin",
    "claim_jobs",
    "claim_jobs_for",
    "supervision_due_runs",
    "supervision_queued_bots",
    "due_conversation_summaries",
    "due_conversation_episodes",
    "due_memory_maintenance",
    "research_report_projects",
    "defer_episode_job",
    "embedding_accounts_exist",
    "settle_memory_write",
    "clear_finished_summary_job",
    "complete_job",
    "consume_invite",
    "cursor",
    "events_after",
    "events_since",
    "instance_accounts",
    "instance_credential",
    "list_instance_accounts",
    "put_instance_account",
    "update_instance_account",
    "delete_instance_account",
    "set_instance_status",
    "list_models",
    "upsert_model",
    "role_template",
    "list_role_templates",
    "event_watermark",
    "enqueue",
    "fail_job",
    "issue_invite",
    "list_invites",
    "list_record_schemas",
    "job_health",
    "maintain_event_partitions",
    "maintain_memory_access_partitions",
    "purge_completed_jobs",
    "purge_context_traces",
    "record_longmemeval",
    "registration_policy",
    "record_schema",
    "retire_account_tokens",
    "revoke_invite",
    "update_settings",
}


def _hash(code: str) -> bytes:
    return hashlib.sha256(code.encode()).digest()


def _reset_admin(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as connection:
        connection.execute("DELETE FROM admin.invite_codes")
        connection.execute("UPDATE admin.instance_settings SET settings = '{}', version = 1")


@pytest.fixture
async def database(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    _reset_admin(migrated_database)
    database = await Database.open(migrated_database.app, min_size=1, max_size=4)
    try:
        yield database
    finally:
        await database.close()
        _reset_admin(migrated_database)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def instance_admin(request: pytest.FixtureRequest) -> InstanceAdmin:
    if request.param == "postgres":
        return PostgresInstanceAdmin(request.getfixturevalue("database"))
    return InMemoryInstanceAdmin(FakeClock(datetime.now(UTC)))


async def test_registration_policy_and_first_admin(instance_admin: InstanceAdmin) -> None:
    policy = await instance_admin.registration_policy()
    assert (policy.registration_mode, policy.mfa_required, policy.has_admin) == (
        "invite",
        "none",
        False,
    )
    assert await instance_admin.claim_first_admin(ALICE)
    assert not await instance_admin.claim_first_admin(BOB)
    assert (await instance_admin.registration_policy()).has_admin


async def test_settings_use_optimistic_versions_and_validation(
    instance_admin: InstanceAdmin,
) -> None:
    version = (await instance_admin.registration_policy()).settings_version
    new_version = await instance_admin.update_settings(version, {"registration_mode": "open"})
    assert new_version == version + 1
    assert await instance_admin.update_settings(version, {"registration_mode": "closed"}) is None
    policy = await instance_admin.registration_policy()
    assert (policy.registration_mode, policy.settings_version) == ("open", new_version)
    for patch in ({"registration_mode": "anyone"}, {"first_admin_id": str(BOB)}):
        with pytest.raises(InvalidSetting):
            await instance_admin.update_settings(policy.settings_version, patch)


async def test_invites_are_single_use_and_revocable(instance_admin: InstanceAdmin) -> None:
    expires = datetime.now(UTC) + timedelta(days=1)
    first, second = UUID(int=11), UUID(int=12)
    await instance_admin.issue_invite(first, _hash("first"), ALICE, expires)
    await instance_admin.issue_invite(second, _hash("second"), ALICE, expires)
    assert not await instance_admin.consume_invite(_hash("unknown"), BOB)
    assert await instance_admin.consume_invite(_hash("first"), BOB)
    assert not await instance_admin.consume_invite(_hash("first"), TEAM)
    assert await instance_admin.revoke_invite(second)
    assert not await instance_admin.revoke_invite(second)
    assert not await instance_admin.consume_invite(_hash("second"), BOB)
    invites = {invite.id: invite for invite in await instance_admin.list_invites()}
    assert invites[first].used_by == BOB
    assert invites[second].revoked_at is not None and invites[second].used_at is None


@pytest.mark.integration
async def test_expired_invites_cannot_be_used(
    migrated_database: DatabaseUrls, database: Database
) -> None:
    admin = PostgresInstanceAdmin(database)
    await admin.issue_invite(UUID(int=21), _hash("old"), ALICE, datetime.now(UTC) + timedelta(1))
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        connection.execute(
            "UPDATE admin.invite_codes SET created_at = now() - interval '2 days', "
            "expires_at = now() - interval '1 day'"
        )
    assert not await admin.consume_invite(_hash("old"), BOB)


@pytest.mark.integration
async def test_concurrent_claims_and_invite_use_succeed_once(database: Database) -> None:
    admin = PostgresInstanceAdmin(database)
    claims = await asyncio.gather(*(admin.claim_first_admin(UUID(int=n)) for n in range(1, 5)))
    assert sorted(claims) == [False, False, False, True]
    await admin.issue_invite(UUID(int=31), _hash("race"), ALICE, datetime.now(UTC) + timedelta(1))
    uses = await asyncio.gather(*(admin.consume_invite(_hash("race"), UUID(int=n)) for n in (5, 6)))
    assert sorted(uses) == [False, True]


@pytest.mark.integration
async def test_application_cannot_touch_admin_tables_directly(database: Database) -> None:
    async with database.unscoped_transaction() as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.fetch("SELECT * FROM admin.invite_codes")
    async with database.unscoped_transaction() as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.execute("UPDATE admin.instance_settings SET version = 99")


@pytest.mark.integration
async def test_group_editor_cannot_move_a_group_scope_to_themselves(database: Database) -> None:
    editor = TenantContext(user_id=ALICE, group_ids=(TEAM,), group_write_ids=(TEAM,))
    with pytest.raises(asyncpg.CheckViolationError, match="owner"):
        async with database.tenant_transaction(editor) as connection:
            await connection.execute(
                "UPDATE public.scopes SET id = $1, owner_kind = 'user', owner_id = $2 "
                "WHERE id = $3",
                f"{ALICE_ROOT}/moved",
                ALICE,
                TEAM_ROOT,
            )
    # Ordinary edits by the same editor still work; the change is rolled back afterwards.
    with pytest.raises(LookupError, match="roll back"):
        async with database.tenant_transaction(editor) as connection:
            assert (
                await connection.execute(
                    "UPDATE public.scopes SET title = 'renamed' WHERE id = $1", TEAM_ROOT
                )
                == "UPDATE 1"
            )
            raise LookupError("roll back")


@pytest.mark.integration
def test_maintenance_may_move_owners(migrated_database: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(migrated_database.owner)) as connection:
        connection.execute("SET LOCAL ROLE mantle_maintenance")
        moved = connection.execute(
            "UPDATE public.scopes SET id = %s, owner_kind = 'user', owner_id = %s WHERE id = %s",
            (f"{ALICE_ROOT}/moved", ALICE, TEAM_ROOT),
        )
        assert moved.rowcount == 1
        connection.rollback()


@pytest.mark.integration
def test_catalog_limits_the_application_to_admin_functions(
    migrated_database: DatabaseUrls,
) -> None:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        table_privileges = connection.execute(
            """
            SELECT table_name, privilege_type FROM information_schema.role_table_grants
            WHERE grantee = 'mantle_app' AND table_schema = 'admin'
            """
        ).fetchall()
        assert table_privileges == []
        executable = connection.execute(
            """
            SELECT p.proname, p.prosecdef, p.proconfig FROM pg_proc AS p
            JOIN pg_namespace AS n ON n.oid = p.pronamespace
            WHERE n.nspname = 'admin' AND has_function_privilege('mantle_app', p.oid, 'EXECUTE')
            """
        ).fetchall()
        assert {name for name, _, _ in executable} == APP_ADMIN_FUNCTIONS
        for name, definer, config in executable:
            assert definer, f"{name} must run as its owner"
            assert config and any(item.startswith("search_path=") for item in config), name

        unprotected = connection.execute(
            """
            SELECT relation.relname FROM pg_class AS relation
            JOIN pg_namespace AS schema ON schema.oid = relation.relnamespace
            WHERE schema.nspname = 'public' AND relation.relkind IN ('r', 'p')
              AND relation.relname <> 'alembic_version'
              AND NOT EXISTS (
                SELECT FROM pg_trigger AS trigger_
                WHERE trigger_.tgrelid = relation.oid
                  AND (trigger_.tgname = relation.relname || '_owner_immutable' OR EXISTS (
                    SELECT FROM pg_trigger AS parent_trigger
                    JOIN pg_inherits AS ancestry ON ancestry.inhparent = parent_trigger.tgrelid
                    JOIN pg_class AS parent ON parent.oid = ancestry.inhparent
                    WHERE ancestry.inhrelid = relation.oid
                      AND parent_trigger.oid = trigger_.tgparentid
                      AND parent_trigger.tgname = parent.relname || '_owner_immutable'
                  )))
            """
        ).fetchall()
        assert unprotected == []
