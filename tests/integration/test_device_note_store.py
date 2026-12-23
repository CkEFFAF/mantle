"""Both stores keep device notes to their owner, and the owner's word above a bot's (0108)."""

from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID, uuid5

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_device_store import OTHER, OWNER
from test_device_store import registry_db as registry_db

from mantle.core.clock import SystemClock
from mantle.substrate.database import Database
from mantle.substrate.device_notes import PostgresDeviceNoteStore
from mantle.substrate.device_notes_fakes import InMemoryDeviceNoteStore
from mantle.substrate.device_notes_protocol import (
    MAX_NOTES,
    DeviceNote,
    DeviceNoteStore,
    NoteConflict,
    NoteLocked,
    NoteMissing,
    TooManyNotes,
)

LAB, DESK, THEIRS = UUID(int=1371), UUID(int=1372), UUID(int=1373)
OWNS = {LAB: OWNER.user_id, DESK: OWNER.user_id, THEIRS: OTHER.user_id}
BOT = UUID(int=1380)
NOW = SystemClock().now().replace(microsecond=0)


@dataclass
class Case:
    notes: DeviceNoteStore


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def case(request: pytest.FixtureRequest) -> Case:
    if request.param == "fake":
        return Case(InMemoryDeviceNoteStore(lambda ctx, d: OWNS.get(d) == ctx.user_id))
    urls: DatabaseUrls = request.getfixturevalue("migrated_database")
    database: Database = request.getfixturevalue("registry_db")
    with psycopg.connect(psycopg_url(urls.admin)) as conn:
        for number, (device, owner) in enumerate(OWNS.items()):
            conn.execute(
                """
                INSERT INTO public.devices
                    (id, owner_kind, owner_id, name, labels, projects, excluded, public_key, cert_serial,
                     cert_expires_at, enrolled_at, last_inventory_at, inventory, inventory_hash,
                     client_version, protocol_version)
                VALUES (%s, 'user', %s, 'Lab', '{}', '{}', '{}', %s, %s, %s, %s, %s, '{}', %s, '0.3.6', 4)
                """,
                (device, owner, bytes([number + 71] * 32), f"a71{number}",
                 NOW + timedelta(days=9), NOW, NOW, bytes(32)),
            )  # fmt: skip
    return Case(PostgresDeviceNoteStore(database))


def note(title: str, device: UUID = LAB, *, owner: bool = False, at: int = 0) -> DeviceNote:
    when = NOW + timedelta(minutes=at)
    return DeviceNote(
        uuid5(BOT, f"{title}{device}{owner}{at}"), device, "software", title, f"{title} 在 /opt",
        owner, None if owner else BOT, None if owner else "Codex", 1, when, when,
    )  # fmt: skip


async def test_a_bots_note_is_replaced_by_title_but_never_the_owners(case: Case) -> None:
    store = case.notes
    first = await store.observe(OWNER, note("Conda"))
    second = await store.observe(OWNER, replace(note("conda", at=1), body="改到 /data"))
    assert (second.id, second.version, second.body) == (first.id, 2, "改到 /data")
    assert second.created_at == first.created_at and second.checked_at > first.checked_at
    mine = await store.edit(OWNER, replace(second, title="Conda 环境", body="我改过"))
    assert mine.confirmed and mine.version == 3 and mine.author_name == "Codex"
    with pytest.raises(NoteLocked):
        await store.observe(OWNER, note("conda 环境", at=2))
    with pytest.raises(NoteConflict):
        await store.edit(OWNER, replace(second, body="旧版本"))
    with pytest.raises(NoteConflict):
        await store.add(OWNER, note("CONDA 环境", owner=True))
    other = await store.observe(OWNER, note("CUDA", at=5))
    with pytest.raises(NoteConflict):
        await store.edit(OWNER, replace(other, title="conda 环境"))
    # The owner's first, although the other is newer.
    assert await store.of_device(OWNER, LAB) == [mine, other]
    assert await store.confirmed(OWNER, [LAB, DESK]) == [mine]
    assert await store.confirmed(OWNER, [DESK]) == []
    with pytest.raises(ValueError):
        await store.observe(OWNER, note("自封", owner=True))


async def test_notes_belong_to_the_owner_of_the_device(case: Case) -> None:
    store = case.notes
    saved = await store.add(OWNER, note("路径", owner=True))
    for write in (store.observe(OTHER, note("别人")), store.add(OTHER, note("别人", owner=True))):
        with pytest.raises(NoteMissing):
            await write
    with pytest.raises(NoteMissing):
        await store.observe(OWNER, note("没有这台", UUID(int=9)))
    with pytest.raises(NoteMissing):
        await store.edit(OTHER, saved)
    with pytest.raises(NoteMissing):
        await store.edit(OWNER, replace(saved, device_id=DESK))
    assert not await store.remove(OTHER, LAB, saved.id)
    assert not await store.remove(OWNER, DESK, saved.id)
    assert await store.of_device(OTHER, LAB) == [] and await store.counts(OTHER) == {}
    assert await store.confirmed(OTHER, [LAB]) == []
    assert await store.counts(OWNER) == {LAB: 1}
    assert await store.remove(OWNER, LAB, saved.id) and await store.counts(OWNER) == {}


async def test_a_device_has_room_for_a_fixed_number(case: Case) -> None:
    for n in range(MAX_NOTES):
        await case.notes.observe(OWNER, note(f"n{n}"))
    with pytest.raises(TooManyNotes):
        await case.notes.observe(OWNER, note("one more"))
    with pytest.raises(TooManyNotes):
        await case.notes.add(OWNER, note("mine", owner=True))
    await case.notes.observe(OWNER, note("n1", at=1))  # Replacing still works.
    await case.notes.observe(OWNER, note("elsewhere", DESK))


def test_a_note_is_checked() -> None:
    good = note("x")
    for bad in ({"title": ""}, {"title": "a\nb"}, {"body": ""}, {"body": "x" * 4001},
                {"kind": "secret"}, {"body": "\x00"}):  # fmt: skip
        with pytest.raises(ValueError):
            replace(good, **bad)  # type: ignore[arg-type]
