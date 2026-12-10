"""Run the folder grant and approval contract against the fake and PostgreSQL stores."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.device_access_protocol import (
    AccessNotFound,
    ApprovalDraft,
    ApprovalUse,
    DeviceAccessStore,
    FolderGrant,
)
from mantle.substrate.events import PostgresEventLog

ALICE = TenantContext(UUID(int=4501))
BOB = TenantContext(UUID(int=4502))
LAPTOP = UUID(int=4520)
BOT = UUID(int=4530)
NOW = SystemClock().now()


@pytest.fixture
async def access_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    owners = [ALICE.user_id, BOB.user_id]
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for tenant, suffix in ((ALICE, "alice"), (BOB, "bob")):
            conn.execute(
                """
                INSERT INTO auth.users (id, username, email, password_hash, status, created_at)
                VALUES (%s, %s, %s, 'fixture-only', 'active', CURRENT_TIMESTAMP)
                """,
                (tenant.user_id, f"f01_{suffix}", f"f01-{suffix}@example.test"),
            )
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    async with db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            """
            INSERT INTO public.devices (
                id, owner_kind, owner_id, name, labels, projects, inventory, inventory_hash,
                excluded, public_key, cert_serial, cert_expires_at, enrolled_at,
                last_inventory_at, protocol_version, client_version
            ) VALUES ($1, 'user', $2, 'Laptop', '{}', '{}', '{}', $3, '{}', $4, $5, $6, $7, $7,
                      4, '0.1.0')
            """,
            LAPTOP,
            ALICE.user_id,
            b"h" * 32,
            b"k" * 32,
            "f01",
            NOW + timedelta(days=30),
            NOW,
        )
    await PostgresBotStore(db, PostgresEventLog(db, SystemClock())).create(
        ALICE, BotDraft(BOT, "helper", "Helper", "#4f46e5", sample_template()), NOW
    )
    try:
        yield db
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM public.approvals WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.device_folder_grants WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM auth.users WHERE id = ANY(%s::uuid[])",
            ):
                conn.execute(statement, (owners,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> DeviceAccessStore:
    if request.param == "postgres":
        return PostgresDeviceAccessStore(request.getfixturevalue("access_db"))
    return InMemoryDeviceAccessStore(lambda ctx, thing: ctx == ALICE and thing in (LAPTOP, BOT))


def _grant(grant_id: int, root: str, **changes: object) -> FolderGrant:
    values: dict[str, object] = {
        "id": UUID(int=grant_id),
        "device_id": LAPTOP,
        "root": root,
        "op_class": "shell",
        "bot_id": None,
        "uses_left": None,
        "created_at": NOW,
        **changes,
    }
    return FolderGrant(**values)  # type: ignore[arg-type]


async def test_grants_cover_folders_and_counted_grants_run_out(store: DeviceAccessStore) -> None:
    await store.grant(ALICE, _grant(1, "/work"))
    await store.grant(ALICE, _grant(2, "/tmp", uses_left=2, bot_id=BOT))
    preview = await store.use(ALICE, LAPTOP, "shell", "/tmp/x", BOT, consume=False)
    assert preview == "/tmp"
    assert await store.use(BOB, LAPTOP, "shell", "/tmp/x", BOT, consume=False) is None
    assert await store.use(ALICE, LAPTOP, "files.read", "/tmp/x", BOT, consume=False) is None
    assert await store.use(ALICE, LAPTOP, "shell", "/work/project", BOT)
    assert not await store.use(ALICE, LAPTOP, "files.write", "/work/project", BOT)
    assert not await store.use(ALICE, LAPTOP, "shell", "/workshop", BOT)
    assert await store.use(ALICE, LAPTOP, "shell", "/tmp/a", BOT)
    assert await store.use(ALICE, LAPTOP, "shell", "/tmp/b", BOT)
    assert not await store.use(ALICE, LAPTOP, "shell", "/tmp/c", BOT)
    assert [g.root for g in await store.grants(ALICE, LAPTOP)] == ["/work"]

    assert not await store.use(BOB, LAPTOP, "shell", "/work/project", BOT)
    assert await store.grants(BOB, LAPTOP) == []
    with pytest.raises(AccessNotFound):
        await store.grant(BOB, _grant(3, "/"))
    with pytest.raises(AccessNotFound):
        await store.revoke(BOB, UUID(int=1))
    await store.revoke(ALICE, UUID(int=1))
    assert not await store.use(ALICE, LAPTOP, "shell", "/work/project", BOT)


async def test_approvals_are_decided_once_and_grant_the_folder(store: DeviceAccessStore) -> None:
    use = ApprovalUse(UUID(int=40), "shell.exec", "approved arguments")
    detail = {"fingerprint": use.fingerprint}
    draft = ApprovalDraft(
        UUID(int=10), LAPTOP, BOT, "shell.exec", "/work", task_id=use.task_id, detail=detail
    )
    asked = await store.request(ALICE, draft, NOW)
    assert (asked.status, asked.op_class, asked.detail) == ("pending", "shell", detail)
    await store.attach_message(ALICE, asked.id, UUID(int=99))
    assert [a.id for a in await store.approvals(ALICE)] == [asked.id]
    assert await store.approvals(BOB) == []
    assert await store.get(BOB, asked.id) is None
    with pytest.raises(AccessNotFound):
        await store.request(BOB, replace(draft, id=UUID(int=15)), NOW)
    with pytest.raises(AccessNotFound):
        await store.decide(BOB, asked.id, True, True, UUID(int=11), NOW)

    decided = await store.decide(ALICE, asked.id, True, False, UUID(int=11), NOW)
    assert (decided.status, decided.message_id, decided.remember) == (
        "approved",
        UUID(int=99),
        False,
    )
    with pytest.raises(AccessNotFound):
        await store.decide(ALICE, asked.id, True, True, UUID(int=12), NOW)
    (once,) = await store.grants(ALICE, LAPTOP)
    assert (once.root, once.uses_left, once.bot_id) == ("/work", 1, BOT)
    assert not await store.use(ALICE, LAPTOP, "shell", "/work", BOT)
    assert not await store.use(ALICE, LAPTOP, "shell", "/work/child", BOT, use)
    another_task = replace(use, task_id=UUID(int=41))
    assert not await store.use(ALICE, LAPTOP, "shell", "/work", BOT, another_task)
    changed_command = replace(use, fingerprint="changed arguments")
    assert not await store.use(ALICE, LAPTOP, "shell", "/work", BOT, changed_command)
    assert await store.use(ALICE, LAPTOP, "shell", "/work", BOT, use) == "/work"
    assert await store.grants(ALICE, LAPTOP) == []

    again = await store.request(
        ALICE, ApprovalDraft(UUID(int=20), LAPTOP, BOT, "files.write", "/w"), NOW
    )
    await store.decide(ALICE, again.id, True, True, UUID(int=21), NOW)
    (standing,) = await store.grants(ALICE, LAPTOP)
    assert (standing.op_class, standing.uses_left) == ("files.write", None)
    denied = await store.request(
        ALICE, ApprovalDraft(UUID(int=30), LAPTOP, BOT, "files.read", "/r"), NOW
    )
    assert (
        await store.decide(ALICE, denied.id, False, False, UUID(int=31), NOW)
    ).status == "denied"
    assert len(await store.grants(ALICE, LAPTOP)) == 1
    assert [a.id for a in await store.approvals(ALICE, status=None)][0] in {
        denied.id,
        again.id,
        asked.id,
    }
