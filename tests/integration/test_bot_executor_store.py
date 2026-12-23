"""0076 compatibility with existing ACP settings, role isolation and sealed action history."""

import secrets
from datetime import timedelta

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls
from isolated_postgres import isolated_database
from pydantic import SecretBytes
from research_fixtures import uid
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.protocol import JsonObject
from mantle.core.secrets import KeyRing
from mantle.substrate.action_restore import restore
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.actions_protocol import Action
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.protocol import UnitOfWork

pytestmark = pytest.mark.integration
DEVICE = uid(821)
NATIVE: JsonObject = {"kind": "native"}
LEGACY: JsonObject = {
    "kind": "acp",
    "device_id": str(DEVICE),
    "agent": "codex",
    "cwd": "/work",
    "options": {"mode": "review"},
}
EXECUTOR: JsonObject = {**LEGACY, "kind": "local_agent", "fallback": "wait"}


def _draft(index: int) -> BotDraft:
    return BotDraft(uid(index), "helper", "Helper", "#4f46e5", sample_template())


async def test_executor_and_account_placement_are_independent_in_storage(task_db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    store = PostgresBotStore(task_db, PostgresEventLog(task_db, clock))
    original = await store.create(ALICE, _draft(822), clock.now())
    assert original.runtime == NATIVE
    assert await store.get(BOB, original.id) is None
    placements = (uid(823), DEVICE)
    local = await store.update(
        ALICE, original.id, BotChanges(allowed_devices=placements, runtime=LEGACY), 1, clock.now()
    )
    assert local.runtime == LEGACY and tuple(local.allowed_devices) == placements
    async with task_db.tenant_transaction(ALICE) as conn:
        assert (
            await conn.fetchval("SELECT executor FROM public.bots WHERE id=$1", original.id)
            == EXECUTOR
        )
    fallback = await store.update(
        ALICE, original.id, BotChanges(runtime={**LEGACY, "fallback": "native"}), 2, clock.now()
    )
    assert fallback.runtime == {**LEGACY, "fallback": "native"}
    quality = await store.update(
        ALICE,
        original.id,
        BotChanges(runtime={"kind": "native", "profile": "quality"}),
        3,
        clock.now(),
    )
    assert (
        quality.runtime == {"kind": "native", "profile": "quality"}
        and tuple(quality.allowed_devices) == placements
    )
    assert await store.list_bots(ALICE) == [quality]
    assert not await store.list_bots(BOB)


async def test_upgrade_preserves_legacy_fields_and_encrypted_undo(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    clock = FakeClock(SystemClock().now())
    ring = KeyRing(SecretBytes(secrets.token_bytes(32)), {})
    with isolated_database(database_urls) as target:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", target.owner)
        command.upgrade(config, "0075")
        with psycopg.connect(target.admin) as admin:
            # The current store also reads this later column (0100).
            admin.execute("ALTER TABLE public.bots ADD COLUMN style text NOT NULL DEFAULT ''")
            admin.execute(
                """INSERT INTO auth.users (id, username, email, password_hash, status, created_at)
                VALUES (%s, 'executor_alice', 'executor@example.test', 'fixture-only', 'active', %s)""",
                (ALICE.user_id, clock.now()),
            )
        db = await Database.open(target.app, min_size=1, max_size=2)
        db.action_keys = ring
        try:
            now = clock.now()
            bots = PostgresBotStore(db, PostgresEventLog(db, clock))
            alice = await bots.create(ALICE, _draft(825), now)
            bob = await bots.create(BOB, _draft(826), now)
            async with db.tenant_transaction(BOB) as conn:
                await conn.execute("UPDATE public.bots SET runtime=$2 WHERE id=$1", bob.id, LEGACY)
            async with db.tenant_transaction(ALICE) as conn:
                await conn.execute(
                    """
                    INSERT INTO public.devices (
                        id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,
                        excluded,public_key,cert_serial,cert_expires_at,enrolled_at,
                        last_inventory_at,protocol_version,client_version
                    ) VALUES ($1,'user',$2,'Workstation','{}','{}','{}',$3,'{}',$4,'ae99',$5,$6,$6,4,'0.1.0')
                """,
                    DEVICE,
                    ALICE.user_id,
                    b"h" * 32,
                    b"k" * 32,
                    now + timedelta(days=1),
                    now,
                )
                await conn.execute(
                    "UPDATE public.bots SET version=2,allowed_devices=$2 WHERE id=$1",
                    alice.id,
                    [DEVICE],
                )
            action = Action(
                id=uid(827),
                target_owner_id=ALICE.user_id,
                scope_id=alice.scope_id,
                actor="user",
                actor_id=ALICE.user_id,
                action="bot.settings",
                target_id=alice.id,
                before_version=1,
                after_version=2,
                undoable=True,
                sensitive=True,
                created_at=now,
            )
            await PostgresActionStore(db).add(ALICE, action, {"runtime": LEGACY})
            async with db.tenant_transaction(ALICE) as conn:
                envelope = await conn.fetchval(
                    "SELECT undo FROM public.action_log WHERE id=$1", action.id
                )
                assert envelope and "codex" not in str(envelope)
        finally:
            await db.close()

        command.upgrade(config, "0076")
        db = await Database.open(target.app, min_size=1, max_size=2)
        db.action_keys = ring
        try:
            events = PostgresEventLog(db, clock)
            bots = PostgresBotStore(db, events)
            migrated = await bots.get(BOB, bob.id)
            assert migrated and migrated.runtime == LEGACY
            assert migrated.version == bob.version and migrated.updated_at == bob.updated_at
            async with db.tenant_transaction(BOB) as conn:
                assert (
                    await conn.fetchval("SELECT executor FROM public.bots WHERE id=$1", bob.id)
                    == EXECUTOR
                )
            async with db.tenant_transaction(ALICE) as conn:
                assert await conn.fetchval(
                    "SELECT executor FROM public.bots WHERE id=$1", alice.id
                ) == {"kind": "native", "profile": "chat"}
                assert (
                    await conn.fetchval("SELECT undo FROM public.action_log WHERE id=$1", action.id)
                    == envelope
                )
                assert await conn.fetchval(
                    """SELECT attacl IS NULL FROM pg_catalog.pg_attribute
                       WHERE attrelid='public.bots'::regclass AND attname='executor'"""
                )
            writer = PostgresMemoryWriterStore(db, events, UUID7Source(clock))

            async def apply(row: Action, inverse: JsonObject, work: UnitOfWork) -> None:
                await restore(db, ALICE, row, inverse, work, clock, writer)

            await PostgresActionStore(db).undo(ALICE, action.id, clock.now(), apply)
            restored = await bots.get(ALICE, alice.id)
            assert restored and restored.version == 3 and restored.runtime == LEGACY
        finally:
            await db.close()

        command.downgrade(config, "0075")
        db = await Database.open(target.app, min_size=1, max_size=2)
        try:
            for ctx, bot_id in ((ALICE, alice.id), (BOB, bob.id)):
                async with db.tenant_transaction(ctx) as conn:
                    assert (
                        await conn.fetchval("SELECT runtime FROM public.bots WHERE id=$1", bot_id)
                        == LEGACY
                    )
        finally:
            await db.close()
