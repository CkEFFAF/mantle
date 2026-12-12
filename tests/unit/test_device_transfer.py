"""Files move between the owner's devices through the gateway, chunk by chunk."""

import base64
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.runtime.devices import (
    DeviceOffline,
    DeviceView,
    InvokeOutcome,
    LogSink,
    build_device_tools,
)
from mantle.runtime.tools import ToolContext, ToolError
from mantle.runtime.transfer import CHUNK, TransferFailed, copy_file
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore

ALICE = TenantContext(UUID(int=4901))
LAPTOP = UUID(int=4910)
SERVER = UUID(int=4911)
BOT = UUID(int=4920)
RUN = UUID(int=4930)
NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)


@dataclass(slots=True)
class TwoDevices:
    files: dict[UUID, dict[str, bytes]] = field(default_factory=lambda: {LAPTOP: {}, SERVER: {}})
    offline: set[UUID] = field(default_factory=set)
    calls: list[tuple[UUID, str]] = field(default_factory=list)
    staged: dict[tuple[UUID, str], bytes] = field(default_factory=dict)
    fail_after: int | None = None

    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        return [
            DeviceView(LAPTOP, "Laptop", LAPTOP not in self.offline, frozenset({"files"})),
            DeviceView(SERVER, "Server", SERVER not in self.offline, frozenset({"files"})),
        ]

    async def invoke(
        self,
        ctx: TenantContext,
        device_id: UUID,
        op: str,
        args: dict[str, JsonValue],
        *,
        run_id: UUID,
        timeout_s: float,
        on_log: LogSink | None = None,
        lease_epoch: int | None = None,
    ) -> InvokeOutcome:
        if device_id in self.offline:
            raise DeviceOffline
        self.calls.append((device_id, op))
        disk = self.files[device_id]
        path = str(args["path"])
        if op == "files.read":
            if path not in disk:
                return InvokeOutcome(False, None, "not_found", "No such file")
            content = disk[path]
            offset = int(cast(int, args["offset"]))
            if self.fail_after is not None and offset >= self.fail_after:
                raise DeviceOffline
            chunk = content[offset : offset + int(cast(int, args["length"]))]
            return InvokeOutcome(
                True,
                {
                    "size": len(content),
                    "offset": offset,
                    "data": base64.b64encode(chunk).decode(),
                    "eof": offset + len(chunk) >= len(content),
                },
            )
        data = base64.b64decode(str(args["data"]))
        mode = args["mode"]
        key = (device_id, str(args["transfer_id"]))
        if mode == "stage":
            self.staged[key] = self.staged.get(key, b"") + data
            return InvokeOutcome(True, {"path": path, "written": len(data)})
        if mode == "abort":
            self.staged.pop(key, None)
            return InvokeOutcome(True, {"path": path})
        assert mode == "commit"
        if not args.get("overwrite") and path in disk:
            return InvokeOutcome(False, None, "already_exists", "The file already exists")
        disk[path] = self.staged.pop(key)
        return InvokeOutcome(True, {"path": path, "written": len(disk[path])})


async def test_copies_large_and_empty_files_in_chunks() -> None:
    devices = TwoDevices()
    payload = bytes(range(256)) * (CHUNK // 256 * 2 + 3)
    devices.files[LAPTOP]["/data/model.bin"] = payload
    devices.files[LAPTOP]["/data/empty"] = b""
    seen: list[int] = []

    async def progress(done: int, total: int) -> None:
        seen.append(done)

    copied = await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/data/model.bin",
        target=SERVER,
        target_path="/srv/model.bin",
        run_id=RUN,
        progress=progress,
    )
    assert copied.bytes == len(payload) and devices.files[SERVER]["/srv/model.bin"] == payload
    assert len(seen) == 3 and seen[-1] == len(payload)
    empty = await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/data/empty",
        target=SERVER,
        target_path="/srv/empty",
        run_id=RUN,
    )
    assert empty.bytes == 0 and devices.files[SERVER]["/srv/empty"] == b""

    with pytest.raises(TransferFailed) as exists:
        await copy_file(
            devices,
            ALICE,
            source=LAPTOP,
            source_path="/data/empty",
            target=SERVER,
            target_path="/srv/model.bin",
            run_id=RUN,
        )
    assert exists.value.code == "already_exists"
    await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/data/empty",
        target=SERVER,
        target_path="/srv/model.bin",
        run_id=RUN,
        overwrite=True,
    )
    assert devices.files[SERVER]["/srv/model.bin"] == b""
    with pytest.raises(TransferFailed) as large:
        await copy_file(
            devices,
            ALICE,
            source=LAPTOP,
            source_path="/data/model.bin",
            target=SERVER,
            target_path="/srv/x",
            run_id=RUN,
            max_bytes=10,
        )
    assert large.value.code == "too_large" and "/srv/x" not in devices.files[SERVER]


async def test_interrupted_and_same_file_copies_preserve_the_original() -> None:
    devices = TwoDevices()
    payload = b"a" * (CHUNK + 1)
    devices.files[LAPTOP]["/source"] = payload
    devices.files[SERVER]["/target"] = b"original"
    devices.fail_after = CHUNK
    with pytest.raises(DeviceOffline):
        await copy_file(
            devices,
            ALICE,
            source=LAPTOP,
            source_path="/source",
            target=SERVER,
            target_path="/target",
            run_id=RUN,
            overwrite=True,
        )
    assert devices.files[SERVER]["/target"] == b"original"
    assert devices.staged == {}
    devices.fail_after = None
    result = await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/source",
        target=LAPTOP,
        target_path="/source",
        run_id=RUN,
        overwrite=True,
    )
    assert result.bytes == len(payload) and devices.files[LAPTOP]["/source"] == payload


async def test_the_copy_tool_asks_for_each_side_without_spending_the_other() -> None:
    devices = TwoDevices()
    devices.files[LAPTOP]["/data/a.txt"] = b"hello"
    access = InMemoryDeviceAccessStore(lambda ctx, thing: thing in (LAPTOP, SERVER, BOT))
    counter = iter(range(100, 999))
    tools = {
        tool.name: tool
        for tool in build_device_tools(
            bridge=devices, access=access, clock=FakeClock(NOW), ids=lambda: UUID(int=next(counter))
        )
    }
    call = cast(
        ToolContext,
        SimpleNamespace(
            tenant=ALICE,
            bot=SimpleNamespace(id=BOT, name="Helper"),
            task=SimpleNamespace(id=UUID(int=1)),
            run=SimpleNamespace(id=RUN, lease_epoch=0),
        ),
    )
    args: dict[str, JsonValue] = {
        "from_device": "Laptop",
        "from_path": "/data/a.txt",
        "to_device": "server",
        "to_path": "/srv/a.txt",
    }
    copy = tools["device.copy"]
    assert copy.action_class == "files.write"

    asked = await copy.handler(call, args)
    assert asked.wait_on == "approval" and asked.question is not None
    assert "read /data/a.txt on Laptop" in asked.question
    assert asked.approval_id is not None
    await access.decide(ALICE, asked.approval_id, True, False, UUID(int=next(counter)), NOW)
    altered = await copy.handler(call, {**args, "to_path": "/srv/changed.txt"})
    assert altered.question is not None and "read /data/a.txt on Laptop" in altered.question
    asked = await copy.handler(call, args)
    assert asked.question is not None and "write /srv/a.txt on Server" in asked.question
    # The one-use read grant is still there while the write side waits.
    (grant,) = await access.grants(ALICE, LAPTOP)
    assert grant.uses_left == 1
    assert asked.approval_id is not None
    await access.decide(ALICE, asked.approval_id, True, False, UUID(int=next(counter)), NOW)
    done = await copy.handler(call, args)
    assert done.content == "Copied 5 bytes to Server:/srv/a.txt."
    assert devices.files[SERVER]["/srv/a.txt"] == b"hello"
    assert await access.grants(ALICE, LAPTOP) == [] and await access.grants(ALICE, SERVER) == []

    with pytest.raises(ToolError, match=r"\.\."):
        await copy.handler(call, {**args, "to_path": "../etc"})
