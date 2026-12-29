"""Document recovery, wire limits, and service failures without a network or database."""

from base64 import b64encode
from datetime import UTC, datetime
from itertools import permutations
from pathlib import Path
from uuid import UUID

import pytest
from pycrdt import Doc, Text, XmlElement, XmlFragment, XmlText, write_message

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.tenancy import TenantContext
from mantle.files.documents import (
    MAX_STATE,
    Documents,
    _settled,
    difference,
    document_text,
    merged,
)
from mantle.files.objects import LocalBlobs, Staging
from mantle.files.service import Library
from mantle.gateway.document_channel import decode, identifier
from mantle.substrate.library_fakes import FakeLibraryStore
from mantle.substrate.library_protocol import Invalid, Missing, QuotaExceeded


@pytest.fixture
def service(tmp_path: Path) -> Documents:
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    return Documents(
        Library(
            FakeLibraryStore(),
            LocalBlobs(tmp_path),
            Staging(tmp_path),
            TenantContext(UUID(int=12)),
            clock,
            UUID7Source(clock),
            2 * MAX_STATE,
        )
    )


def edits() -> tuple[bytes, bytes, bytes]:
    doc = Doc({"body": Text("甲")})
    text = doc["body"]
    first = doc.get_update()
    state = doc.get_state()
    text.insert(len(text), "乙")
    second = doc.get_update(state)
    state = doc.get_state()
    del text[: len("甲".encode())]
    return first, second, doc.get_update(state)


@pytest.mark.parametrize("order", list(permutations(range(3))))
async def test_every_arrival_order_survives_replay_and_compaction(service, order):
    plan = await service.create(f"user:{service.lib.user}", "Pending", "markdown")
    item, _ = await service.publish(plan)
    updates = edits()
    for index in order:
        row, _ = await service.update(item.id, updates[index])
        await service.compact(item.id, row.seq)
        service = Documents(service.lib)
        replay, changed = await service.update(item.id, updates[index])
        assert not changed and replay.seq == row.seq
    client = Doc()
    client.apply_update(merged(replay))
    assert str(client.get("body", type=Text)) == "乙"


async def test_deletion_syncs_despite_matching_state_vector(service):
    plan = await service.create(f"user:{service.lib.user}", "Edit", "markdown")
    item, _ = await service.publish(plan)
    peer = Doc()
    first, second, erase = edits()
    for update in first, second:
        peer.apply_update(update)
        await service.update(item.id, update)
    row, changed = await service.update(item.id, erase)
    assert changed and row.state_vector == peer.get_state()
    peer.apply_update(difference(row, peer.get_state()))
    assert str(peer.get("body", type=Text)) == "乙"
    with pytest.raises(Invalid):
        difference(row, b"")
    with pytest.raises(Invalid):
        difference(row, b"\x01")


async def test_invalid_input_and_quota_keep_the_previous_state(service):
    root = f"user:{service.lib.user}"
    with pytest.raises(Missing):
        await service.create(f"user:{UUID(int=9)}", "Other", "markdown")
    with pytest.raises(Invalid):
        await service.list(root, None, 0)
    with pytest.raises(Invalid):
        await service.create(root, "Bad", "unknown")
    item, blank = await service.publish(await service.create(root, "Note", "markdown"))
    with pytest.raises(Invalid):
        await service.update(item.id, Doc({"other": Text("hidden")}).get_update())
    with pytest.raises(Invalid):
        await service.update(item.id, b"x" * (MAX_STATE + 1))
    assert (await service.get(item.id))[1] == blank
    row, _ = await service.update(item.id, Doc({"body": Text("A" * (MAX_STATE // 2))}).get_update())
    with pytest.raises(QuotaExceeded):
        await service.update(item.id, Doc({"body": Text("B" * (MAX_STATE // 2))}).get_update())
    assert (await service.get(item.id))[1] == row
    service.lib.quota = 1
    with pytest.raises(QuotaExceeded):
        await service.prepare(item.id)
    assert (await service.get(item.id))[1].snapshot_seq == 0


async def test_rewriting_a_document_again_and_again_does_not_fill_it(service):
    service.lib.quota = 100 * MAX_STATE
    text = "论文草稿" * 8000
    item, row = await service.publish(
        await service.create(f"user:{service.lib.user}", "Draft", "markdown", text)
    )
    reader = Doc()
    reader.apply_update(merged(row))
    for turn in range(12):
        new = f"{turn}{text}{turn}"
        _, row = await service.write(item.id, row.seq, new, await service.stage(new.encode()))
        assert document_text(row) == new and len(row.ydoc_state) <= MAX_STATE
        # Someone who has the page open follows across the clean-up.
        reader.apply_update(difference(row, reader.get_state()))
        assert str(reader.get("body", type=Text)) == new
    with pytest.raises(Invalid):
        await service.write(item.id, row.seq, "x" * (MAX_STATE + 1), "")
    assert document_text((await service.get(item.id))[1]) == new


async def test_cleaning_keeps_an_edit_that_waits_for_another(service):
    item, _ = await service.publish(
        await service.create(f"user:{service.lib.user}", "Gap", "markdown")
    )
    writer = Doc({"body": Text("")})
    body = writer["body"]
    await service.update(item.id, writer.get_update())
    state = writer.get_state()
    body.insert(0, "first ")
    first, state = writer.get_update(state), writer.get_state()
    body.insert(len(body), "second")
    second = writer.get_update(state)
    row, _ = await service.update(item.id, second)
    assert document_text(row) == "" and _settled(merged(row)) == merged(row)
    row, _ = await service.update(item.id, first)
    assert document_text(row) == "first second"


async def test_reject_unknown_rich_text_node(service):
    item, blank = await service.publish(
        await service.create(f"user:{service.lib.user}", "Page", "richtext")
    )
    invalid = Doc({"body": XmlFragment([XmlElement("image")])})
    with pytest.raises(Invalid):
        await service.update(item.id, invalid.get_update())
    assert (await service.get(item.id))[1] == blank


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\x00",
        b"\x00\x03\x02AB",
        b"\x00\x01\x01AB",
        b"\x00\x00\x81\x00A",
        b"\x00\x02\xff\xff\xff\x00",
        b"\x01" + write_message(b"\x01\x01\x01\x02{}"),
        b"\x01" + write_message(b"A" * 65),
    ],
)
def test_reject_malformed_wire_and_arbitrary_awareness(raw):
    with pytest.raises(Invalid):
        decode(b64encode(raw).decode())


def test_strict_identifier_and_bounded_canonical_update():
    key = UUID(int=42)
    assert identifier(f"document:{key}") == key
    with pytest.raises(Missing):
        identifier(f"document:{key.hex}")
    body = b"a" * MAX_STATE
    assert decode(b64encode(b"\x00\x02" + write_message(body)).decode()) == (2, body)


@pytest.mark.parametrize(
    "kind", ["leaf", "block", "break", "root", "code", "unknown_mark", "empty_quote"]
)
async def test_prosemirror_invisible_subtrees_cannot_be_published(service, kind):
    item, blank = await service.publish(
        await service.create(f"user:{service.lib.user}", "Page", "richtext")
    )
    text = XmlText("invisible")
    if kind == "leaf":
        child = XmlElement("horizontal_rule", {}, [text])
    elif kind == "block":
        child = XmlElement("heading", {}, [XmlElement("paragraph", {}, [text])])
    elif kind == "break":
        child = XmlElement("paragraph", {}, [XmlElement("hard_break", {}, [text])])
    elif kind == "root":
        child = text
    elif kind == "empty_quote":
        child = XmlElement("blockquote")
    else:
        child = XmlElement("code_block" if kind == "code" else "paragraph", {}, [text])
    source = Doc({"body": XmlFragment([child])})
    if kind in ("unknown_mark", "code"):
        text.format(0, 1, {"unsupported" if kind == "unknown_mark" else "strong": {}})
    with pytest.raises(Invalid):
        await service.update(item.id, source.get_update())
    assert (await service.get(item.id))[1] == blank
