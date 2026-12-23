"""Run the provider account contract against the fake and PostgreSQL stores."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.providers import PostgresInstanceProviderStore, PostgresProviderStore
from mantle.substrate.providers_fakes import InMemoryProviderStore
from mantle.substrate.providers_protocol import (
    AccountChanges,
    AccountConflict,
    AccountDraft,
    AccountNotFound,
    CatalogModel,
    InstanceProviderStore,
    ProviderStore,
    SealedSecret,
    mask,
)

ALICE = UUID(int=2501)
BOB = UUID(int=2502)
LAB = UUID(int=2503)
ALICE_CTX = TenantContext(ALICE)
BOB_CTX = TenantContext(BOB, (LAB,), ())
CAROL_CTX = TenantContext(UUID(int=2504))
NEW_HINT = "sk-…0000"
SECRET = SealedSecret(b"\x01" * 40, "abcd1234")


@dataclass(slots=True)
class Stores:
    accounts: ProviderStore
    instance: InstanceProviderStore
    events: EventLog
    clock: FakeClock


@pytest.fixture
async def provider_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield db
    finally:
        await db.close()
        owners = [ALICE, BOB, CAROL_CTX.user_id]
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.provider_accounts WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
            conn.execute(
                "DELETE FROM public.model_enablement WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
            conn.execute("DELETE FROM admin.provider_accounts")
            conn.execute("DELETE FROM admin.models")
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("provider_db")
        events = PostgresEventLog(db, clock)
        return Stores(
            PostgresProviderStore(db, events), PostgresInstanceProviderStore(db), events, clock
        )
    memory = InMemoryEventLog(clock)
    fake = InMemoryProviderStore(memory)
    return Stores(fake, fake, memory, clock)


def _draft(number: int, label: str = "DeepSeek", **extra: object) -> AccountDraft:
    return AccountDraft(
        UUID(int=number),
        "deepseek",
        label,
        None,
        SECRET,
        "sk-…3f9a",
        **extra,  # type: ignore[arg-type]
    )


async def test_personal_accounts_stay_with_their_owner(stores: Stores) -> None:
    now = stores.clock.now()
    account = await stores.accounts.create(ALICE_CTX, _draft(2510), now)
    assert account.kind == "user" and account.status == "unchecked" and account.version == 1
    assert [a.id for a in await stores.accounts.list_accounts(ALICE_CTX)] == [account.id]
    assert await stores.accounts.list_accounts(BOB_CTX) == []
    with pytest.raises(AccountNotFound):
        await stores.accounts.credential(BOB_CTX, account.id)
    found, secret = await stores.accounts.credential(ALICE_CTX, account.id)
    assert found.id == account.id and secret == SECRET

    later = now + timedelta(minutes=1)
    renamed = await stores.accounts.update(
        ALICE_CTX, account.id, AccountChanges(label="Main", note="Lab budget"), 1, later
    )
    assert account.note == "" and renamed.note == "Lab budget"
    assert renamed.label == "Main" and renamed.version == 2 and renamed.status == "unchecked"
    with pytest.raises(AccountConflict):
        await stores.accounts.update(ALICE_CTX, account.id, AccountChanges(label="x"), 1, later)
    with pytest.raises(AccountNotFound):
        await stores.accounts.update(BOB_CTX, account.id, AccountChanges(label="x"), 2, later)
    await stores.accounts.set_status(ALICE_CTX, account.id, "ok", later)
    new_secret = SealedSecret(b"\x02" * 40, "abcd1234")
    rotated = await stores.accounts.update(
        ALICE_CTX, account.id, AccountChanges(secret=new_secret, masked_hint=NEW_HINT), 2, later
    )
    assert rotated.note == "Lab budget"
    assert rotated.status == "unchecked" and rotated.masked_hint == "sk-…0000"
    assert (await stores.accounts.credential(ALICE_CTX, account.id))[1] == new_secret

    await stores.accounts.set_enabled(ALICE_CTX, account.id, "deepseek-chat", False, later)
    assert await stores.accounts.enabled(ALICE_CTX) == {(account.id, "deepseek-chat"): False}
    with pytest.raises(AccountNotFound):
        await stores.accounts.set_enabled(BOB_CTX, account.id, "deepseek-chat", True, later)
    with pytest.raises(AccountNotFound):
        await stores.accounts.delete(BOB_CTX, account.id)
    await stores.accounts.delete(ALICE_CTX, account.id)
    assert await stores.accounts.list_accounts(ALICE_CTX) == []
    assert await stores.accounts.enabled(ALICE_CTX) == {}
    events = await stores.events.list(ALICE_CTX, types={"provider.created", "provider.deleted"})
    assert [event.type for event in events] == ["provider.created", "provider.deleted"]


async def test_instance_accounts_follow_their_allow_list(stores: Stores) -> None:
    now = stores.clock.now()
    shared = _draft(2520, "Lab OpenCode", allowed={"users": [], "groups": [str(LAB)]})
    personal = _draft(2521, "For Alice", allowed={"users": [str(ALICE)], "groups": []})
    await stores.instance.put_instance(shared, now)
    await stores.instance.put_instance(personal, now)
    assert [a.label for a in await stores.accounts.list_accounts(BOB_CTX)] == ["Lab OpenCode"]
    assert [a.label for a in await stores.accounts.list_accounts(ALICE_CTX)] == ["For Alice"]
    assert await stores.accounts.list_accounts(CAROL_CTX) == []
    offered = (await stores.accounts.list_accounts(BOB_CTX))[0]
    assert offered.kind == "instance" and offered.allowed == {}
    assert (await stores.accounts.credential(BOB_CTX, shared.id))[1] == SECRET
    with pytest.raises(AccountNotFound):
        await stores.accounts.credential(CAROL_CTX, shared.id)
    with pytest.raises(AccountNotFound):
        await stores.accounts.delete(BOB_CTX, shared.id)

    assert await stores.instance.update_instance(
        shared.id, AccountChanges(allowed={"users": [], "groups": [], "everyone": True}), now
    )
    assert [a.id for a in await stores.accounts.list_accounts(CAROL_CTX)] == [shared.id]
    listed = await stores.instance.list_instance()
    assert [a.label for a in listed] == ["For Alice", "Lab OpenCode"]
    assert listed[1].allowed["everyone"] is True
    await stores.instance.set_instance_status(shared.id, "ok", now)
    assert (await stores.accounts.list_accounts(CAROL_CTX))[0].status == "ok"
    assert await stores.instance.delete_instance(shared.id)
    assert not await stores.instance.delete_instance(shared.id)
    assert await stores.accounts.list_accounts(CAROL_CTX) == []


async def test_catalog_upserts_models(stores: Stores) -> None:
    now = stores.clock.now()
    entry = CatalogModel("deepseek", "deepseek-chat", {"context": 65536}, [{"in": 0.27}], now)
    await stores.instance.upsert_model(entry)
    await stores.instance.upsert_model(
        CatalogModel("deepseek", "deepseek-chat", {"context": 131072}, [], now)
    )
    models = await stores.instance.list_models()
    assert [(m.model, m.info["context"]) for m in models] == [("deepseek-chat", 131072)]


def test_masks_show_only_a_prefix_and_the_last_four() -> None:
    assert mask("sk-0123456789abcdef") == "sk-…cdef"
    assert mask("short") == "…"
