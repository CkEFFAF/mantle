"""Two real device clients move a file between themselves; the gateway only coordinates (m23 §4)."""

import asyncio
import hashlib
import os
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from ipaddress import IPv4Address
from pathlib import Path
from uuid import UUID

import pytest
from mantle_device import direct as device_direct
from mantle_device.direct import Address
from mantle_device.errors import OperationError
from mantle_device.files import set_allowed
from mantle_device.operations import Operations
from pydantic import JsonValue

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.runtime import transfer
from mantle.runtime.protocol import DeviceOffline, DeviceView, InvokeOutcome, LogSink
from mantle.runtime.transfer import CHUNK, copy_file, copy_path
from mantle.runtime.transfer_jobs import CopyJob
from mantle.substrate.transfers_fakes import InMemoryTransferStore
from mantle.substrate.transfers_protocol import Change, Transfer

ALICE = TenantContext(UUID(int=5901))
A, B = UUID(int=5910), UUID(int=5911)
RUN = UUID(int=5930)
NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
FEATURES = frozenset({"files", "files.v2", "transfer.v1", "transfer.direct.v1"})


@dataclass
class Real:
    ops: dict[UUID, Operations]
    calls: list[tuple[UUID, str]] = field(default_factory=list)
    features: dict[UUID, frozenset[str]] = field(default_factory=lambda: {A: FEATURES, B: FEATURES})
    drop_after: int | None = None
    """Lose the receiver's gateway link after this many receipts, once."""

    elsewhere: bool = False
    """Hand out an address where nothing answers."""

    def with_file_guard(self, guard):
        return self

    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        return [DeviceView(key, "D", True, self.features[key]) for key in self.ops]

    async def owned(self, ctx: TenantContext, device_id: UUID) -> DeviceView | None:
        return DeviceView(device_id, "D", True, self.features[device_id])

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
        self.calls.append((device_id, op))
        lost = asyncio.Event()

        async def emit(level: str, message: str) -> None:
            if on_log and not lost.is_set():
                await on_log(level, message)
            if self.drop_after is not None and "sha256" in message:
                self.drop_after -= 1
                if self.drop_after <= 0:
                    self.drop_after = None
                    lost.set()

        work = asyncio.create_task(self.ops[device_id].run(op, dict(args), emit))
        gone = asyncio.create_task(lost.wait())
        try:
            await asyncio.wait((work, gone), return_when=asyncio.FIRST_COMPLETED, timeout=timeout_s)
            if gone.done():
                raise DeviceOffline
            reply = work.result()
            if op == "transfer.open" and self.elsewhere:
                reply["peers"] = [peer | {"host": "127.0.0.9"} for peer in reply["peers"]]
            return InvokeOutcome(True, reply)
        except OperationError as error:
            return InvokeOutcome(False, None, error.code, str(error))
        finally:
            work.cancel()
            gone.cancel()
            await asyncio.gather(work, gone, return_exceptions=True)

    def used(self, op: str) -> int:
        return sum(name == op for _, name in self.calls)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Real, Path, Path]:
    monkeypatch.setattr(device_direct, "private_address", IPv4Address)
    monkeypatch.setattr(device_direct, "RECEIPT_EVERY_S", 0.0)
    monkeypatch.setattr(device_direct, "DIAL_S", 1.0)
    ops = {}
    roots = []
    for key in (A, B):
        config, root = tmp_path / f"config-{key.int}", tmp_path / str(key.int)
        config.mkdir()
        root.mkdir()
        set_allowed(config, [root])
        ops[key] = Operations(config)
        ops[key]._direct.addresses = lambda: [Address("127.0.0.1", 8, "lan")]
        roots.append(root)
    return Real(ops), roots[0], roots[1]


async def start(real: Real, a: Path, b: Path, data: bytes) -> tuple[CopyJob, InMemoryTransferStore]:
    (a / "m.bin").write_bytes(data)
    row = Transfer(RUN, A, str(a / "m.bin"), B, str(b / "out" / "m.bin"), "fail", CHUNK, NOW, NOW)
    store = InMemoryTransferStore(lambda ctx, d: ctx == ALICE)
    await store.create(ALICE, row)
    return CopyJob(ALICE, row, store, real, FakeClock(NOW)), store


def check(row: Transfer | None, data: bytes, file: Path, route: str) -> None:
    assert row is not None
    assert (row.status, row.error_code, row.route) == ("done", None, route)
    assert row.bytes_done == len(data) and file.read_bytes() == data
    parts = b"".join(
        hashlib.sha256(data[i : i + CHUNK]).digest() for i in range(0, len(data), CHUNK)
    )
    assert row.manifest_sha256 == hashlib.sha256(parts).hexdigest()


async def test_a_large_file_skips_the_gateway(world) -> None:
    real, a, b = world
    data = os.urandom(CHUNK * 60 + 5)
    job, store = await start(real, a, b, data)
    await job.run()
    check(await store.get(ALICE, RUN), data, b / "out" / "m.bin", "direct_lan")
    assert real.used("files.read") == 0


async def test_the_source_listens_when_the_target_cannot(world) -> None:
    real, a, b = world
    real.ops[B]._direct.addresses = lambda: []
    real.ops[A]._direct.addresses = lambda: [Address("127.0.0.1", 8, "overlay")]
    data = os.urandom(CHUNK * 20)
    job, store = await start(real, a, b, data)
    await job.run()
    check(await store.get(ALICE, RUN), data, b / "out" / "m.bin", "direct_overlay")
    assert (A, "transfer.serve") in real.calls and real.used("files.read") == 0


async def test_unreachable_devices_fall_back_to_the_gateway(world) -> None:
    real, a, b = world
    real.elsewhere = True
    data = os.urandom(CHUNK * 12 + 1)
    job, store = await start(real, a, b, data)
    async with asyncio.timeout(20):
        await job.run()
    check(await store.get(ALICE, RUN), data, b / "out" / "m.bin", "via_server")
    assert real.used("transfer.dial") == 2 and real.used("files.read") == 13


async def test_a_file_above_the_relay_limit_needs_a_direct_route(world, monkeypatch) -> None:
    real, a, b = world
    monkeypatch.setattr(transfer, "MAX_BYTES", CHUNK * 10)
    monkeypatch.setitem(copy_file.__kwdefaults__, "max_bytes", CHUNK * 10)
    data = os.urandom(CHUNK * 12)
    job, store = await start(real, a, b, data)
    await job.run()
    check(await store.get(ALICE, RUN), data, b / "out" / "m.bin", "direct_lan")

    real.ops[A]._direct.addresses = real.ops[B]._direct.addresses = lambda: []
    again = replace(job.item, id=UUID(int=5931), status="running", dest_path=str(b / "two.bin"))
    again = replace(again, size=None, bytes_done=0, content_hash=None, manifest_sha256=None)
    await store.create(ALICE, again)
    await CopyJob(ALICE, again, store, real, FakeClock(NOW)).run()
    row = await store.get(ALICE, again.id)
    assert row and (row.status, row.error_code) == ("failed", "direct_required")


async def test_a_lost_receiver_resumes_without_resending(world) -> None:
    real, a, b = world
    data = os.urandom(CHUNK * 100)
    real.drop_after = 3
    job, store = await start(real, a, b, data)
    await job.run()
    check(await store.get(ALICE, RUN), data, b / "out" / "m.bin", "direct_lan")
    assert real.used("transfer.open") == 2 and real.used("files.read") == 0


async def test_older_clients_keep_using_the_gateway(world) -> None:
    real, a, b = world
    real.features[A] -= {"transfer.direct.v1"}
    data = os.urandom(CHUNK * 10)
    job, store = await start(real, a, b, data)
    await job.run()
    check(await store.get(ALICE, RUN), data, b / "out" / "m.bin", "via_server")
    assert real.used("transfer.open") == 0


async def test_pausing_stops_both_devices(world) -> None:
    real, a, b = world
    data = os.urandom(CHUNK * 200)
    job, store = await start(real, a, b, data)
    real_change = store.change

    async def change(ctx, item, request, now):
        updated = await real_change(ctx, item, request, now)
        if request.chunks and updated.bytes_done >= CHUNK * 16:
            await real_change(ctx, updated, Change("paused"), now)
        return updated

    store.change = change
    async with asyncio.timeout(10):
        await job.run()
    row = await store.get(ALICE, RUN)
    assert row and row.status == "paused" and row.bytes_done < len(data)
    store.change = real_change
    job.item = await real_change(ALICE, row, Change("running"), NOW)
    await job.run()
    check(await store.get(ALICE, RUN), data, b / "out" / "m.bin", "direct_lan")


async def test_a_changed_source_is_reported(world) -> None:
    real, a, b = world
    job, store = await start(real, a, b, os.urandom(CHUNK * 40))
    block = real.ops[A]._files.block

    def rewriting(args, offset, length):
        if offset >= CHUNK * 16:
            (a / "m.bin").write_bytes(os.urandom(CHUNK * 40))
        return block(args, offset, length)

    real.ops[A]._files.block = rewriting
    await job.run()
    row = await store.get(ALICE, RUN)
    assert row and (row.status, row.error_code) == ("failed", "source_changed")
    assert not (b / "out" / "m.bin").exists()


async def test_a_bot_copies_a_folder_directly(world) -> None:
    real, a, b = world
    (a / "set").mkdir()
    big, small = os.urandom(CHUNK * 9), b"notes"
    (a / "set" / "big.bin").write_bytes(big)
    (a / "set" / "small.txt").write_bytes(small)
    copied = await copy_path(
        real, ALICE, source=A, source_path=str(a / "set"), target=B,
        target_path=str(b / "set"), run_id=RUN, source_root=str(a), target_root=str(b),
    )  # fmt: skip
    assert copied.files == 2 and copied.verified and copied.bytes == len(big) + len(small)
    assert (b / "set" / "big.bin").read_bytes() == big
    assert (b / "set" / "small.txt").read_bytes() == small
    assert real.used("transfer.dial") == 1 and real.used("files.read") == 1
