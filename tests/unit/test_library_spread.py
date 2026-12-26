"""Library files on devices: copies, the server as a cache, reading back, checks and removal."""

import asyncio
import base64
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import pytest

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.tenancy import TenantContext
from mantle.files.device import CHUNK
from mantle.files.objects import Prepared
from mantle.files.spread import SpreadBlobs, device_path
from mantle.gateway import library_spread
from mantle.gateway.library_spread import DISK_RESERVE, SMALL, Spreader
from mantle.runtime.devices import DeviceOffline, DeviceView, InvokeOutcome
from mantle.substrate.library_copies_fakes import FakeBlob, InMemoryLibraryCopies
from mantle.substrate.library_copies_protocol import Host, StoragePlan, StoredFile
from mantle.substrate.library_protocol import StorageUnavailable

ALICE = TenantContext(UUID(int=8101))
LAB, DESK, HOME = UUID(int=8110), UUID(int=8111), UUID(int=8112)
FEATURES = frozenset({"files.v2", "files.delete.v1"})
GB = 1024**3


@dataclass
class Machines:
    """Device links and files, answering like the device client does."""

    features: dict[UUID, frozenset[str]] = field(
        default_factory=lambda: {LAB: FEATURES, DESK: FEATURES}
    )
    disks: dict[UUID, dict[str, bytes]] = field(
        default_factory=lambda: {LAB: {}, DESK: {}, HOME: {}}
    )
    staged: dict[str, bytes] = field(default_factory=dict)
    refuse: dict[UUID, str] = field(default_factory=dict)
    said: str = ""
    calls: list[tuple[UUID, str]] = field(default_factory=list)

    def connected(self) -> list[tuple[UUID, UUID, frozenset[str]]]:
        return [(ALICE.user_id, device, f) for device, f in self.features.items()]

    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        return [DeviceView(d, "x", True, f) for d, f in self.features.items()]

    @staticmethod
    def version(data: bytes) -> str:
        return f"{len(data)}-{int(sha256(data).hexdigest()[:8], 16)}"

    async def invoke(self, ctx, device_id, op, args, *, run_id, timeout_s, **_) -> InvokeOutcome:
        await asyncio.sleep(0)
        if device_id not in self.features:
            raise DeviceOffline
        self.calls.append((device_id, op))
        disk, path = self.disks[device_id], args["path"]

        def no(code: str) -> InvokeOutcome:
            return InvokeOutcome(False, None, code, self.said)

        if op == "files.write":
            if refused := self.refuse.get(device_id):
                return no(refused)
            key, data = args["transfer_id"], base64.b64decode(args["data"])
            if args["mode"] == "status":
                return InvokeOutcome(True, {"path": path, "offset": 0, "source": None})
            if args["mode"] == "stage":
                self.staged[key] = self.staged.get(key, b"") + data
                return InvokeOutcome(True, {"path": path, "written": len(data)})
            whole = self.staged.pop(key, b"")
            if args["mode"] == "abort":
                return InvokeOutcome(True, {"path": path})
            if path in disk:
                return no("already_exists")
            digest = sha256(whole).hexdigest()
            assert digest == args["sha256"]
            disk[path] = whole
            return InvokeOutcome(True, {"path": path, "written": 1, "content_hash": digest})
        if path not in disk:
            return no("not_found")
        data = disk[path]
        digest = sha256(data).hexdigest()
        if op == "files.delete":
            if args["sha256"] != digest:
                return no("version_conflict")
            del disk[path]
            return InvokeOutcome(True, {"path": path, "deleted": True})
        if op == "files.stat":
            name = path.rsplit("/", 1)[-1]
            return InvokeOutcome(
                True,
                {
                    "path": path,
                    "name": name,
                    "kind": "file",
                    "size": len(data),
                    "mtime": 1.0,
                    "version": self.version(data),
                    "content_hash": digest if args["hash"] else None,
                },
            )
        assert op == "files.read"
        if args.get("version", self.version(data)) != self.version(data):
            return no("version_conflict")
        start = args["offset"]
        chunk = data[start : start + args["length"]]
        return InvokeOutcome(
            True,
            {
                "path": path,
                "offset": start,
                "size": len(data),
                "version": self.version(data),
                "data": base64.b64encode(chunk).decode(),
                "eof": start + len(chunk) == len(data),
            },
        )


@dataclass
class World:
    clock: FakeClock
    store: InMemoryLibraryCopies
    machines: Machines
    blobs: SpreadBlobs
    spreader: Spreader
    space: list[int]

    async def add(self, data: bytes, name: str = "论文 1.pdf") -> str:
        digest = sha256(data).hexdigest()
        self.store.owner(ALICE.user_id).blobs[digest] = FakeBlob(len(data), self.clock.now(), name)
        path = self.blobs.root / f"new-{digest}"
        path.write_bytes(data)
        await self.blobs.put(ALICE.user_id, Prepared(path, digest, "text/plain", len(data)))
        return digest

    async def plan(
        self,
        *devices: UUID,
        copies: int = 2,
        cache: int = GB,
        most: int = GB,
        main: UUID | None = None,
    ) -> None:
        hosts = tuple(
            Host(device, "/data/库", most, role="main" if device == main else "backup")
            for device in devices
        )
        await self.store.save_plan(ALICE, StoragePlan(copies, cache, hosts), self.clock.now())

    def on(self, device: UUID) -> list[bytes]:
        return list(self.machines.disks[device].values())

    async def read(self, digest: str, start: int = 0, size: int | None = None) -> bytes:
        size = self.store.owner(ALICE.user_id).blobs[digest].size if size is None else size
        return await joined(await self.blobs.open(ALICE.user_id, digest, start, size))


async def joined(stream: AsyncIterator[bytes]) -> bytes:
    return b"".join([part async for part in stream])


@pytest.fixture
async def world(tmp_path: Path) -> AsyncIterator[World]:
    clock = FakeClock(SystemClock().now())
    store = InMemoryLibraryCopies(dict.fromkeys((LAB, DESK, HOME), ALICE.user_id))
    machines = Machines()

    async def copies() -> InMemoryLibraryCopies:
        return store

    async def bridge() -> Machines:
        return machines

    blobs = SpreadBlobs(tmp_path, copies, clock, TenantContext)
    space = [100 * GB]
    spreader = Spreader(machines, blobs, bridge, clock, UUID7Source(clock), lambda _: space[0])
    blobs.remote = spreader
    yield World(clock, store, machines, blobs, spreader, space)
    await spreader.close()


def test_device_names_stay_readable_and_unique():
    now = SystemClock().now()
    file = StoredFile("ab" * 32, 1, True, 'A: "b"/c.pdf', now)
    month = f"{now:%Y-%m}"
    assert device_path("/data/lib/", file) == f"/data/lib/{month}/A_ _b__c-abababab.pdf"
    assert device_path("D:\\库", file, 2) == f"D:\\库\\{month}\\A_ _b__c-abababab-2.pdf"
    assert device_path("/", StoredFile("ab" * 32, 1, True, None, now)) == f"/{month}/file-abababab"
    long = device_path("/d", StoredFile("ab" * 32, 1, True, "长" * 200 + ".docx", now))
    assert long.endswith("-abababab.docx") and len(long.rsplit("/", 1)[1].encode()) < 200


async def test_files_get_their_copies_before_the_server_lets_go(world: World):
    digest = await world.add(b"paper")
    await world.spreader.round(ALICE)
    assert world.blobs.has(ALICE.user_id, digest) and not world.machines.calls

    await world.plan(LAB, DESK, cache=0)
    del world.machines.features[DESK]
    world.clock.advance(timedelta(hours=1))
    await world.spreader.round(ALICE)
    # One of two devices is away, so the server still keeps the file.
    assert world.on(LAB) == [b"paper"] and world.blobs.has(ALICE.user_id, digest)
    assert (await world.store.use(ALICE)).waiting_files == 1

    world.machines.features[DESK] = FEATURES
    await world.spreader.round(ALICE)
    assert world.on(DESK) == [b"paper"] and not world.blobs.has(ALICE.user_id, digest)
    use = await world.store.use(ALICE)
    assert (use.waiting_files, use.cached_bytes, use.lost_files) == (0, 0, 0)
    [path] = world.machines.disks[LAB]
    assert path.startswith("/data/库/") and path.endswith(f"/论文 1-{digest[:8]}.pdf")

    # Opening it brings it back, and the next reader needs no device.
    assert await world.read(digest) == b"paper"
    assert world.blobs.has(ALICE.user_id, digest)
    world.machines.features.clear()
    assert await world.read(digest, 1, 3) == b"ape"


async def test_new_files_and_recent_ones_stay_in_the_cache(world: World):
    await world.plan(LAB, copies=1, cache=10)
    old, used = await world.add(b"a" * 8, "old"), await world.add(b"b" * 8, "used")
    await world.spreader.round(ALICE)
    assert len(world.on(LAB)) == 2 and world.blobs.has(ALICE.user_id, old)
    world.clock.advance(timedelta(hours=1))
    await world.read(used)
    await world.spreader.round(ALICE)
    assert not world.blobs.has(ALICE.user_id, old) and world.blobs.has(ALICE.user_id, used)


async def test_a_full_server_disk_empties_the_cache_early(world: World):
    await world.plan(LAB, copies=1)
    digest = await world.add(b"x" * 100)
    world.clock.advance(timedelta(hours=1))
    await world.spreader.round(ALICE)
    assert world.blobs.has(ALICE.user_id, digest)
    world.space[0] = DISK_RESERVE - 50
    await world.spreader.round(ALICE)
    assert not world.blobs.has(ALICE.user_id, digest)
    world.space[0] = 0
    with pytest.raises(StorageUnavailable):
        await world.read(digest)


async def test_large_files_are_served_while_the_cache_refills(world: World):
    data = bytes(range(256)) * ((SMALL + CHUNK) // 256)
    await world.plan(LAB, copies=1, cache=0)
    digest = await world.add(data)
    world.clock.advance(timedelta(hours=1))
    await world.spreader.round(ALICE)
    assert not world.blobs.has(ALICE.user_id, digest)
    assert await world.read(digest, CHUNK - 3, CHUNK + 9) == data[CHUNK - 3 : 2 * CHUNK + 6]
    assert await world.spreader.fill(ALICE, digest)
    assert await world.read(digest) == data
    leftovers = world.blobs.root / "library-parts" / "from-devices"
    assert list(leftovers.iterdir()) == []


async def test_a_changed_copy_is_not_served_and_is_replaced(world: World):
    await world.plan(LAB, DESK, cache=0)
    digest = await world.add(b"original")
    world.clock.advance(timedelta(hours=1))
    await world.spreader.round(ALICE)
    [path] = world.machines.disks[LAB]
    world.machines.disks[LAB][path] = b"edited!!"
    assert await world.read(digest) == b"original"
    assert [c.device_id for c in await world.store.copies(ALICE, digest)] == [DESK]
    await world.spreader.round(ALICE)
    # The edited file is somebody's work: it stays, and the copy goes next to it.
    assert sorted(world.on(LAB)) == [b"edited!!", b"original"]


async def test_old_copies_are_checked_again(world: World):
    await world.plan(LAB, copies=1)
    digest = await world.add(b"check me")
    await world.spreader.round(ALICE)
    world.machines.disks[LAB].clear()
    world.clock.advance(timedelta(days=8))
    await world.spreader.round(ALICE)
    assert await world.store.copies(ALICE, digest) == []
    await world.spreader.round(ALICE)
    assert world.on(LAB) == [b"check me"]


async def test_asking_while_devices_are_away_brings_the_file_back_later(world: World):
    await world.plan(LAB, copies=1, cache=0)
    digest = await world.add(b"later")
    world.clock.advance(timedelta(hours=1))
    await world.spreader.round(ALICE)
    world.machines.features.clear()
    with pytest.raises(StorageUnavailable):
        await world.read(digest)
    world.machines.features[LAB] = FEATURES
    await world.spreader.round(ALICE, full=False)
    assert world.blobs.has(ALICE.user_id, digest)


async def test_another_process_waits_for_the_server_to_fetch(world: World):
    await world.plan(LAB, copies=1, cache=0)
    digest = await world.add(b"worker")
    world.clock.advance(timedelta(hours=1))
    await world.spreader.round(ALICE)
    worker = SpreadBlobs(world.blobs.root, world.blobs.copies, world.clock, TenantContext, wait_s=5)

    async def server() -> None:
        while not await world.store.wanted(ALICE, 5):
            await asyncio.sleep(0.01)
        await world.spreader.round(ALICE, full=False)

    stream, _ = await asyncio.gather(worker.open(ALICE.user_id, digest, 0, 6), server())
    assert await joined(stream) == b"worker"


async def test_leaving_a_device_moves_files_first(world: World):
    await world.plan(LAB, copies=1, cache=0)
    digest = await world.add(b"moving")
    world.clock.advance(timedelta(hours=1))
    await world.spreader.round(ALICE)
    await world.plan(DESK, copies=1, cache=0)
    await world.spreader.round(ALICE)
    assert world.on(LAB) == [] and world.on(DESK) == [b"moving"]
    # Without any device everything comes home before the last copy goes.
    await world.plan(cache=0)
    await world.spreader.round(ALICE)
    assert world.blobs.has(ALICE.user_id, digest) and world.on(DESK) == []


async def test_deleted_files_leave_devices_that_can_delete(world: World):
    await world.plan(LAB, DESK)
    digest = await world.add(b"gone")
    await world.spreader.round(ALICE)
    del world.store.owner(ALICE.user_id).blobs[digest]
    world.machines.features[DESK] = frozenset({"files.v2"})
    await world.spreader.round(ALICE)
    assert world.on(LAB) == [] and world.on(DESK) == [b"gone"]
    world.machines.features[DESK] = FEATURES
    await world.spreader.round(ALICE)
    assert world.on(DESK) == [] and await world.store.copies(ALICE, digest) == []


async def test_limits_and_refusals_are_shown_per_device(world: World):
    await world.plan(LAB, DESK, most=10)
    world.machines.refuse[DESK] = "forbidden"
    first, second = await world.add(b"a" * 8, "a"), await world.add(b"b" * 8, "b")
    await world.spreader.round(ALICE)
    errors = {h.device_id: h.error for h in (await world.store.plan(ALICE)).hosts}
    assert errors == {LAB: "full", DESK: "denied"}
    # What the device says decides what the owner is told to do.
    world.machines.said = "The path is outside the allowed folders"
    await world.spreader.round(ALICE)
    assert {h.error for h in (await world.store.plan(ALICE)).hosts} == {"full", "outside"}
    world.machines.refuse[DESK] = "not_found"
    await world.spreader.round(ALICE)
    assert {h.error for h in (await world.store.plan(ALICE)).hosts} == {"full", "folder"}
    assert len(world.on(LAB)) == 1 and world.on(DESK) == []
    assert world.blobs.has(ALICE.user_id, first) and world.blobs.has(ALICE.user_id, second)
    world.machines.refuse.clear()
    await world.plan(LAB, DESK)
    await world.spreader.round(ALICE)
    assert len(world.on(LAB)) == len(world.on(DESK)) == 2
    assert [h.error for h in (await world.store.plan(ALICE)).hosts] == [None, None]


async def test_a_copy_that_was_not_recorded_is_recognised(world: World):
    await world.plan(LAB, copies=1)
    digest = await world.add(b"twice")
    await world.spreader.round(ALICE)
    await world.store.forget(ALICE, digest, LAB)
    await world.spreader.round(ALICE)
    assert world.on(LAB) == [b"twice"] and len(await world.store.copies(ALICE, digest)) == 1


async def test_ticks_run_one_round_per_owner_and_a_change_makes_it_a_full_one(world, monkeypatch):
    rounds: list[bool] = []

    async def round(ctx, *, full=True):
        rounds.append(full)
        await asyncio.sleep(0)

    monkeypatch.setattr(world.spreader, "round", round)

    async def settle() -> None:
        for _ in range(5):
            await asyncio.sleep(0)

    world.spreader.tick()
    world.spreader.tick()
    await settle()
    world.spreader.tick()
    await settle()
    world.spreader.nudge(ALICE.user_id)
    world.spreader.tick()
    await settle()
    world.clock.advance(library_spread._EVERY)
    world.spreader.tick()
    await settle()
    assert rounds == [True, False, True, True]


async def test_the_main_device_has_everything_and_the_backup_catches_up(world: World):
    world.machines.features[HOME] = FEATURES
    await world.plan(LAB, DESK, HOME, main=DESK)
    del world.machines.features[DESK]
    first = await world.add(b"one")
    world.clock.advance(timedelta(hours=1))
    await world.spreader.round(ALICE)
    # Two copies: one is the main device's, whoever else is on.
    assert len(world.on(LAB) + world.on(HOME)) == 1 and world.blobs.has(ALICE.user_id, first)
    assert (await world.store.use(ALICE)).waiting_files == 1
    world.machines.features[DESK] = FEATURES
    await world.spreader.round(ALICE)
    assert world.on(DESK) == [b"one"] and len(world.on(LAB) + world.on(HOME)) == 1
    assert (await world.store.use(ALICE)).waiting_files == 0
    # Read from the main device while it is on.
    assert (await world.store.copies(ALICE, first))[0].device_id == DESK


async def test_small_files_stay_and_large_ones_leave_when_nobody_opens_them(world, monkeypatch):
    monkeypatch.setattr(library_spread, "KEPT_SMALL", 10)
    await world.plan(LAB, DESK, main=LAB)
    paper, video = await world.add(b"paper"), await world.add(b"v" * 100)
    await world.spreader.round(ALICE)
    world.clock.advance(timedelta(days=29))
    await world.spreader.round(ALICE)
    assert world.blobs.has(ALICE.user_id, video)
    world.clock.advance(timedelta(days=2))
    await world.spreader.round(ALICE)
    assert world.blobs.has(ALICE.user_id, paper) and not world.blobs.has(ALICE.user_id, video)
    # A small one that is missing comes back by itself; both devices off, it still opens.
    assert await world.store.evict(ALICE, paper)
    await world.blobs.delete(ALICE.user_id, paper)
    await world.spreader.round(ALICE)
    world.machines.features.clear()
    assert await world.read(paper) == b"paper"


async def test_a_whole_large_file_crosses_the_devices_line_once(world: World):
    data = bytes(range(256)) * ((SMALL + CHUNK) // 256)
    await world.plan(LAB, copies=1, cache=0)
    digest = await world.add(data)
    world.clock.advance(timedelta(hours=1))
    await world.spreader.round(ALICE)
    world.machines.calls.clear()
    assert await world.read(digest) == data
    assert len(world.machines.calls) == -(-len(data) // CHUNK)
    assert world.blobs.has(ALICE.user_id, digest)
    # Given up half way: nothing is left behind, and the server fetches it on its own.
    assert await world.store.evict(ALICE, digest)
    await world.blobs.delete(ALICE.user_id, digest)
    stream = await world.blobs.open(ALICE.user_id, digest, 0, len(data))
    await anext(stream)
    await stream.aclose()  # type: ignore[attr-defined]
    assert await world.spreader.fill(ALICE, digest)
    assert list((world.blobs.root / "library-parts" / "from-devices").iterdir()) == []
