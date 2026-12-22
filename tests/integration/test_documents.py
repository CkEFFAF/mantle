"""The same snapshot and journal contract for memory and PostgreSQL."""

import asyncio
import json
from datetime import timedelta

import pytest
from pycrdt import Doc, Text, XmlElement, XmlFragment, XmlText
from test_group_store import group_db as group_db
from test_library import OTHER, ROOT
from test_library import libraries as libraries
from test_library import library_db as library_db

from mantle.core.settings import Settings
from mantle.files.documents import Documents, difference, merged
from mantle.substrate.library_protocol import (
    SNAPSHOT,
    Conflict,
    Invalid,
    Missing,
    StorageUnavailable,
)
from mantle.worker import library_worker


def opened(doc):
    client = Doc()
    client.apply_update(merged(doc))
    return str(client.get("body", type=Text))


async def test_merge_recover_replay_and_concurrent_snapshots(libraries):
    lib, other, clock = libraries
    docs = Documents(lib)
    item, original = await docs.publish(await docs.create(ROOT, "Draft", "markdown"))
    key = item.id
    assert item.name == "Draft.md" and original.seq == 0
    assert await docs.list(ROOT, None, 5) == [(item, "markdown")]
    assert not await docs.list(ROOT, key, 5)
    for operation in (
        Documents(other).get(key),
        Documents(other).prepare(key),
        Documents(other).update(key, b"\x00\x00"),
        Documents(other).list(ROOT, None, 3),
        Documents(other).create(ROOT, "Alien", "markdown"),
        docs.create(OTHER, "Bad", "markdown"),
    ):
        with pytest.raises(Missing):
            await operation
    async with other.store.transaction(other.ctx) as tx:
        with pytest.raises(Missing):
            await tx.document(key)
        assert not await tx.documents(ROOT, None, 10)
    with pytest.raises(Conflict):
        async with other.store.transaction(other.ctx, write=True) as tx:
            await tx.save_document(original, None, None)
    left = Doc({"body": Text("起点")})
    right = Doc({"body": Text("第二份")})
    await asyncio.gather(docs.update(key, left.get_update()), docs.update(key, right.get_update()))
    row, changed = await docs.update(key, left.get_update())
    assert not changed and row.seq == 2
    assert "起点" in opened(row) and "第二份" in opened(row)
    left.apply_update(difference(row, left.get_state()))
    assert str(left["body"]) == opened(row)
    await docs.compact(key, 1)
    reopened = Documents(lib)
    row = (await reopened.get(key))[1]
    assert not row.pending and row.compacted == 2 and opened(row) == str(left["body"])
    plan = await reopened.prepare(key)
    a, b = await asyncio.gather(reopened.publish(plan), reopened.publish(plan))
    assert a == b and a[1].snapshot_seq == 2
    assert len(await lib.versions(key)) == 2
    _, blob = await lib.content(key)
    assert b"".join(
        [chunk async for chunk in await lib.stream(blob, 0, blob.size)]
    ).decode() == opened(row)
    with pytest.raises(Conflict):
        await lib.begin(ROOT, item.name, 1, item=key, expected=2)
    with pytest.raises(Conflict):
        await lib.revert(key, original.snapshot_version_id, 2)
    await lib.change(key, 2, action="delete")
    with pytest.raises(Missing):
        await docs.update(key, right.get_update())
    assert not await docs.list(ROOT, None, 3)
    clock.advance(timedelta(days=32))
    await lib.maintain(purge=True)
    async with lib.store.transaction(lib.ctx) as tx:
        with pytest.raises(Missing):
            await tx.document(key)


async def test_text_is_written_as_a_whole_and_keeps_what_others_did(libraries):
    lib, other, _ = libraries
    docs = Documents(lib)
    item, row = await docs.publish(
        await docs.create(ROOT, "Note", "markdown", "# 甲😀\n\n旧的一段\n尾")
    )
    assert opened(row) == "# 甲😀\n\n旧的一段\n尾" and row.seq == row.snapshot_seq == 0
    peer = Doc()  # Someone has it open while the text is replaced.
    peer.apply_update(merged(row))

    async def write(seq, text, service=docs):
        return await service.write(item.id, seq, text, await service.stage(text.encode()))

    with pytest.raises(Missing):
        await write(0, "x", Documents(other))
    saved, row = await write(0, "# 甲😀\n\n新的🚲一段\n尾")
    assert opened(row) == "# 甲😀\n\n新的🚲一段\n尾" and row.seq == row.snapshot_seq == 1
    _, blob = await lib.content(item.id)
    raw = b"".join([chunk async for chunk in await lib.stream(blob, 0, blob.size)])
    assert raw.decode() == opened(row) and saved.version == 2
    assert (await write(1, opened(row)))[1].seq == 1  # Nothing changed, nothing is written.
    with pytest.raises(Conflict):
        await write(0, "stale")
    vector = peer.get_state()
    text = peer.get("body", type=Text)
    text.insert(len(text), "，补充")
    row, _ = await docs.update(item.id, peer.get_update(vector))
    assert opened(row) == "# 甲😀\n\n新的🚲一段\n尾，补充"
    rich, _ = await docs.publish(await docs.create(ROOT, "Page", "richtext"))
    with pytest.raises(Invalid):
        await docs.write(rich.id, 0, "x", await docs.stage(b"x"))
    with pytest.raises(Invalid):
        await docs.create(ROOT, "Page 2", "richtext", "x")


async def test_compaction_at_200_and_rich_snapshot(libraries):
    lib, _, _ = libraries
    docs = Documents(lib)
    item, _ = await docs.publish(await docs.create(ROOT, "Page", "richtext"))
    source = Doc({"body": XmlFragment([XmlElement("paragraph", {}, [XmlText("正文")])])})
    text = source["body"].children[0].children[0]
    await docs.update(item.id, source.get_update())
    for _ in range(199):
        vector = source.get_state()
        text.insert(0, "x")
        row, _ = await docs.update(item.id, source.get_update(vector))
    assert row.seq == row.compacted == 200 and not row.pending
    await docs.publish(await docs.prepare(item.id))
    _, blob = await lib.content(item.id)
    raw = b"".join([chunk async for chunk in await lib.stream(blob, 0, blob.size)])
    assert json.loads(raw) == {
        "format": "mantle.richtext.v1",
        "body": {
            "type": "doc",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "x" * 199 + "正文"}]}
            ],
        },
    }
    with pytest.raises(Invalid):
        await docs.update(item.id, b"\x01")
    assert (await docs.get(item.id))[1].seq == 200


@pytest.mark.integration
async def test_five_minute_job_and_stale_job_do_not_lose_pending_updates(libraries, tmp_path):
    lib, _, clock = libraries
    from mantle.substrate.library import PostgresLibraryStore

    if not isinstance(lib.store, PostgresLibraryStore):
        # Also exercise the delayed job handler's service operation against the fake.
        async def drain():
            await docs.compact(item.id, 1)
    else:
        worker = library_worker(lib.store.db, Settings(storage_path=tmp_path), clock)

        async def drain():
            for _ in range(10):
                if not await worker.run_once():
                    return
            pytest.fail("document worker did not drain")

    docs = Documents(lib)
    item, _ = await docs.publish(await docs.create(ROOT, "Recover", "markdown"))
    a = Doc({"body": Text("A")})
    before = a.get_update()
    vector = a.get_state()
    a["body"].insert(1, "B")
    await docs.update(item.id, a.get_update(vector))
    assert (await docs.get(item.id))[1].pending
    await lib.change(item.id, 1, action="delete")
    clock.advance(timedelta(minutes=5, seconds=1))
    await drain()
    with pytest.raises(Missing):
        await docs.get(item.id)
    await lib.change(item.id, 2, action="restore")
    assert not (await docs.get(item.id))[1].pending
    await docs.update(item.id, before)
    await docs.compact(item.id, 1)
    result = (await docs.get(item.id))[1]
    assert result.pending and opened(result) == "AB"


async def test_retry_after_close_with_storage_outage(libraries, tmp_path, monkeypatch):
    from mantle.substrate.library_fakes import FakeLibraryStore

    lib, _, clock = libraries
    docs = Documents(lib)
    item, _ = await docs.publish(await docs.create(ROOT, "Later", "markdown"))
    await docs.update(item.id, Doc({"body": Text("keep this edit")}).get_update())

    async def unavailable(*args):
        raise StorageUnavailable

    with monkeypatch.context() as patch:
        patch.setattr(lib.objects, "put", unavailable)
        await docs.close(item.id)
        await docs.close(item.id)
        assert (await docs.get(item.id))[1].snapshot_seq == 0
    clock.advance(timedelta(seconds=31))
    if isinstance(lib.store, FakeLibraryStore):
        retries = [j for j in lib.store.data[lib.user].jobs.values() if j.kind == SNAPSHOT]
        assert len(retries) == 1 and retries[0].run_after < clock.now()
        await docs.retry_snapshot(item.id, int(retries[0].payload["seq"]))
    else:
        worker = library_worker(lib.store.db, Settings(storage_path=tmp_path), clock)
        for _ in range(12):
            if not await worker.run_once():
                break
    assert (await docs.get(item.id))[1].snapshot_seq == 1
    await docs.update(item.id, Doc({"body": Text("more")}).get_update())
    await docs.retry_snapshot(item.id, 1)
    assert len(await lib.versions(item.id)) == 2
    _, blob = await lib.content(item.id)
    assert (
        b"".join([chunk async for chunk in await lib.stream(blob, 0, blob.size)])
        == b"keep this edit"
    )


async def test_first_published_rich_version_excludes_undo_history_and_pending_edits(libraries):
    lib, _, _ = libraries
    docs = Documents(lib)
    item, _ = await docs.publish(await docs.create(ROOT, "Visible", "richtext"))
    source = Doc({"body": XmlFragment([XmlElement("heading", {"level": 2}, [XmlText("deleted")])])})
    await docs.update(item.id, source.get_update())
    vector = source.get_state()
    text = source["body"].children[0].children[0]
    del text[:7]
    text.insert(0, "Title")
    text.format(0, 5, {"strong": {}})
    await docs.update(item.id, source.get_update(vector))
    other = Doc({"body": XmlFragment([XmlElement("paragraph", {}, [XmlText("missing")])])})
    before = other.get_state()
    other["body"].children[0].children[0].insert(0, "not integrated")
    row, _ = await docs.update(item.id, other.get_update(before))
    assert b"deleted" in merged(row) and b"not integrated" in merged(row)
    await docs.close(item.id)
    _, blob = await lib.content(item.id)
    data = b"".join([chunk async for chunk in await lib.stream(blob, 0, blob.size)])
    assert json.loads(data) == {
        "format": "mantle.richtext.v1",
        "body": {
            "type": "doc",
            "content": [
                {
                    "type": "heading",
                    "attrs": {"level": 2},
                    "content": [{"type": "text", "text": "Title", "marks": [{"type": "strong"}]}],
                }
            ],
        },
    }
