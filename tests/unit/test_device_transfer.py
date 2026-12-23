"""Files move between the owner's devices through the gateway, chunk by chunk."""

import base64
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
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
from mantle.runtime.transfer import CHUNK, LibrarySource, TransferFailed, copy_file, copy_path
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore

ALICE = TenantContext(UUID(int=4901))
LAPTOP = UUID(int=4910)
SERVER = UUID(int=4911)
BOT = UUID(int=4920)
RUN = UUID(int=4930)
NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)


@dataclass(slots=True)
class TwoDevices:
    write_guard: Callable[[], Awaitable[None]] | None = None
    files: dict[UUID, dict[str, bytes]] = field(default_factory=lambda: {LAPTOP: {}, SERVER: {}})
    offline: set[UUID] = field(default_factory=set)
    calls: list[tuple[UUID, str]] = field(default_factory=list)
    staged: dict[tuple[UUID, str], bytes] = field(default_factory=dict)
    sources: dict[tuple[UUID, str], object] = field(default_factory=dict)
    fail_after: int | None = None
    drops: int = 1_000_000
    """How many reads at or past ``fail_after`` drop the link before it recovers."""
    lose_commit: bool = False
    commits: int = 0
    corrupt: bool = False
    legacy: set[UUID] = field(default_factory=set)
    """Devices from before M6-05: no staged status and no hash check at commit."""
    reads: list[int] = field(default_factory=list)
    before_stat: Callable[[], None] | None = None
    without_v2: set[UUID] = field(default_factory=set)
    """Devices without files.v2, so without files.stat."""

    def with_file_guard(self, guard: Callable[[], Awaitable[None]]) -> "TwoDevices":
        self.write_guard = guard
        return self

    async def owned(self, ctx: TenantContext, device_id: UUID) -> DeviceView | None:
        return next((d for d in await self.devices(ctx) if d.id == device_id), None)

    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        def features(device: UUID) -> frozenset[str]:
            return frozenset(
                {"files"} if device in self.without_v2 else {"files", "files.v2", "transfer.v1"}
            )

        return [
            DeviceView(LAPTOP, "Laptop", LAPTOP not in self.offline, features(LAPTOP)),
            DeviceView(SERVER, "Server", SERVER not in self.offline, features(SERVER)),
        ]

    def _version(self, content: bytes) -> str:
        return f"v{len(content)}-{sha256(content).hexdigest()[:8]}"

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
        on_progress=None,
        lease_epoch: int | None = None,
    ) -> InvokeOutcome:
        if device_id in self.offline:
            raise DeviceOffline
        if self.write_guard and op == "files.write" and args.get("mode") != "abort":
            await self.write_guard()
        self.calls.append((device_id, op))
        disk = self.files[device_id]
        path = str(args["path"]).rstrip("/")
        if op == "files.stat":
            assert device_id not in self.without_v2, "files.stat needs files.v2"
            if self.before_stat is not None:
                self.before_stat()
            if path in disk:
                content = disk[path]
                return InvokeOutcome(
                    True,
                    {
                        "kind": "file",
                        "size": len(content),
                        "version": self._version(content),
                        "content_hash": sha256(content).hexdigest() if args.get("hash") else None,
                    },
                )
            if any(name.startswith(path + "/") for name in disk):
                return InvokeOutcome(True, {"kind": "dir", "size": 0, "content_hash": None})
            return InvokeOutcome(False, None, "not_found", "No such file")
        if op == "files.list":
            names: dict[str, dict[str, JsonValue]] = {}
            for name, content in disk.items():
                if name.startswith(path + "/"):
                    head, _, rest = name[len(path) + 1 :].partition("/")
                    names[head] = (
                        {"name": head, "kind": "dir", "size": 0}
                        if rest
                        else {"name": head, "kind": "file", "size": len(content)}
                    )
            ordered = sorted(names)
            cursor = args.get("cursor")
            page = [n for n in ordered if cursor is None or n > str(cursor)][:2]
            more = bool(page) and page[-1] != ordered[-1]
            return InvokeOutcome(
                True,
                {"entries": [names[n] for n in page], "next_cursor": page[-1] if more else None},
            )
        if op == "files.read":
            if path not in disk:
                return InvokeOutcome(False, None, "not_found", "No such file")
            content = disk[path]
            offset = int(cast(int, args["offset"]))
            if self.fail_after is not None and offset >= self.fail_after and self.drops > 0:
                self.drops -= 1
                raise DeviceOffline
            self.reads.append(offset)
            chunk = content[offset : offset + int(cast(int, args["length"]))]
            return InvokeOutcome(
                True,
                {
                    "size": len(content),
                    "offset": offset,
                    "version": self._version(content),
                    "data": base64.b64encode(chunk).decode(),
                    "eof": offset + len(chunk) >= len(content),
                },
            )
        data = base64.b64decode(str(args["data"]))
        mode = args["mode"]
        key = (device_id, str(args["transfer_id"]))
        legacy = device_id in self.legacy
        if mode == "status":
            if legacy:
                return InvokeOutcome(False, None, "validation_failed", "Invalid transfer chunk")
            held = self.staged.get(key)
            return InvokeOutcome(
                True,
                {
                    "path": path,
                    "offset": 0 if held is None else len(held),
                    "source": self.sources.get(key),
                },
            )
        if mode == "stage":
            held = self.staged.get(key, b"")
            if len(held) != args["offset"]:
                return InvokeOutcome(False, None, "validation_failed", "The offset changed")
            if not held and not legacy:
                self.sources[key] = args.get("source_version")
            if self.corrupt and data:
                data = bytes([data[0] ^ 1]) + data[1:]
            self.staged[key] = held + data
            return InvokeOutcome(
                True, {"path": path, "written": len(data), "chunk_sha256": sha256(data).hexdigest()}
            )
        if mode == "abort":
            self.staged.pop(key, None)
            self.sources.pop(key, None)
            return InvokeOutcome(True, {"path": path})
        assert mode == "commit"
        if not args.get("overwrite") and path in disk:
            return InvokeOutcome(False, None, "already_exists", "The file already exists")
        content = self.staged[key]
        result: dict[str, JsonValue] = {"path": path, "written": len(content)}
        if not legacy and args.get("sha256") is not None:
            result["content_hash"] = sha256(content).hexdigest()
            if result["content_hash"] != args["sha256"]:
                self.staged.pop(key)
                return InvokeOutcome(
                    False, None, "state_conflict", "The copy does not match the source"
                )
        disk[path] = self.staged.pop(key)
        self.commits += 1
        if self.lose_commit:
            self.lose_commit = False
            raise DeviceOffline
        self.sources.pop(key, None)
        return InvokeOutcome(True, result)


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
            resume_window_s=0,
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
            bot=SimpleNamespace(id=BOT, name="Helper", allowed_devices=()),
            task=SimpleNamespace(id=UUID(int=1)),
            run=SimpleNamespace(id=RUN, lease_epoch=0),
            check_run=None,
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
    assert done.content == "Copied 5 bytes to Server:/srv/a.txt, checked against the source."
    assert devices.files[SERVER]["/srv/a.txt"] == b"hello"
    assert await access.grants(ALICE, LAPTOP) == [] and await access.grants(ALICE, SERVER) == []

    with pytest.raises(ToolError, match=r"\.\."):
        await copy.handler(call, {**args, "to_path": "../etc"})


def _no_wait() -> tuple[list[float], Callable[[float], Awaitable[None]]]:
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    return waited, sleep


async def test_an_interrupted_copy_resumes_from_what_the_target_staged() -> None:
    devices = TwoDevices()
    payload = bytes(range(256)) * (CHUNK // 256 * 3)
    devices.files[LAPTOP]["/data/ckpt.pt"] = payload
    devices.fail_after, devices.drops = 2 * CHUNK, 2
    waited, sleep = _no_wait()
    copied = await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/data/ckpt.pt",
        target=SERVER,
        target_path="/srv/ckpt.pt",
        run_id=RUN,
        sleep=sleep,
    )
    assert devices.files[SERVER]["/srv/ckpt.pt"] == payload
    assert copied.sha256 == sha256(payload).hexdigest()
    # Two dropped links, two waits; the first two chunks were never read again.
    assert waited == [1.0, 2.0]
    assert devices.reads == [0, CHUNK, 2 * CHUNK]


async def test_a_resumed_copy_restarts_when_the_source_changed() -> None:
    devices = TwoDevices()
    devices.files[LAPTOP]["/a"] = b"x" * (CHUNK + 10)
    devices.fail_after, devices.drops = CHUNK, 1
    waited, sleep = _no_wait()

    def edit_while_offline() -> None:
        if waited:
            devices.files[LAPTOP]["/a"] = b"y" * (CHUNK + 20)

    devices.before_stat = edit_while_offline
    await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/a",
        target=SERVER,
        target_path="/b",
        run_id=RUN,
        sleep=sleep,
    )
    assert devices.files[SERVER]["/b"] == b"y" * (CHUNK + 20)
    assert devices.reads == [0, 0, CHUNK]


async def test_a_corrupt_copy_never_replaces_the_target() -> None:
    devices = TwoDevices()
    devices.files[LAPTOP]["/a"] = b"payload"
    devices.files[SERVER]["/b"] = b"original"
    devices.corrupt = True
    with pytest.raises(TransferFailed) as failed:
        await copy_file(
            devices,
            ALICE,
            source=LAPTOP,
            source_path="/a",
            target=SERVER,
            target_path="/b",
            run_id=RUN,
            overwrite=True,
        )
    assert failed.value.code == "state_conflict"
    assert devices.files[SERVER]["/b"] == b"original" and devices.staged == {}
    # A device from before M6-05 writes first; the copy is then checked and reported.
    devices.legacy = {SERVER}
    with pytest.raises(TransferFailed) as legacy:
        await copy_file(
            devices,
            ALICE,
            source=LAPTOP,
            source_path="/a",
            target=SERVER,
            target_path="/c",
            run_id=RUN,
        )
    assert legacy.value.code == "corrupt"
    devices.corrupt = False
    fine = await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/a",
        target=SERVER,
        target_path="/d",
        run_id=RUN,
    )
    assert fine.sha256 == sha256(b"payload").hexdigest() and devices.files[SERVER]["/d"]


async def test_folders_copy_file_by_file_within_limits() -> None:
    devices = TwoDevices()
    tree = {
        "/data/set/a.txt": b"a",
        "/data/set/b.txt": b"bb",
        "/data/set/c.txt": b"ccc",
        "/data/set/train/x.bin": b"x" * (CHUNK + 1),
        "/data/set/train/deep/y.bin": b"",
        "/data/other.txt": b"not copied",
    }
    devices.files[LAPTOP].update(tree)
    copied = await copy_path(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/data/set/",
        target=SERVER,
        target_path="/srv/set",
        run_id=RUN,
    )
    assert (copied.files, copied.bytes, copied.verified, copied.folder) == (
        5,
        6 + CHUNK + 1,
        True,
        True,
    )
    assert devices.files[SERVER] == {
        path.replace("/data/set", "/srv/set"): content
        for path, content in tree.items()
        if path.startswith("/data/set/")
    }
    single = await copy_path(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/data/other.txt",
        target=SERVER,
        target_path="/srv/other.txt",
        run_id=RUN,
    )
    assert single.files == 1 and single.verified and single.sha256 is not None
    for limits, reason in (({"max_files": 4}, "files"), ({"max_folder_bytes": 10}, "bytes")):
        with pytest.raises(TransferFailed, match=reason) as refused:
            await copy_path(
                devices,
                ALICE,
                source=LAPTOP,
                source_path="/data/set",
                target=SERVER,
                target_path="/srv/again",
                run_id=RUN,
                **limits,  # type: ignore[arg-type]
            )
        assert refused.value.code == "too_large"
    assert not any(path.startswith("/srv/again") for path in devices.files[SERVER])


async def test_devices_without_files_v2_still_copy_without_a_hash() -> None:
    devices = TwoDevices(without_v2={LAPTOP})
    payload = b"z" * (CHUNK + 3)
    devices.files[LAPTOP]["/old/data.bin"] = payload
    copied = await copy_path(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/old/data.bin",
        target=SERVER,
        target_path="/srv/data.bin",
        run_id=RUN,
    )
    assert (copied.bytes, copied.files, copied.verified) == (len(payload), 1, False)
    assert devices.files[SERVER]["/srv/data.bin"] == payload
    assert (LAPTOP, "files.stat") not in devices.calls
    devices.without_v2 = {SERVER}
    devices.legacy = {SERVER}
    target_only = await copy_path(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/old/data.bin",
        target=SERVER,
        target_path="/srv/again.bin",
        run_id=RUN,
    )
    # The target cannot be checked after the commit, so the copy is not reported as checked.
    assert not target_only.verified and devices.files[SERVER]["/srv/again.bin"] == payload


async def test_lost_commit_reply_is_verified_without_a_second_write() -> None:
    devices = TwoDevices(lose_commit=True)
    devices.files[LAPTOP]["/a"] = b"once"
    _, sleep = _no_wait()
    copy = await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/a",
        target=SERVER,
        target_path="/b",
        run_id=RUN,
        sleep=sleep,
    )
    assert copy.verified and devices.commits == 1 and devices.reads == [0]


async def test_folder_aliases_cannot_clobber_the_source() -> None:
    devices = TwoDevices()
    source = {"/a/f": b"first", "/a/sub/f": b"second"}
    devices.files[LAPTOP].update(source)
    for target_path in ("/a/sub", "/a", "/a/sub/.."):
        with pytest.raises(TransferFailed, match="distinct devices"):
            await copy_path(
                devices,
                ALICE,
                source=LAPTOP,
                source_path="/a",
                target=LAPTOP,
                target_path=target_path,
                overwrite=True,
                run_id=RUN,
            )
    assert devices.files[LAPTOP] == source and devices.commits == 0


async def test_legacy_resets_partial_stages_but_cannot_replace_files() -> None:
    devices = TwoDevices(legacy={SERVER}, fail_after=CHUNK, drops=1)
    devices.files[LAPTOP]["/a"] = b"x" * (CHUNK + 1)
    _, sleep = _no_wait()
    copy = await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/a",
        target=SERVER,
        target_path="/b",
        run_id=RUN,
        sleep=sleep,
    )
    assert copy.verified and devices.reads == [0, 0, CHUNK]
    devices.files[SERVER]["/b"] = b"original"
    with pytest.raises(TransferFailed, match="Upgrade"):
        await copy_file(
            devices,
            ALICE,
            source=LAPTOP,
            source_path="/a",
            target=SERVER,
            target_path="/b",
            run_id=RUN,
            overwrite=True,
        )
    assert devices.files[SERVER]["/b"] == b"original"


async def test_malformed_source_listing_cannot_redirect_destination() -> None:
    devices = TwoDevices()
    devices.files[LAPTOP]["/a/../other"] = b"unsafe"
    with pytest.raises(TransferFailed, match="directory entry"):
        await copy_path(
            devices,
            ALICE,
            source=LAPTOP,
            source_path="/a",
            target=SERVER,
            target_path="/b",
            run_id=RUN,
        )
    assert devices.commits == 0


async def test_retry_budget_starts_on_interruption(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    loop = asyncio.get_running_loop()
    old_time = loop.time
    elapsed = 0.0
    monkeypatch.setattr(loop, "time", lambda: old_time() + elapsed)
    devices = TwoDevices(fail_after=CHUNK, drops=1)
    devices.files[LAPTOP]["/large"] = b"z" * (CHUNK + 1)

    async def progress(done: int, total: int) -> None:
        nonlocal elapsed
        if done == CHUNK:
            elapsed += 301

    _, sleep = _no_wait()
    result = await copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/large",
        target=SERVER,
        target_path="/dest",
        run_id=RUN,
        progress=progress,
        sleep=sleep,
    )
    assert result.verified and devices.reads == [0, CHUNK]


@pytest.mark.parametrize("payload", [b"", b"small", b"1" * CHUNK + b"last"])
async def test_durable_copy_stores_only_chunk_digests_and_checks_delivery(payload):
    from mantle.runtime.transfer_jobs import CopyJob
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Transfer

    devices = TwoDevices()
    devices.files[LAPTOP]["/item"] = payload
    row = Transfer(RUN, LAPTOP, "/item", SERVER, "/copy", "fail", CHUNK, NOW, NOW)
    store = InMemoryTransferStore(lambda ctx, d: ctx == ALICE)
    await store.create(ALICE, row)
    job = CopyJob(ALICE, row, store, devices, FakeClock(NOW))
    await job.run()
    final = await store.get(ALICE, RUN)
    assert final.status == "done" and final.bytes_done == len(payload)
    assert devices.files[SERVER]["/copy"] == payload
    parts = b"".join(sha256(payload[i : i + CHUNK]).digest() for i in range(0, len(payload), CHUNK))
    assert final.manifest_sha256 == sha256(parts).hexdigest()
    assert final.content_hash == sha256(payload).hexdigest()


@pytest.mark.parametrize("payload", [b"", b"x" * CHUNK + b"tail"], ids=["empty", "multi"])
async def test_library_copy_reuses_receipts_after_restart(payload):
    from mantle.runtime.transfer_jobs import CopyJob
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import (
        Change,
        Transfer,
        TransferConflict,
        TransferMissing,
    )

    item, version = UUID(int=820), UUID(int=821)
    live = True
    reads = []
    source_hash = sha256(payload).hexdigest()
    devices = TwoDevices(offline={LAPTOP})
    devices.files[SERVER]["/copy.txt"] = b"original"
    store = InMemoryTransferStore(
        lambda ctx, d: ctx == ALICE and d == SERVER,
        lambda ctx, key, rev: live and (key, rev) == (item, version),
    )
    row = Transfer(
        RUN,
        None,
        "copy.txt",
        SERVER,
        "/copy.txt",
        "rename",
        CHUNK,
        NOW,
        NOW,
        source_item=item,
        source_version=version,
    )
    with pytest.raises(TransferConflict):
        Transfer(
            RUN,
            None,
            "copy.txt",
            SERVER,
            "/copy.txt",
            "overwrite",
            CHUNK,
            NOW,
            NOW,
            source_item=item,
            source_version=version,
        )

    async def check():
        assert live

    async def read(start, count):
        reads.append((start, count))
        if start == CHUNK and len(reads) == 2:
            current = await store.get(ALICE, RUN)
            await store.change(ALICE, current, Change("paused"), NOW)
        return payload[start : start + count]

    source = LibrarySource(item, version, len(payload), source_hash, read, check)
    await store.create(ALICE, row)
    await CopyJob(ALICE, row, store, devices, FakeClock(NOW), source).run()
    if payload:
        paused = await store.get(ALICE, RUN)
        assert paused.status == "paused" and paused.bytes_done == CHUNK
        assert not devices.commits and devices.sources[SERVER, str(RUN)] == str(version)
        live = False
        with pytest.raises(TransferMissing):
            await store.change(ALICE, paused, Change("running"), NOW)
        live = True
        restarted = await store.change(ALICE, paused, Change("running"), NOW)
        await CopyJob(ALICE, restarted, store, devices, FakeClock(NOW), source).run()
        assert reads == [(0, CHUNK), (CHUNK, 4), (CHUNK, 4)]
    else:
        assert reads == [(0, 0)]
    result = await store.get(ALICE, RUN)
    assert result.status == "done" and result.content_hash == source_hash
    assert devices.files[SERVER] == {"/copy.txt": b"original", "/copy (1).txt": payload}
    assert devices.commits == 1 and all(d == SERVER for d, _ in devices.calls)


@pytest.mark.parametrize(
    "failure", ["source_changed", "corrupt", "storage_unavailable", "before_commit"]
)
async def test_library_transfer_never_installs_invalid_or_withdrawn_content(failure):
    from mantle.runtime.transfer_jobs import CopyJob
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Transfer

    item, version = UUID(int=820), UUID(int=821)
    store = InMemoryTransferStore(lambda ctx, d: d == SERVER, lambda *_: True)
    row = Transfer(
        RUN,
        None,
        "notes",
        SERVER,
        "/notes",
        "fail",
        CHUNK,
        NOW,
        NOW,
        source_item=item,
        source_version=version,
    )
    devices = TwoDevices()
    payload = b"x" * CHUNK + b"end"
    changed = False

    async def check():
        if changed or (
            failure == "before_commit"
            and len(devices.staged.get((SERVER, str(RUN)), b"")) == len(payload)
        ):
            raise TransferFailed("source_changed", "withdrawn")

    async def read(start, count):
        nonlocal changed
        if start:
            if failure == "storage_unavailable":
                raise OSError("private diagnostic")
            if failure == "corrupt":
                return b""
            changed = failure == "source_changed"
        return payload[start : start + count]

    source = LibrarySource(item, version, len(payload), sha256(payload).hexdigest(), read, check)
    await store.create(ALICE, row)
    await CopyJob(ALICE, row, store, devices, FakeClock(NOW), source).run()
    result = await store.get(ALICE, RUN)
    assert result.status == "failed"
    assert result.error_code == ("source_changed" if failure == "before_commit" else failure)
    assert not devices.commits and not devices.staged and not devices.files[SERVER]


async def test_lost_library_commit_checks_target_even_after_source_withdrawal():
    from mantle.runtime.transfer_jobs import CopyJob
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Transfer

    item, version = UUID(int=820), UUID(int=821)
    store = InMemoryTransferStore(lambda ctx, d: d == SERVER, lambda *_: True)
    row = Transfer(
        RUN,
        None,
        "notes",
        SERVER,
        "/notes",
        "fail",
        CHUNK,
        NOW,
        NOW,
        source_item=item,
        source_version=version,
    )
    devices = TwoDevices(lose_commit=True)

    async def check():
        if devices.commits:
            raise TransferFailed("source_changed", "withdrawn")

    async def read(start, count):
        assert not devices.commits
        return b"abc"

    source = LibrarySource(item, version, 3, sha256(b"abc").hexdigest(), read, check)
    await store.create(ALICE, row)
    await CopyJob(ALICE, row, store, devices, FakeClock(NOW), source).run()
    assert (await store.get(ALICE, RUN)).status == "done"
    assert devices.commits == 1 and devices.calls[-1] == (SERVER, "files.stat")


async def test_withdrawn_frame_is_not_sent_after_waiting_for_the_device_lock():
    import asyncio
    from unittest.mock import Mock

    from mantle_protocol import PingFrame, TimestampPayload

    from mantle.fabric.links import _Wire

    first, release = asyncio.Event(), asyncio.Event()
    sent = []
    socket = Mock()

    async def send(data):
        sent.append(data)
        first.set()
        await release.wait()

    async def check():
        if release.is_set():
            raise TransferFailed("source_changed", "withdrawn")

    socket.send = send
    wire = _Wire(socket)
    frame = PingFrame(id=0, p=TimestampPayload(ts=1))
    active = asyncio.create_task(wire.send(frame))
    await first.wait()
    queued = asyncio.create_task(wire.send(frame, before_send=check))
    await asyncio.sleep(0)
    release.set()
    await active
    with pytest.raises(TransferFailed, match="withdrawn"):
        await queued
    assert len(sent) == 1


async def test_stale_worker_cannot_commit_paused_copy_and_resume_reuses_verified_bytes():
    from mantle.runtime.transfer_jobs import CopyJob
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Change, Transfer

    class PauseStore(InMemoryTransferStore):
        async def change(self, ctx, item, request, now):
            new = await super().change(ctx, item, request, now)
            if request.chunk and new.bytes_done == CHUNK:
                await super().change(ctx, new, Change("paused"), now)
            return new

    devices = TwoDevices()
    payload = b"A" * CHUNK + b"end"
    devices.files[LAPTOP]["/item"] = payload
    row = Transfer(RUN, LAPTOP, "/item", SERVER, "/copy", "fail", CHUNK, NOW, NOW)
    store = PauseStore(lambda ctx, d: ctx == ALICE)
    await store.create(ALICE, row)
    await CopyJob(ALICE, row, store, devices, FakeClock(NOW)).run()
    paused = await store.get(ALICE, RUN)
    assert paused.status == "paused" and paused.bytes_done == CHUNK and not devices.commits
    restarted = await store.change(ALICE, paused, Change("running"), NOW)
    await CopyJob(ALICE, restarted, store, devices, FakeClock(NOW)).run()
    final = await store.get(ALICE, RUN)
    assert final.status == "done" and devices.files[SERVER]["/copy"] == payload
    assert devices.reads == [0, CHUNK]


async def test_durable_corrupt_receipt_prevents_install_and_preserves_original():
    from mantle.runtime.transfer_jobs import CopyJob
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Transfer

    devices = TwoDevices(corrupt=True)
    devices.files[LAPTOP]["/item"] = b"replacement"
    devices.files[SERVER]["/copy"] = b"original"
    row = Transfer(RUN, LAPTOP, "/item", SERVER, "/copy", "overwrite", CHUNK, NOW, NOW)
    store = InMemoryTransferStore(lambda ctx, d: ctx == ALICE)
    await store.create(ALICE, row)
    await CopyJob(ALICE, row, store, devices, FakeClock(NOW)).run()
    result = await store.get(ALICE, RUN)
    assert result.status == "failed" and result.error_code == "corrupt"
    assert devices.files[SERVER]["/copy"] == b"original" and not devices.staged


@pytest.mark.parametrize("lost", ["stage", "commit"])
async def test_durable_delivery_recovers_missing_chunk_ack_and_will_not_replay_ambiguous_commit(
    lost,
):
    from mantle.runtime.transfer_jobs import CopyJob
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Change, Transfer, TransferConflict

    offsets = []

    class LostReply(TwoDevices):
        async def invoke(self, ctx, device_id, op, args, **kwargs):
            result = await super().invoke(ctx, device_id, op, args, **kwargs)
            if args.get("mode") == "stage":
                offsets.append(args["offset"])
                if lost == "stage" and len(offsets) == 2:
                    raise DeviceOffline
            if args.get("mode") == "status" and offsets and result.data.get("offset"):
                result.data["chunk_sha256"] = sha256(b"last").hexdigest()
            if args.get("mode") == "commit" and lost == "commit":
                self.files[SERVER]["/copy"] = b"changed after delivery"
                raise DeviceOffline
            return result

    devices = LostReply()
    devices.files[LAPTOP]["/item"] = b"A" * CHUNK + b"last"
    row = Transfer(RUN, LAPTOP, "/item", SERVER, "/copy", "overwrite", CHUNK, NOW, NOW)
    store = InMemoryTransferStore(lambda ctx, d: ctx == ALICE)
    await store.create(ALICE, row)
    await CopyJob(ALICE, row, store, devices, FakeClock(NOW)).run()
    result = await store.get(ALICE, RUN)
    assert offsets == [0, CHUNK] and devices.commits == 1
    if lost == "stage":
        assert result.status == "done" and result.bytes_done == CHUNK + 4
    else:
        assert result.status == "failed" and result.error_code == "commit_uncertain"
        with pytest.raises(TransferConflict):
            await store.change(ALICE, result, Change("running"), NOW)
        assert devices.files[SERVER]["/copy"] == b"changed after delivery"


async def test_stale_delivery_can_be_verified_while_the_source_is_offline():
    from mantle.runtime.transfer_jobs import STALE_AFTER, CopyJob
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Change, Transfer

    devices = TwoDevices()
    devices.offline.add(LAPTOP)
    devices.files[SERVER]["/copy"] = b""
    row = Transfer(RUN, LAPTOP, "/item", SERVER, "/copy", "overwrite", CHUNK, NOW, NOW)
    store = InMemoryTransferStore(lambda ctx, d: ctx == ALICE)
    await store.create(ALICE, row)
    job = CopyJob(ALICE, row, store, devices, FakeClock(NOW))
    await job.change(Change("running", 0, sha256(b"").hexdigest()))
    await job.verify()
    job.clock.advance(STALE_AFTER)
    await job.reconcile()
    assert job.item.status == "done" and devices.calls == [(SERVER, "files.stat")]


@pytest.mark.parametrize("invalid", [None, "size", "base64", "offset", "eof"])
async def test_rejected_reads_never_report_throughput(invalid):
    from dataclasses import replace

    sizes = []

    class Metered(TwoDevices):
        async def invoke(self, ctx, device_id, op, args, **kwargs):
            reply = await super().invoke(ctx, device_id, op, args, **kwargs)
            if op == "files.read":
                if invalid == "size":
                    reply.data["size"] += 1
                if invalid == "base64":
                    reply.data["data"] = "?" * 32768
                if invalid == "offset":
                    reply.data["offset"] = 123
                if invalid == "eof":
                    reply.data["eof"] = False
                return replace(reply, measured=sizes.append)
            return reply

    devices = Metered()
    devices.files[LAPTOP]["/data/sample"] = b"a" * 24576
    request = copy_file(
        devices,
        ALICE,
        source=LAPTOP,
        source_path="/data/sample",
        target=SERVER,
        target_path="/srv/sample",
        run_id=RUN,
    )
    if invalid:
        with pytest.raises(TransferFailed):
            await request
        assert not sizes
    else:
        await request
        assert sizes == [24576]


@pytest.mark.parametrize(
    ("dest", "expected"),
    [
        ("/doc.txt", "/doc (1).txt"),
        ("/.env", "/.env (1)"),
        (r"C:\a.b\study.tar.gz", r"C:\a.b\study.tar (1).gz"),
        ("/run", "/run (1)"),
        ("/lab/report:final.csv", "/lab/report:final (1).csv"),
        (r"/lab/example.\name", r"/lab/example (1).\name"),
    ],
)
async def test_rename_preserves_the_original_and_persists_the_chosen_name(dest, expected):
    from mantle.runtime.transfer_jobs import CopyJob, choose_destination
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Transfer

    devices = TwoDevices()
    devices.files[LAPTOP]["/item"] = b"new"
    devices.files[SERVER][dest] = b"original"
    row = Transfer(RUN, LAPTOP, "/item", SERVER, dest, "rename", CHUNK, NOW, NOW)
    chosen = await choose_destination(devices, ALICE, row)
    assert chosen.dest_path == expected
    store = InMemoryTransferStore(lambda ctx, d: ctx == ALICE)
    await store.create(ALICE, chosen)
    await CopyJob(ALICE, chosen, store, devices, FakeClock(NOW)).run()
    assert (await store.get(ALICE, RUN)).status == "done"
    assert devices.files[SERVER][dest] == b"original" and devices.files[SERVER][expected] == b"new"


async def test_rename_never_overwrites_a_late_conflict_and_bounds_probes():
    from mantle.runtime.transfer import TransferFailed
    from mantle.runtime.transfer_jobs import CopyJob, choose_destination
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Transfer

    devices = TwoDevices()
    devices.files[LAPTOP]["/item"] = b"new"
    row = Transfer(RUN, LAPTOP, "/item", LAPTOP, "/item", "rename", CHUNK, NOW, NOW)
    chosen = await choose_destination(devices, ALICE, row)
    assert chosen.dest_path == "/item (1)"
    devices.files[LAPTOP][chosen.dest_path] = b"racer"
    store = InMemoryTransferStore(lambda ctx, d: ctx == ALICE)
    await store.create(ALICE, chosen)
    await CopyJob(ALICE, chosen, store, devices, FakeClock(NOW)).run()
    assert (await store.get(ALICE, RUN)).error_code == "already_exists"
    assert devices.files[LAPTOP][chosen.dest_path] == b"racer"
    for i in range(1, 33):
        devices.files[LAPTOP][f"/item ({i})"] = b"exists"
    with pytest.raises(TransferFailed) as err:
        await choose_destination(devices, ALICE, row)
    assert err.value.code == "already_exists"


@pytest.mark.parametrize(
    ("code", "state", "error"),
    [
        ("timeout", "paused", "device_offline"),
        ("device_unavailable", "paused", "device_offline"),
        ("forbidden", "failed", "forbidden"),
        ("unsupported", "failed", "transfer_failed"),
    ],
)
async def test_rename_probes_do_not_treat_device_failures_as_an_available_path(code, state, error):
    from mantle.runtime.protocol import InvokeOutcome
    from mantle.runtime.transfer_jobs import CopyJob
    from mantle.substrate.transfers_fakes import InMemoryTransferStore
    from mantle.substrate.transfers_protocol import Transfer

    class FailedProbe(TwoDevices):
        async def invoke(self, ctx, device_id, op, args, **kwargs):
            assert op == "files.stat" and args["hash"] is False
            return InvokeOutcome(False, None, code, "denied")

    devices = FailedProbe()
    row = Transfer(RUN, LAPTOP, "/item", SERVER, "/item", "rename", CHUNK, NOW, NOW)
    store = InMemoryTransferStore(lambda ctx, d: ctx == ALICE)
    await store.create(ALICE, row)
    job = CopyJob(ALICE, row, store, devices, FakeClock(NOW))
    await job.run()
    assert (job.item.status, job.item.error_code, job.item.dest_resolved) == (state, error, False)
