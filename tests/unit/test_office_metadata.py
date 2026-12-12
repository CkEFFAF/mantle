from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.tenancy import TenantContext
from mantle.files.objects import LocalBlobs, Staging
from mantle.files.office_access import Access
from mantle.files.office_metadata import snapshot
from mantle.files.service import Library
from mantle.substrate.library_fakes import FakeLibraryStore
from mantle.substrate.library_protocol import Conflict, Missing


@pytest.fixture
def lib(tmp_path):
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    return Library(
        FakeLibraryStore(),
        LocalBlobs(tmp_path),
        Staging(tmp_path),
        TenantContext(UUID(int=32)),
        clock,
        UUID7Source(clock),
        1024 * 1024,
    )


async def upload(lib, name, data, **kw):
    incoming = await lib.begin(f"user:{lib.user}", name, len(data), **kw)
    await lib.part(incoming.id, 1, data)
    return await lib.publish(incoming.id, await lib.prepare(incoming.id))


async def test_current_library_metadata_and_versions(lib):
    item = await upload(lib, "研究.docx", b"PK\x03\x04tests")
    access = Access(lib.user, item.id, UUID(int=5), UUID(int=6), True)
    current = await snapshot(lib, access, "read")
    metadata = current.info()
    assert metadata["BaseFileName"] == "研究.docx"
    assert metadata["UserId"] == metadata["OwnerId"] == lib.user.hex
    assert metadata["Size"] == 9 and metadata["UserCanWrite"]
    assert all(v is not None for v in metadata.values())
    assert (
        b"".join([part async for part in await lib.stream(current.blob, 0, current.blob.size)])
        == b"PK\x03\x04tests"
    )
    changed = await upload(lib, item.name, b"PK\x03\x04updated", item=item.id, expected=1)
    with pytest.raises(Conflict):
        current.check(changed)
    newer = await snapshot(lib, access, "write")
    assert newer.info()["Version"] != metadata["Version"]
    await lib.change(item.id, 2, action="delete")
    with pytest.raises(Missing):
        await snapshot(lib, access, "read")


async def test_owner_format_and_read_only(lib):
    item = await upload(lib, "sheet.xlsx", b"PK\x03\x04tests")
    access = Access(lib.user, item.id, UUID(int=5), UUID(int=6), False)
    current = await snapshot(lib, access, "read")
    assert current.info()["ReadOnly"] and not current.info()["SupportsUpdate"]
    with pytest.raises(Missing):
        await snapshot(lib, access, "write")
    with pytest.raises(Missing):
        await snapshot(lib, replace(access, user=UUID(int=8)), "read")
    other = await upload(lib, "data.txt", b"text")
    with pytest.raises(Missing):
        await snapshot(lib, replace(access, file=other.id), "read")
