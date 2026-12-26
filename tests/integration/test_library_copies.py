"""Where library files are kept: one contract for both stores."""

from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.library_copies import PostgresLibraryCopies
from mantle.substrate.library_copies_fakes import FakeBlob, InMemoryLibraryCopies
from mantle.substrate.library_copies_protocol import (
    Copy,
    Host,
    HostRole,
    HostUnavailable,
    StoragePlan,
)

ME, OTHER = TenantContext(OWNER), TenantContext(STRANGER)
LAB, DESK, OLD, THEIRS = (UUID(int=8800 + n) for n in range(4))
A, B, C = "a" * 64, "b" * 64, "c" * 64


class Store:
    """The store under test, with ways to change what it does not own."""

    def __init__(self, subject, database: Database | None) -> None:
        self.subject, self.database = subject, database

    async def blob(self, ctx: TenantContext, sha: str, size: int, clock: FakeClock, **more) -> None:
        if self.database is None:
            self.subject.owner(ctx.user_id).blobs[sha] = FakeBlob(size, clock.now(), **more)
            return
        async with self.database.tenant_transaction(ctx) as conn:
            count = more.get("refcount", 1)
            await conn.execute(
                """INSERT INTO public.blobs(owner_kind,owner_id,sha256,size,media_type,storage_key,
                     refcount,zero_since,created_at) VALUES('user',$1,$2,$3,'text/plain','k',$4,$5,$6)""",
                ctx.user_id,
                sha,
                size,
                count,
                None if count else clock.now(),
                clock.now(),
            )

    async def remove(self, sha: str) -> None:
        if self.database is None:
            del self.subject.owner(OWNER).blobs[sha]
            return
        async with self.database.tenant_transaction(ME) as conn:
            await conn.execute(
                "DELETE FROM public.blobs WHERE owner_id=$1 AND sha256=$2", OWNER, sha
            )

    async def revoke(self, device: UUID) -> None:
        if self.database is None:
            del self.subject.devices[device]
            return
        async with self.database.tenant_transaction(ME) as conn:
            await conn.execute(
                "UPDATE public.devices SET revoked_at=enrolled_at WHERE owner_id=$1 AND id=$2",
                OWNER,
                device,
            )


@pytest.fixture
async def copies_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    now = SystemClock().now()
    for ctx, devices in ((ME, (LAB, DESK, OLD)), (OTHER, (THEIRS,))):
        async with group_db.tenant_transaction(ctx) as conn:
            for device in devices:
                await conn.execute(
                    """INSERT INTO public.devices (id,owner_kind,owner_id,name,labels,projects,
                         inventory,inventory_hash,excluded,public_key,cert_serial,cert_expires_at,
                         enrolled_at,last_inventory_at,protocol_version,client_version)
                       VALUES ($1,'user',$2,'Host','{}','{}','{}',$3,'{}',$4,$5,$6,$7,$7,4,'0.3.5')""",
                    device,
                    ctx.user_id,
                    b"h" * 32,
                    device.bytes * 2,
                    f"c{device.int:x}",
                    now + timedelta(days=9),
                    now,
                )
    yield group_db
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for sql in (
            "DELETE FROM public.library_storage WHERE owner_id=ANY(%s::uuid[])",
            "DELETE FROM public.blobs WHERE owner_id=ANY(%s::uuid[])",
            "DELETE FROM public.devices WHERE owner_id=ANY(%s::uuid[])",
        ):
            conn.execute(sql, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> Store:
    if request.param == "fake":
        owners = {LAB: OWNER, DESK: OWNER, OLD: OWNER, THEIRS: STRANGER}
        return Store(InMemoryLibraryCopies(owners), None)
    database = request.getfixturevalue("copies_db")
    return Store(PostgresLibraryCopies(database), database)


def host(device: UUID, most: int = 1000, role: HostRole = "backup") -> Host:
    return Host(device, "/data", most, role=role)


def copy(sha: str, device: UUID, clock: FakeClock, size: int = 10) -> Copy:
    return Copy(sha, device, f"/data/{sha[:4]}", "1-2", size, clock.now())


async def test_plan_is_private_and_names_only_own_devices(store: Store):
    clock, subject = FakeClock(SystemClock().now()), store.subject
    assert await subject.plan(ME) == StoragePlan()
    plan = StoragePlan(2, 500, (host(LAB), host(DESK)))
    await subject.save_plan(ME, plan, clock.now())
    assert await subject.plan(ME) == plan and plan.needed() == 2
    assert await subject.plan(OTHER) == StoragePlan()
    await subject.host_error(ME, LAB, "full")
    await subject.host_error(OTHER, DESK, "full")
    assert [h.error for h in (await subject.plan(ME)).hosts] == ["full", None]
    for bad in ((host(THEIRS),), (host(LAB), host(LAB))):
        with pytest.raises(HostUnavailable):
            await subject.save_plan(ME, StoragePlan(1, 500, bad), clock.now())
    await subject.save_plan(ME, StoragePlan(3, 600, (host(LAB),)), clock.now())
    saved = await subject.plan(ME)
    assert saved == StoragePlan(3, 600, (host(LAB),)) and saved.needed() == 1
    await store.revoke(LAB)
    assert (await subject.plan(ME)).hosts == ()
    with pytest.raises(HostUnavailable):
        await subject.save_plan(ME, StoragePlan(1, 500, (host(LAB),)), clock.now())


async def test_copies_decide_what_may_leave_the_server(store: Store):
    clock, subject = FakeClock(SystemClock().now()), store.subject
    await store.blob(ME, A, 10, clock)
    clock.advance(timedelta(seconds=1))
    await store.blob(ME, B, 20, clock)
    await store.blob(ME, C, 40, clock, refcount=0)
    await store.blob(OTHER, A, 10, clock)
    clock.advance(timedelta(hours=1))
    later = clock.now()
    assert await subject.short(ME, [LAB, DESK], 9) == []
    assert not await subject.evict(ME, A), "nothing leaves while no device keeps files"

    await subject.save_plan(ME, StoragePlan(2, 0, (host(LAB), host(DESK))), clock.now())
    assert [f.sha256 for f in await subject.short(ME, [LAB], 9)] == [A, B]
    assert len(await subject.short(ME, [LAB], 1)) == 1
    assert await subject.short(ME, [], 9) == []
    await subject.keep(ME, copy(A, LAB, clock))
    assert [f.sha256 for f in await subject.short(ME, [LAB], 9)] == [B]
    assert [f.sha256 for f in await subject.short(ME, [DESK], 9)] == [B, A]
    assert not await subject.evict(ME, A)
    assert await subject.surplus(ME, 0, later, 9) == []
    await subject.keep(ME, copy(A, DESK, clock))
    [file] = await subject.surplus(ME, 0, later, 9)
    assert (file.sha256, file.cached, file.holders) == (A, True, (LAB, DESK))
    assert await subject.surplus(ME, 30, later, 9) == []
    assert await subject.surplus(ME, 0, later - timedelta(days=1), 9) == []

    use = await subject.use(ME)
    assert (use.files, use.bytes, use.cached_bytes) == (2, 30, 30)
    assert (use.waiting_files, use.waiting_bytes, use.lost_files) == (1, 20, 0)
    assert {d: (u.files, u.bytes) for d, u in use.hosts.items()} == {LAB: (1, 10), DESK: (1, 10)}
    assert (await subject.use(OTHER)).hosts == {}

    assert not await subject.evict(OTHER, A)
    assert await subject.evict(ME, A) and not await subject.evict(ME, A)
    assert (await subject.file(ME, A)).cached is False
    assert (await subject.file(OTHER, A)).cached is True
    assert await subject.file(ME, C) is None
    assert (await subject.use(ME)).cached_bytes == 20

    # Asked for, and brought back.
    assert await subject.wanted(ME, 9) == []
    await subject.want(OTHER, B, clock.now())
    await subject.want(ME, A, clock.now())
    assert [f.sha256 for f in await subject.wanted(ME, 9)] == [A]
    assert await subject.wanted(OTHER, 9) == []
    await subject.restored(ME, A, clock.now())
    assert (await subject.file(ME, A)).cached and await subject.wanted(ME, 9) == []
    await subject.touch(ME, A, clock.now())


async def test_copies_are_checked_replaced_and_removed(store: Store):
    clock, subject = FakeClock(SystemClock().now()), store.subject
    await store.blob(ME, A, 10, clock)
    await subject.save_plan(ME, StoragePlan(1, 0, (host(OLD),)), clock.now())
    first = copy(A, OLD, clock)
    await subject.keep(ME, first)
    assert await subject.copies(ME, A) == [first] and await subject.copies(OTHER, A) == []
    clock.advance(timedelta(days=9))
    now = clock.now()
    assert await subject.stale(ME, [OLD], now, 9) == [first]
    assert await subject.stale(ME, [LAB], now, 9) == await subject.stale(OTHER, [OLD], now, 9) == []
    again = Copy(A, OLD, "/data/new", "9-9", 10, now)
    await subject.keep(ME, again)
    assert await subject.copies(ME, A) == [again]
    assert await subject.stale(ME, [OLD], now, 9) == []

    # A device taken off the list keeps its copy until another has one.
    await subject.save_plan(ME, StoragePlan(1, 0, (host(LAB),)), now)
    assert await subject.spare(ME, [OLD], 9) == []
    assert not await subject.evict(ME, A)
    await subject.keep(ME, copy(A, LAB, clock))
    assert await subject.spare(ME, [OLD, LAB], 9) == [again]
    assert await subject.spare(ME, [LAB], 9) == await subject.spare(OTHER, [OLD], 9) == []
    assert await subject.evict(ME, A)
    # With no device left, only what is back on the server frees the copies.
    await subject.save_plan(ME, StoragePlan(1, 0, ()), now)
    assert await subject.spare(ME, [OLD, LAB], 9) == []
    assert [f.sha256 for f in await subject.wanted(ME, 9)] == [A]
    await subject.restored(ME, A, now)
    assert len(await subject.spare(ME, [OLD, LAB], 9)) == 2
    await subject.forget(OTHER, A, OLD)
    await subject.forget(ME, A, OLD)
    assert [c.device_id for c in await subject.copies(ME, A)] == [LAB]

    # The file is gone everywhere, and a revoked device no longer counts.
    await subject.save_plan(ME, StoragePlan(1, 0, (host(LAB),)), now)
    assert (await subject.use(ME)).waiting_files == 0
    await store.revoke(LAB)
    assert (await subject.file(ME, A)).holders == ()
    await store.remove(A)
    assert [c.device_id for c in await subject.spare(ME, [LAB], 9)] == [LAB]


async def test_the_main_device_comes_first_and_small_files_go_last(store: Store):
    clock, subject = FakeClock(SystemClock().now()), store.subject
    await store.blob(ME, A, 10, clock)
    await store.blob(ME, B, 100, clock)
    hosts = (host(LAB), host(DESK, role="main"), host(OLD))
    await subject.save_plan(ME, StoragePlan(2, 0, hosts), clock.now())
    assert (await subject.plan(ME)).main == DESK
    # One of the two copies belongs to the main device; a second backup does not replace it.
    await subject.keep(ME, copy(A, LAB, clock))
    assert [f.sha256 for f in await subject.short(ME, [OLD], 9)] == [B]
    assert {f.sha256 for f in await subject.short(ME, [DESK], 9)} == {A, B}
    assert not await subject.evict(ME, A) and (await subject.use(ME)).waiting_files == 2
    for sha, device in ((A, DESK), (B, DESK), (B, OLD)):
        await subject.keep(ME, copy(sha, device, clock))
    assert [c.device_id for c in await subject.copies(ME, A)] == [DESK, LAB]
    assert (await subject.use(ME)).waiting_files == 0

    clock.advance(timedelta(days=40))
    now = clock.now()
    over = await subject.surplus(ME, 10, now, 9, small=10)
    assert [f.sha256 for f in over] == [B]
    assert await subject.surplus(ME, 1000, now, 9, small=10) == []
    idle = await subject.surplus(ME, 1000, now, 9, small=10, idle=now - timedelta(days=30))
    assert [f.sha256 for f in idle] == [B]
    assert await subject.absent(ME, [DESK], 10, 9) == []
    assert await subject.evict(ME, A) and await subject.evict(ME, B)
    assert [f.sha256 for f in await subject.absent(ME, [DESK], 10, 9)] == [A]
    assert await subject.absent(ME, [], 10, 9) == await subject.absent(OTHER, [DESK], 10, 9) == []
    # The duty can move to another device.
    await subject.save_plan(
        ME, StoragePlan(2, 0, (host(LAB, role="main"), host(DESK))), clock.now()
    )
    assert (await subject.plan(ME)).main == LAB
