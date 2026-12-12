"""Office lock fences, saved versions and conversion jobs on both implementations."""

import asyncio
from datetime import timedelta

import pytest
from test_group_store import group_db as group_db
from test_library import ROOT, put
from test_library import libraries as libraries
from test_library import library_db as library_db

from mantle.files.office import Office
from mantle.files.office_access import Access
from mantle.files.office_locks import LockConflict
from mantle.files.office_preview import convert, get_preview, request_preview
from mantle.substrate.library_protocol import Conflict, Invalid, Missing, OfficePreview

SOURCE = b"PK\x03\x04office"
PDF = b"%PDF-1.4\npreview\n%%EOF"


async def opened(lib, item, write=True):
    office = Office(lib, Access(lib.user, item.id, lib.ids(), lib.ids(), write))
    await office.open(item.current_version_id, lib.clock.now() + timedelta(minutes=30))
    return office


async def test_locks_fence_all_mutations(libraries):
    lib, _, clock = libraries
    folder = await lib.create(ROOT, "Project")
    item = await put(lib, "one.docx", SOURCE, parent=folder.id)
    pending = await lib.begin(ROOT, item.name, 1, item=item.id, expected=1)
    await lib.part(pending.id, 1, b"a")
    digest = await lib.prepare(pending.id)
    office = await opened(lib, item)
    await office.lock("LOCK", "test", seconds=60)
    for op in (
        lib.publish(pending.id, digest),
        lib.begin(ROOT, item.name, 1, item=item.id, expected=1),
        lib.revert(item.id, item.current_version_id, 1),
        lib.change(item.id, 1, name="renamed.docx"),
        lib.change(folder.id, 1, action="delete"),
    ):
        with pytest.raises(Conflict):
            await op
    file = await office.prepare("test")
    updated = await office.stage(SOURCE + b"!")
    clock.advance(timedelta(seconds=60))
    with pytest.raises(LockConflict):
        await office.publish(file, "test", updated)
    assert (await lib.get(item.id)).version == 1
    await lib.change(folder.id, 1, action="delete")
    with pytest.raises(Missing):
        await office.read()


async def test_save_is_versioned_and_stale_windows_cannot_clobber(libraries):
    lib, _, _ = libraries
    item = await put(lib, "test.odt", SOURCE)
    office = await opened(lib, item)
    stale = await opened(lib, item)
    await office.lock("LOCK", "edit")
    file = await office.prepare("edit")
    first = await office.stage(SOURCE + b"1")
    second = await office.stage(SOURCE + b"2")
    results = await asyncio.gather(
        office.publish(file, "edit", first),
        office.publish(file, "edit", second),
        return_exceptions=True,
    )
    assert sum(isinstance(r, Conflict) for r in results) == 1
    current = await office.prepare("edit")
    assert current.item.current_version_id in results
    saved = await office.publish(current, "edit", current.blob.sha256)
    assert saved == current.item.current_version_id
    assert len(await lib.versions(item.id)) == 2
    await stale.read()
    with pytest.raises(LockConflict):
        await stale.prepare("edit")
    await office.lock("UNLOCK", "edit")
    with pytest.raises(LockConflict):
        await stale.lock("LOCK", "new")
    updated = await stale.read()
    interrupted = await stale.contents(updated)
    assert await anext(interrupted)
    await interrupted.aclose()
    with pytest.raises(LockConflict):
        await stale.lock("LOCK", "new")
    assert b"".join([part async for part in await stale.contents(updated)]).startswith(SOURCE)
    await stale.lock("LOCK", "new")
    await stale.prepare("new")
    await stale.lock("UNLOCK", "new")
    restored = await lib.revert(item.id, item.current_version_id, 2)
    assert restored.version == 3


async def test_only_owner_active_edit_handle_and_zip_content(libraries):
    lib, other, clock = libraries
    item = await put(lib, "test.ods", SOURCE)
    office = await opened(lib, item)
    view = await opened(lib, item, False)
    assert (await view.read()).info()["ReadOnly"]
    with pytest.raises(Missing):
        await view.lock("LOCK", "view")
    with pytest.raises(Missing):
        await view.prepare(None)
    with pytest.raises(Invalid):
        await office.stage(b"<html>invalid</html>")
    with pytest.raises(Missing):
        await Office(other, office.access).read()
    held = await office.lock("LOCK", "lock")
    async with lib.store.transaction(lib.ctx) as tx:
        row = await tx.office_handle(office.access.launch)
    now = clock.now()
    preview = OfficePreview(item.id, item.current_version_id, lib.ids(), "pending", now)
    async with lib.store.transaction(lib.ctx, write=True) as tx:
        await tx.save_office_preview(preview)
    async with lib.store.transaction(other.ctx, write=True) as tx:
        assert await tx.office_lock(item.id) is None
        assert not await tx.office_locked(item.id, now)
        assert await tx.office_preview(item.id, item.current_version_id) is None
        with pytest.raises(Missing):
            await tx.office_handle(row.id)
        await tx.set_office_lock(item.id, None)
    for method, args in (
        ("save_office_handle", (row, now)),
        ("save_office_preview", (preview,)),
        ("set_office_lock", (item.id, held)),
    ):
        with pytest.raises(Conflict):
            async with lib.store.transaction(other.ctx, write=True) as tx:
                await getattr(tx, method)(*args)
    assert await office.lock("GET_LOCK", None) == held
    clock.advance(timedelta(minutes=30))
    with pytest.raises(Missing):
        await office.read()


async def test_preview_deduplicates_immutable_versions_and_purges_references(libraries):
    lib, other, clock = libraries
    item = await put(lib, "test.docx", SOURCE)
    key, version = item.id, item.current_version_id
    initial, dup = await asyncio.gather(
        request_preview(lib, key, version), request_preview(lib, key, version, retry=True)
    )
    assert initial == dup
    assert await get_preview(lib, key, version) == (initial, None)
    new = await put(lib, item.name, SOURCE + b"NEW", item=key, expected=1)
    calls = []

    async def fake(data, ext):
        calls.append((data, ext))
        return PDF

    await convert(lib, key, version, initial.attempt, fake)
    await convert(lib, key, version, initial.attempt, fake)
    assert calls == [(SOURCE, "docx")]
    row, cached = await get_preview(lib, key, version)
    assert row.state == "ready" and cached.refcount == 1 and cached.size == len(PDF)
    assert await request_preview(lib, key, version, retry=True) == row
    with pytest.raises(Missing):
        await get_preview(other, key, version)
    with pytest.raises(Missing):
        await get_preview(lib, key, new.current_version_id)
    second = await request_preview(lib, key, new.current_version_id)
    await convert(lib, key, new.current_version_id, second.attempt, fake)
    assert calls[-1] == (SOURCE + b"NEW", "docx")
    assert (await get_preview(lib, key, version))[1].refcount == 2
    await lib.change(key, 2, action="delete")
    with pytest.raises(Missing):
        await get_preview(lib, key, version)
    clock.advance(timedelta(days=31))
    await lib.maintain(purge=True)
    async with lib.store.transaction(lib.ctx) as tx:
        assert await tx.office_preview(key, version) is None
        assert (await tx.blob(cached.sha256)).refcount == 0


async def test_conversion_failure_explicit_retry_and_superseded_worker(libraries):
    lib, _, clock = libraries
    file = await put(lib, "test.pptx", SOURCE)
    key, version = file.id, file.current_version_id

    async def failed(data, ext):
        return b"<html>failure</html>"

    first = await request_preview(lib, key, version)
    await convert(lib, key, version, first.attempt, failed)
    assert (await request_preview(lib, key, version)).state == "failed"
    second = await request_preview(lib, key, version, retry=True)
    assert second.attempt != first.attempt

    async def supersede(data, ext):
        clock.advance(timedelta(minutes=11))
        assert (await get_preview(lib, key, version))[0].state == "failed"
        await request_preview(lib, key, version, retry=True)
        return PDF

    await convert(lib, key, version, second.attempt, supersede)
    waiting, blob = await get_preview(lib, key, version)
    assert waiting.attempt != second.attempt and waiting.state == "pending" and blob is None

    async def large(data, ext):
        return PDF

    lib.quota = len(SOURCE) + len(PDF) - 1
    await convert(lib, key, version, waiting.attempt, large)
    assert (await get_preview(lib, key, version))[0].state == "failed"


async def test_invalid_replacement_denied_for_an_already_open_editor(libraries):
    lib, _, _ = libraries
    file = await put(lib, "replaced.docx", SOURCE)
    office = await opened(lib, file)
    await put(lib, file.name, b"not a document", item=file.id, expected=1)
    with pytest.raises(Invalid):
        await office.read()
    with pytest.raises(Invalid):
        await office.lock("LOCK", "new")
    with pytest.raises(Invalid):
        await office.prepare("new")
