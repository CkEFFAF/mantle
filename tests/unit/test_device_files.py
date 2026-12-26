"""Device replies are untrusted, including metadata, ranges and commit acknowledgements."""

import base64
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.files.device import (
    CHUNK,
    DeviceFileService,
    byte_range,
    shared_access,
    validate_path,
)
from mantle.substrate.shares_protocol import SharedGrant

PATH = "/folder/file"


@pytest.mark.parametrize(
    "value",
    ["../file", "./a", "C:relative", "/folder/../file", r"\\host\share", r"C:\file:alternate"],
)
def test_non_absolute_or_ambiguous_path(value):
    with pytest.raises(MantleError) as error:
        validate_path(value)
    assert error.value.status_code == 422


def test_grant_requires_matching_current_identity_operation_and_boundary():
    now = FakeClock().now()
    guest, owner, device = UUID(int=2), UUID(int=3), UUID(int=4)
    grant = SharedGrant(
        UUID(int=5),
        device,
        owner,
        guest,
        UUID(int=6),
        {"files.read": ["/folder", r"D:\Research"]},
        "active",
        now,
        now,
        None,
        None,
        300,
    )

    def read(row, path=PATH):
        return shared_access([row], guest, device, now, path, "files.read")

    assert read(grant) == (owner, "/folder")
    assert read(grant, r"d:/Research/file") == (owner, r"D:\Research")
    for row in (
        replace(grant, state="pending_confirmation"),
        replace(grant, starts_at=now + timedelta(seconds=1)),
        replace(grant, ends_at=now),
        replace(grant, revoked_at=now),
        replace(grant, grantee_id=owner),
        replace(grant, device_id=guest),
        replace(grant, permissions={"device.manage": True, "files.write": True}),
    ):
        with pytest.raises(MantleError) as denied:
            read(row)
        assert denied.value.status_code == 404
    with pytest.raises(MantleError):
        read(grant, "/folder-next/file")


@pytest.mark.parametrize(
    "invalid",
    [
        {"data": "!"},
        {"data": ""},
        {"offset": -1},
        {"size": -1},
        {"path": "/other"},
        {"eof": True},
        {"version": "bad\nheader"},
    ],
)
async def test_range_checks_each_reply(invalid):
    async def call(op, args):
        return {
            "path": PATH,
            "size": 6,
            "data": "YWJj",
            "version": "1",
            "offset": 0,
            "eof": False,
            **invalid,
        }

    with pytest.raises(MantleError) as error:
        await DeviceFileService(call).read(PATH, 0, 3, None)
    assert error.value.status_code == 502


async def test_changed_while_reading_or_committing():
    async def read(op, args):
        offset = args["offset"]
        return {
            "path": PATH,
            "size": CHUNK + 1,
            "version": str(offset),
            "offset": offset,
            "eof": bool(offset),
            "data": base64.b64encode(b"a" * args["length"]).decode(),
        }

    with pytest.raises(MantleError) as error:
        await DeviceFileService(read).read(PATH, 0, CHUNK + 1, None)
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    calls = []

    async def write(op, args):
        calls.append(args["mode"])
        if args["mode"] == "commit":
            return {"path": PATH, "written": 0, "content_hash": "0" * 64}
        return {"path": PATH, "written": 0}

    with pytest.raises(MantleError) as invalid:
        await DeviceFileService(write).write(PATH, "0" * 64, b"", UUID(int=10))
    assert invalid.value.status_code == 502 and calls == ["stage", "commit", "abort"]


async def test_a_new_folder_is_the_one_that_was_asked_for():
    asked = []

    async def call(op, args):
        asked.append((op, args))
        return {"path": args["path"] if len(asked) == 1 else "/other"}

    service = DeviceFileService(call)
    assert (await service.make_folder("/folder/new")).path == "/folder/new"
    assert asked == [("files.mkdir", {"path": "/folder/new"})]
    with pytest.raises(MantleError) as error:
        await service.make_folder("/folder/new")
    assert error.value.status_code == 502


async def test_refuse_stalled_cursor_and_foreign_match():
    async def call(op, args):
        if op == "files.list":
            return {"path": "/folder", "entries": [], "next_cursor": "a", "truncated": True}
        return {
            "matches": [
                {"name": "file", "path": "/other/file", "kind": "file", "mtime": 0, "size": 1}
            ],
            "truncated": False,
        }

    service = DeviceFileService(call)
    with pytest.raises(MantleError):
        await service.page("/folder", "a", 1)
    with pytest.raises(MantleError):
        await service.search("/folder", "*", "name", 10)


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("bytes=0-", (0, 10)),
        ("bytes=2-4", (2, 5)),
        ("bytes=2-99", (2, 10)),
        ("bytes=-3", (7, 10)),
        ("bytes=-99", (0, 10)),
        ("bytes=-", None),
        ("bytes=1-2,4-5", None),
        ("items=1-2", None),
    ],
)
def test_one_byte_range(header, expected):
    assert byte_range(header, 10) == expected


@pytest.mark.parametrize("header", ["bytes=10-", "bytes=4-2", "bytes=-0"])
def test_a_range_outside_the_file_is_refused(header):
    with pytest.raises(MantleError) as error:
        byte_range(header, 10)
    assert error.value.status_code == 416


@pytest.mark.parametrize("target", ["relative", "/a/../b", "//host/share"])
async def test_a_link_target_must_be_a_plain_absolute_path(target):
    async def call(op, args):
        row = {"name": "a", "kind": "dir", "size": 0, "mtime": 1.0, "target": target}
        return {"path": "/folder", "entries": [row], "next_cursor": None, "truncated": False}

    with pytest.raises(MantleError) as error:
        await DeviceFileService(call).page("/folder", None, 10)
    assert error.value.status_code == 502


async def test_a_change_while_streaming_breaks_the_download_off():
    data, version = b"x" * (CHUNK + 1), "1:1"

    async def call(op, args):
        nonlocal version
        part = data[args["offset"] : args["offset"] + args["length"]]
        reply = {
            "path": PATH,
            "offset": args["offset"],
            "size": len(data),
            "version": version,
            "data": base64.b64encode(part).decode(),
            "eof": args["offset"] + len(part) == len(data),
        }
        version = "2:2"
        return reply

    pieces = DeviceFileService(call).stream(PATH, 0, len(data), "1:1")
    assert len(await anext(pieces)) == CHUNK
    with pytest.raises(MantleError) as error:
        await anext(pieces)
    assert error.value.code is ErrorCode.VERSION_CONFLICT
