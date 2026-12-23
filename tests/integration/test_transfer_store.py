import asyncio
import hashlib
from dataclasses import replace
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from test_device_access_store import ALICE, BOB, LAPTOP, NOW
from test_device_access_store import access_db as access_db

from mantle.substrate.database import Database
from mantle.substrate.notifications import listen
from mantle.substrate.transfers import PostgresTransferStore
from mantle.substrate.transfers_fakes import InMemoryTransferStore
from mantle.substrate.transfers_protocol import (
    Change,
    Transfer,
    TransferBusy,
    TransferConflict,
    TransferMissing,
    TransferStore,
)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> TransferStore:
    if request.param == "postgres":
        db: Database = request.getfixturevalue("access_db")
        return PostgresTransferStore(db)
    return InMemoryTransferStore(lambda ctx, d: ctx == ALICE and d == LAPTOP)


COPY = Transfer(UUID(int=801), LAPTOP, "/a", LAPTOP, "/b", "fail", 3, NOW, NOW)


async def test_transfer_receipts_are_isolated_ordered_and_fenced(store: TransferStore) -> None:
    with pytest.raises(TransferMissing):
        await store.create(BOB, COPY)
    with pytest.raises(TransferMissing):
        await store.create(ALICE, replace(COPY, dest_device=UUID(int=999)))
    await store.create(ALICE, COPY)
    assert not await store.get(BOB, COPY.id) and not await store.recent(BOB)
    with pytest.raises(TransferMissing):
        await store.change(BOB, COPY, Change("cancelled"), NOW)
    with pytest.raises(TransferConflict):
        await store.create(ALICE, COPY)
    current = await store.change(ALICE, COPY, Change("running", 5, "f" * 64), NOW)
    first = await store.change(ALICE, current, Change("running", chunk="a" * 64, length=3), NOW)
    paused = await store.change(ALICE, first, Change("paused"), NOW)
    with pytest.raises(TransferConflict):
        await store.change(ALICE, first, Change("running", chunk="b" * 64, length=2), NOW)
    with pytest.raises(TransferConflict):
        await store.change(ALICE, paused, Change("done"), NOW)
    second = await store.change(ALICE, paused, Change("running"), NOW)
    with pytest.raises(TransferConflict):
        await store.change(ALICE, second, Change("verifying"), NOW)
    with pytest.raises(TransferConflict):
        await store.change(ALICE, second, Change("running", 5, "a" * 64), NOW)
    final = await store.change(ALICE, second, Change("running", chunk="b" * 64, length=2), NOW)
    checking = await store.change(ALICE, final, Change("verifying"), NOW)
    assert (
        checking.manifest_sha256 == hashlib.sha256(bytes.fromhex("a" * 64 + "b" * 64)).hexdigest()
    )
    with pytest.raises(TransferConflict):
        await store.change(ALICE, checking, Change("cancelled"), NOW)
    done = await store.change(ALICE, checking, Change("done"), NOW)
    assert done.bytes_done == 5 and await store.recent(ALICE) == [done]
    with pytest.raises(TransferConflict):
        await store.change(ALICE, done, Change("running"), NOW)


async def test_limit_three_active_per_device_across_resume(store: TransferStore) -> None:
    for i in range(3):
        await store.create(ALICE, replace(COPY, id=UUID(int=801 + i)))
    another = replace(COPY, id=UUID(int=811))
    with pytest.raises(TransferBusy):
        await store.create(ALICE, another)
    paused = await store.change(ALICE, COPY, Change("paused"), NOW)
    await store.create(ALICE, another)
    with pytest.raises(TransferBusy):
        await store.change(ALICE, paused, Change("running"), NOW)
    await store.change(ALICE, another, Change("cancelled"), NOW)
    resumed = await store.change(ALICE, paused, Change("running"), NOW)
    assert resumed.revision == 2


async def test_selected_name_is_fenced_and_persisted_across_resume(store: TransferStore) -> None:
    item = replace(COPY, id=UUID(int=9900), on_conflict="rename")
    await store.create(ALICE, item)
    with pytest.raises(TransferConflict):
        await store.change(ALICE, item, Change("running", size=5, digest="a" * 64), NOW)
    chosen = await store.change(ALICE, item, Change("running", destination="/b (1)"), NOW)
    assert chosen.dest_resolved and chosen == await store.get(ALICE, item.id)
    with pytest.raises(TransferConflict):
        await store.change(ALICE, chosen, Change("running", destination="/b (2)"), NOW)
    paused = await store.change(ALICE, chosen, Change("paused"), NOW)
    resumed = await store.change(ALICE, paused, Change("running"), NOW)
    assert resumed.dest_resolved and resumed.dest_path == "/b (1)"
    await store.change(ALICE, resumed, Change("cancelled"), NOW)


@pytest.mark.integration
async def test_committed_transfer_changes_notify_only_the_owner_id(
    migrated_database: DatabaseUrls, access_db: Database
) -> None:
    store = PostgresTransferStore(access_db)
    channel = "mantle_transfers"
    expected = (channel, str(ALICE.user_id))
    async with listen(migrated_database.app, [channel]) as notices:
        await store.create(ALICE, COPY)
        assert await asyncio.wait_for(notices.get(), 3) == expected
        item = await store.change(ALICE, COPY, Change("running", 3, "f" * 64), NOW)
        assert await asyncio.wait_for(notices.get(), 3) == expected
        item = await store.change(ALICE, item, Change("running", chunk="a" * 64, length=3), NOW)
        assert await asyncio.wait_for(notices.get(), 3) == expected
        assert (await store.recent(ALICE))[0].bytes_done == 3
        with pytest.raises(TransferConflict):
            await store.change(ALICE, COPY, Change("cancelled"), NOW)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(notices.get(), 0.1)
        await store.change(ALICE, item, Change("paused"), NOW)
        assert await asyncio.wait_for(notices.get(), 3) == expected


async def test_direct_copy_receipts_arrive_in_batches(store: TransferStore) -> None:
    await store.create(ALICE, COPY)
    with pytest.raises(TransferConflict):
        await store.change(ALICE, COPY, Change("running", chunks=("a" * 64,)), NOW)
    item = await store.change(ALICE, COPY, Change("running", 8, "f" * 64), NOW)
    for route in ("direct_lan", "direct_overlay"):
        item = await store.change(ALICE, item, Change("running", route=route), NOW)
        assert item.route == route
    parts = tuple(character * 64 for character in "abc")
    for wrong in ((*parts, "d" * 64), ("nothex",)):
        with pytest.raises(TransferConflict):
            await store.change(ALICE, item, Change("running", chunks=wrong), NOW)
    item = await store.change(ALICE, item, Change("running", chunks=parts[:1]), NOW)
    assert item.bytes_done == 3
    item = await store.change(ALICE, item, Change("running", chunks=parts[1:]), NOW)
    assert item.bytes_done == 8 and await store.get(ALICE, item.id) == item
    item = await store.change(ALICE, item, Change("verifying"), NOW)
    assert item.manifest_sha256 == hashlib.sha256(bytes.fromhex("".join(parts))).hexdigest()
    with pytest.raises(TransferConflict):
        await store.change(ALICE, item, Change("running", route="via_server"), NOW)
