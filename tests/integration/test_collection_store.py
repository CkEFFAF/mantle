"""Collection store contract: the same cases against the fake and PostgreSQL (0055).

The private-value cases are the point: listings, bot reads and history never carry a private
value, the PostgreSQL column holds only ciphertext, and only ``reveal`` opens it.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import SecretBytes
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.collections import PostgresCollectionStore
from mantle.substrate.collections_fakes import InMemoryCollectionStore
from mantle.substrate.collections_protocol import (
    Collection,
    CollectionConflict,
    CollectionNotFound,
    CollectionStore,
    Field,
    InvalidCollection,
    Readers,
    Row,
    RowSource,
    SecretsUnavailable,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog

ME = TenantContext(OWNER)
THEM = TenantContext(STRANGER)
NOW = datetime(2026, 12, 19, 2, tzinfo=UTC)
KEYS = KeyRing(SecretBytes(b"k" * 32), {})
NUMBER = "110101199001011234"
FIELDS = (
    Field("kind", "证件", required=True),
    Field("number", "号码", private=True),
    Field("expires", "到期", "date", expiry=True),
)


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 55_000 + n)


def ids_collection(n: int = 1, key: str = "ids") -> Collection:
    return Collection(uid(n), key, "证件", "shield", "证件到期", "ids", Readers("none"), FIELDS)


@pytest.fixture
async def collection_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.daily_collections WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id=ANY(%s::uuid[])"
                " AND type='daily.secret.revealed'",
            ):
                conn.execute(sql, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> CollectionStore:
    if request.param == "postgres":
        db = request.getfixturevalue("collection_db")
        return PostgresCollectionStore(db, PostgresEventLog(db, SystemClock()), KEYS)
    return InMemoryCollectionStore()


async def test_collections_fields_and_isolation(store: CollectionStore) -> None:
    made = await store.create_collection(ME, ids_collection(), NOW)
    assert made.fields == FIELDS and made.row_count == 0 and made.version == 1
    with pytest.raises(CollectionConflict):
        await store.create_collection(ME, ids_collection(2), NOW)  # same key
    other = await store.create_collection(THEM, ids_collection(3), NOW)  # keys are per account
    assert [c.id for c in await store.collections(ME)] == [made.id]
    shared = await store.update_collection(
        ME, replace(made, name="证件与卡", readers=Readers("bots", (uid(90),))), NOW, expected=1
    )
    assert shared.name == "证件与卡" and shared.readers.allows(uid(90))
    assert not shared.readers.allows(uid(91)) and shared.version == 2
    with pytest.raises(CollectionConflict):
        await store.update_collection(ME, made, NOW, expected=1)
    archived = await store.update_collection(ME, replace(shared, archived=True), NOW, expected=2)
    assert await store.collections(ME) == []
    assert [c.id for c in await store.collections(ME, archived=True)] == [archived.id]
    for attempt in (
        store.get_collection(THEM, made.id),
        store.update_collection(THEM, made, NOW, expected=3),
        store.set_fields(THEM, made.id, FIELDS, NOW, expected=3),
        store.rows(THEM, made.id),
        store.rows_for_bots(THEM, made.id),
        store.save_row(THEM, Row(uid(4), made.id, {"kind": "x"}), {}, NOW),
    ):
        with pytest.raises(CollectionNotFound):
            await attempt
    assert other.id != made.id
    with pytest.raises(InvalidCollection):
        await store.create_collection(
            ME,
            replace(ids_collection(5, "bad"), fields=(Field("x", "X", "number", expiry=True),)),
            NOW,
        )


async def test_private_values_stay_out_of_every_listing(store: CollectionStore) -> None:
    made = await store.create_collection(ME, ids_collection(10), NOW)
    row = await store.save_row(
        ME,
        Row(uid(11), made.id, {"kind": "身份证", "expires": "2031-04-02"}),
        {"number": NUMBER},
        NOW,
    )
    assert row.secret_keys == ("number",) and "number" not in row.values
    pending = await store.save_row(
        ME,
        Row(uid(12), made.id, {"kind": "护照"}, source=RowSource("capture", "c1"), confirmed=False),
        {},
        NOW,
    )
    listed = await store.rows(ME, made.id)
    assert [r.id for r in listed] == [pending.id, row.id]
    assert NUMBER not in repr(listed) and NUMBER not in repr(await store.history(ME, row.id))
    # Search sees plain values only.
    assert [r.id for r in await store.rows(ME, made.id, text="身份")] == [row.id]
    assert await store.rows(ME, made.id, text="1101") == []
    # Bots get confirmed rows, and not even which private fields are filled.
    for_bots = await store.rows_for_bots(ME, made.id)
    assert [r.id for r in for_bots] == [row.id] and for_bots[0].secret_keys == ()
    assert NUMBER not in repr(for_bots)
    # Only reveal opens the value; another account cannot.
    assert await store.reveal(ME, row.id) == {"number": NUMBER}
    with pytest.raises(CollectionNotFound):
        await store.reveal(THEM, row.id)
    # Updates keep private values unless named; None clears one.
    kept = await store.save_row(ME, replace(row, values={"kind": "身份证"}), {}, NOW, expected=1)
    assert kept.secret_keys == ("number",) and kept.version == 2
    cleared = await store.save_row(ME, kept, {"number": None}, NOW, expected=2)
    assert cleared.secret_keys == () and await store.reveal(ME, row.id) == {}
    assert [v.version for v in await store.history(ME, row.id)] == [3, 2, 1]
    with pytest.raises(CollectionConflict):
        await store.save_row(ME, kept, {}, NOW, expected=2)


async def test_fields_change_moves_values(store: CollectionStore) -> None:
    made = await store.create_collection(ME, ids_collection(20), NOW)
    row = await store.save_row(
        ME, Row(uid(21), made.id, {"kind": "护照", "expires": "2027-02-14"}), {"number": "E1"}, NOW
    )
    # "number" becomes public, "expires" becomes private, "kind" is removed.
    swapped = (
        Field("number", "号码"),
        Field("expires", "到期", "date", private=True),
    )
    changed = await store.set_fields(ME, made.id, swapped, NOW, expected=1)
    assert changed.fields == swapped and changed.version == 2
    moved = await store.get_row(ME, row.id)
    assert moved.values == {"number": "E1"} and moved.secret_keys == ("expires",)
    assert await store.reveal(ME, row.id) == {"expires": "2027-02-14"}
    with pytest.raises(CollectionConflict):
        await store.set_fields(ME, made.id, swapped, NOW, expected=1)


async def test_rows_isolation_and_delete(store: CollectionStore) -> None:
    made = await store.create_collection(ME, ids_collection(30), NOW)
    row = await store.save_row(ME, Row(uid(31), made.id, {"kind": "学生证"}), {}, NOW)
    for attempt in (
        store.get_row(THEM, row.id),
        store.history(THEM, row.id),
        store.delete_row(THEM, row.id),
        store.save_row(THEM, replace(row, values={}), {}, NOW, expected=1),
    ):
        with pytest.raises(CollectionNotFound):
            await attempt
    assert (await store.get_collection(ME, made.id)).row_count == 1
    await store.delete_row(ME, row.id)
    with pytest.raises(CollectionNotFound):
        await store.get_row(ME, row.id)


async def test_concurrent_row_updates_have_one_winner(store: CollectionStore) -> None:
    made = await store.create_collection(ME, ids_collection(40), NOW)
    row = await store.save_row(ME, Row(uid(41), made.id, {"kind": "并发"}), {}, NOW)
    outcomes = await asyncio.gather(
        *(
            store.save_row(ME, replace(row, values={"kind": f"第{i}个"}), {}, NOW, expected=1)
            for i in range(5)
        ),
        return_exceptions=True,
    )
    assert sum(1 for o in outcomes if isinstance(o, Row)) == 1
    assert all(isinstance(o, (Row, CollectionConflict)) for o in outcomes)


@pytest.mark.integration
async def test_postgres_holds_only_ciphertext_and_audits_reveal(
    collection_db: Database, migrated_database: DatabaseUrls
) -> None:
    store = PostgresCollectionStore(
        collection_db, PostgresEventLog(collection_db, SystemClock()), KEYS
    )
    made = await store.create_collection(ME, ids_collection(50), NOW)
    row = await store.save_row(
        ME, Row(uid(51), made.id, {"kind": "身份证"}), {"number": NUMBER}, NOW
    )
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        raw = conn.execute(
            "SELECT data::text, secret::text FROM public.daily_rows WHERE id=%s", (row.id,)
        ).fetchone()
        versions = conn.execute(
            "SELECT string_agg(data::text || coalesce(secret::text,''), '') FROM"
            " public.daily_row_versions WHERE row_id=%s",
            (row.id,),
        ).fetchone()
    assert raw is not None and versions is not None
    assert NUMBER not in raw[0] and NUMBER not in raw[1] and '"kid"' in raw[1]
    assert NUMBER not in versions[0]
    await store.reveal(ME, row.id)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        audit = conn.execute(
            "SELECT payload::text FROM public.events WHERE owner_id=%s"
            " AND type='daily.secret.revealed'",
            (OWNER,),
        ).fetchall()
    assert len(audit) == 1 and str(row.id) in audit[0][0] and NUMBER not in audit[0][0]
    # Without the data key nothing private can be written or opened.
    blind = PostgresCollectionStore(
        collection_db, PostgresEventLog(collection_db, SystemClock()), None
    )
    with pytest.raises(SecretsUnavailable):
        await blind.reveal(ME, row.id)
