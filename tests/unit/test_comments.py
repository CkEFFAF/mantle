"""Comment lifecycle and recoverable device writes using only local fakes."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from uuid import UUID

import pytest
from pydantic import ValidationError

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.tenancy import TenantContext
from mantle.files.anchors import TextAnchor, relocate
from mantle.files.comment_targets import (
    CellSelection,
    DeviceTarget,
    ExcerptSelection,
    ImageSelection,
    LibraryTarget,
    PdfSelection,
    Source,
    TextSelection,
    _kind,
)
from mantle.files.comments import Comments
from mantle.files.device import DeviceFileStat
from mantle.files.objects import LocalBlobs, Staging
from mantle.files.relative import _point
from mantle.files.service import Library
from mantle.substrate.library_fakes import FakeLibraryStore
from mantle.substrate.library_protocol import Conflict, Invalid, Missing

OWNER = UUID(int=12)
DEVICE = UUID(int=42)
BOT = UUID(int=35)
TARGET = DeviceTarget(device_id=DEVICE, path="/data/review.txt", version="1:1")
NOTE = TextSelection(kind="text", start=4, quote="rain")


@pytest.fixture
def service(tmp_path):
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    return Comments(
        Library(
            FakeLibraryStore(),
            LocalBlobs(tmp_path),
            Staging(tmp_path),
            TenantContext(OWNER),
            clock,
            UUID7Source(clock),
            4 * 1024 * 1024,
        )
    )


async def upload(service, text, prior=None):
    lib = service.lib
    data = text.encode()
    args = {"item": prior.id, "expected": prior.version} if prior else {}
    upload = await lib.begin(f"user:{OWNER}", "review.txt", len(data), **args)
    await lib.part(upload.id, 1, data)
    item = await lib.publish(upload.id, await lib.prepare(upload.id))
    return item, LibraryTarget(library_item=item.id, version=item.current_version_id)


async def change(service, row, action, **kwargs):
    commit = await service.prepare_change(row.id, row.version, action, **kwargs)
    return await commit(None)


async def test_answer_once_even_when_the_reply_is_on_another_page(service):
    item, target = await upload(service, "pre rain post")
    root = await service.create(target, "Please review", NOTE, mention=BOT)
    assert root.bot_status == "pending"
    source = await service.sources.load(target, text=False)
    proposal = await service.reply_from_bot(source, root, BOT, "Units", "rainfall", None)
    assert proposal.kind == "suggestion" and proposal.thread_root == root.id
    assert (await service.list(target, None, 1))[1][0].row.bot_status == "replied"
    with pytest.raises(Conflict):
        await service.reply_from_bot(source, root, BOT, "again", "rainfall", None)
    for action in ("edit", "delete"):
        with pytest.raises(Missing):
            await change(service, proposal, action, body="edit")
    with pytest.raises(Invalid):
        await change(service, proposal, "resolve")
    with pytest.raises(Invalid):
        await change(service, root, "accept")
    await change(service, root, "resolve")
    with pytest.raises(Conflict):
        await change(service, proposal, "accept", start=4, revision=str(item.current_version_id))
    assert len(await service.lib.versions(item.id)) == 1


async def test_invalid_and_ambiguous_anchors_never_write(service):
    block = "pre rain post"
    item, target = await upload(service, block + " " + block)
    for text in ("", "\0", "\t", "x" * 8001):
        with pytest.raises(Invalid):
            await service.create(target, text, NOTE)
    with pytest.raises(Invalid):
        await service.create(target, "idea", NOTE, mention=BOT, replacement="snow")
    for limit in (0, 52):
        with pytest.raises(Invalid):
            await service.list(target, None, limit)
    row = await service.create(target, "which?", NOTE, replacement="snow")
    moved, t = await upload(service, block, prior=item)
    found = (await service.list(t, None, 1))[1][0]
    assert not found.can_accept
    with pytest.raises(Conflict):
        await change(service, row, "accept", revision=str(moved.current_version_id), start=4)
    with pytest.raises(Invalid):
        await service.create(target, "stale", NOTE, mention=BOT)
    with pytest.raises(Invalid):
        await service.create(LibraryTarget(library_item=item.id), "idea", NOTE)


class Device:
    def __init__(self):
        self.content = b"pre rain post"
        self.transfers = []
        self.authorized = True

    @property
    def digest(self):
        return sha256(self.content).hexdigest()

    async def access(self, device, path, write):
        assert device == DEVICE and path == TARGET.path
        if not self.authorized:
            raise Missing
        return self

    async def stat(self, path, compute):
        return DeviceFileStat(
            path=path,
            name="review.txt",
            kind="file",
            size=len(self.content),
            version="1:1",
            mtime=0.0,
            content_hash=self.digest,
        )

    async def read(self, path, offset, size, version):
        return self.content[offset : offset + size], len(self.content), version

    async def write(self, path, digest, content, transfer, *, restart=False):
        assert restart == bool(self.transfers)
        assert self.digest == digest
        self.transfers.append(transfer)
        if len(self.transfers) > 1:
            self.content = content
        raise TimeoutError


async def test_retry_shared_device_transfer_and_finalize_lost_receipt(service):
    device = Device()
    service = Comments(service.lib, device.access)
    root = await service.create(TARGET, "thread", NOTE)
    row = await service.create(TARGET, "write", None, thread_root=root.id, replacement="snow")
    before = device.digest
    for _ in range(2):
        with pytest.raises(TimeoutError):
            await change(service, row, "accept", revision=before, start=4)
        with pytest.raises(Conflict):
            await change(service, root, "delete")
        with pytest.raises(Conflict):
            await change(service, root, "resolve")
    assert device.transfers[0] == device.transfers[1] and device.content == b"pre snow post"
    assert (await service.list(TARGET, root.id, 1))[1][0].reconcile
    device.authorized = False
    with pytest.raises(Missing):
        await change(service, row, "accept", revision=before, start=4)
    device.authorized = True
    with pytest.raises(Conflict):
        await change(service, row, "accept", revision=device.digest, start=1)
    saved = await change(service, row, "accept", revision=device.digest, start=4)
    assert saved.status == "accepted" and saved.suggestion == {"replacement": "snow"}
    assert len(device.transfers) == 2
    await change(service, root, "resolve")


async def test_killed_transfer_is_fenced_until_lease_expiry(service):
    device = Device()
    service = Comments(service.lib, device.access)
    row = await service.create(TARGET, "write", NOTE, replacement="snow")
    before = device.digest
    original = device.write

    async def interrupted(path, digest, content, transfer, *, restart):
        device.transfers.append(transfer)
        raise asyncio.CancelledError

    device.write = interrupted
    with pytest.raises(asyncio.CancelledError):
        await change(service, row, "accept", revision=before, start=4)
    device.write = original
    for action in ("reject", "accept", "delete"):
        with pytest.raises(Conflict):
            await change(service, row, action, revision=before, start=4)
    assert len(device.transfers) == 1
    service.lib.clock.advance(timedelta(minutes=6))
    with pytest.raises(TimeoutError):
        await change(service, row, "accept", revision=before, start=4)
    assert device.transfers[0] == device.transfers[1]
    assert (await change(service, row, "accept", revision=before, start=4)).status == "accepted"


async def test_conflicting_device_change_must_be_reviewed(service):
    with pytest.raises(Missing):
        await service.create(TARGET, "comment", NOTE)
    device = Device()
    service = Comments(service.lib, device.access)
    with pytest.raises(Invalid):
        await service.create(TARGET, "review", NOTE, mention=BOT)
    row = await service.create(TARGET, "write", NOTE, replacement="snow")
    with pytest.raises(TimeoutError):
        await change(service, row, "accept", revision=device.digest, start=4)
    device.content = b"first pre rain post"
    with pytest.raises(Conflict):
        await change(service, row, "accept", revision=device.digest, start=10)
    assert (await change(service, row, "reject")).status == "rejected"
    assert len(device.transfers) == 1


def test_page_boundary_and_strict_coordinates():
    src = Source(TARGET, None, None, "x" * 65535 + "河雨", kind="text")
    at = src.capture(TextSelection(kind="text", start=0, page=1, quote="雨"))
    assert at["start"] == 65536 and at["end"] == 65537
    with pytest.raises(ValidationError):
        PdfSelection(kind="pdf", page=1, x=0.5, y=0, width=0.6, height=1)
    with pytest.raises(ValidationError):
        CellSelection(kind="cells", sheet="1", row=2, column=1, end_row=1, end_column=1)
    for encoded in ("AQECAQ==", "AAECAQA=", "AAAAQQ==", "AICA", "////"):
        with pytest.raises(Invalid):
            _point(encoded, b"\0")


def test_fifty_exact_quotes_on_a_one_mib_page():
    budget = json.loads((Path(__file__).parents[2] / "bench/budgets.json").read_text("utf8"))
    text = "x" * (1024 * 1024 - 7) + "rain mm"
    quote = TextAnchor.capture(text, len(text) - 7, len(text))
    start = perf_counter()
    for _ in range(50):
        found = relocate(quote, text)
        assert found and found.start == quote.start
    elapsed = (perf_counter() - start) * 1000
    assert elapsed < budget["comments"]["relocate_50_exact_1_mib_ms"]


def test_pictures_and_office_files_take_their_own_kind_of_selection():
    zipped = b"PK\x03\x04"
    assert [_kind(name, head) for name, head in (
        ("a.png", b"\x89PNG"), ("a.docx", zipped), ("a.docx", b"text"), ("a.pptx", zipped),
        ("a.xlsx", zipped), ("a.xlsm", zipped), ("a.ipynb", b"{}"), ("a.doc", b"\xd0"), ("a.zip", zipped),
    )] == ["image", "excerpt", "unsupported", "excerpt", "cells", "cells", "excerpt",
           "unsupported", "unsupported"]  # fmt: skip
    target = DeviceTarget(device_id=DEVICE, path="/data/a.png", content_hash="a" * 64)
    box = ImageSelection(kind="image", x=0.25, y=0.5, width=0.5, height=0.25)
    assert Source(target, None, None, None, kind="image").capture(box)["width"] == 0.5
    words = ExcerptSelection(kind="excerpt", quote="第三节", slide=2)
    assert "slide" in Source(target, None, None, None, kind="excerpt").capture(words)
    with pytest.raises(Invalid):
        Source(target, None, None, None, kind="excerpt").capture(box)
    with pytest.raises(ValidationError):
        ImageSelection(kind="image", x=0.9, y=0, width=0.2, height=0.1)
