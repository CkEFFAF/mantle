"""Device storage contract across the in-memory and PostgreSQL implementations."""

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import asyncpg
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding

from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca, load_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.devices_fakes import InMemoryDeviceRegistry
from mantle.substrate.devices_protocol import (
    CapabilityAd,
    DeviceLink,
    DeviceLinkStore,
    EnrollmentCandidate,
    EnrollmentHints,
    EnrollmentToken,
    InventoryUpdate,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog

OWNER = TenantContext(UUID(int=1301))
OTHER = TenantContext(UUID(int=1302))
DEVICE = UUID(int=1320)


@dataclass(slots=True)
class Stores:
    devices: PostgresDeviceRegistry | InMemoryDeviceRegistry
    events: EventLog
    clock: FakeClock
    candidate: Callable[[EnrollmentToken], EnrollmentCandidate]
    database: Database | None = None

    async def issue(self, number: int) -> tuple[EnrollmentToken, bytes]:
        token = EnrollmentToken(
            UUID(int=number),
            OWNER.user_id,
            EnrollmentHints("Studio", ("desk",), (UUID(int=1340),)),
            self.clock.now() + timedelta(minutes=15),
        )
        digest = sha256(f"synthetic-device-fixture-{number}".encode()).digest()
        await self.devices.create_enrollment(OWNER, token, digest, self.clock.now())
        return token, digest


@pytest.fixture
async def registry_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    owners = [OWNER.user_id, OTHER.user_id]
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for tenant, suffix in ((OWNER, "owner"), (OTHER, "other")):
            conn.execute(
                """
                INSERT INTO auth.users (id, username, email, password_hash, status, created_at)
                VALUES (%s, %s, %s, 'fixture-only', 'active', CURRENT_TIMESTAMP)
                """,
                (tenant.user_id, f"b03_{suffix}", f"b03-{suffix}@example.test"),
            )
    db = await Database.open(migrated_database.app, min_size=1, max_size=4)
    try:
        yield db
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.comments WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM auth.users WHERE id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM auth.rate_buckets WHERE key = ANY(%s::text[])",
                ([f"device:invite:{owner}" for owner in owners],),
            )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest, tmp_path: Path) -> Stores:
    clock = FakeClock(SystemClock().now())
    init_device_ca(tmp_path, clock)
    authority = load_device_ca(tmp_path, clock)
    key = Ed25519PrivateKey.generate()
    csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, None)

    def build(token: EnrollmentToken) -> EnrollmentCandidate:
        issued = authority.issue(
            DEVICE,
            token.owner_id,
            key.public_key().public_bytes_raw(),
            csr.public_bytes(Encoding.PEM),
        )
        return EnrollmentCandidate(
            issued, {"os": {"family": "linux"}}, b"h" * 32, ("network",), 4, "0.1.0"
        )

    if request.param == "postgres":
        db = request.getfixturevalue("registry_db")
        events = PostgresEventLog(db, clock)
        return Stores(PostgresDeviceRegistry(db, events), events, clock, build, db)
    memory_events = InMemoryEventLog(clock)
    fake = InMemoryDeviceRegistry(memory_events, active_users={OWNER.user_id, OTHER.user_id})
    return Stores(fake, memory_events, clock, build)


async def test_only_one_concurrent_enrollment_commits_for_a_token(stores: Stores) -> None:
    token, digest = await stores.issue(1310)
    now = stores.clock.now()
    outcomes = await asyncio.gather(
        *(stores.devices.enroll(digest, now, stores.candidate) for _ in range(6))
    )
    (winner,) = [outcome for outcome in outcomes if outcome is not None]
    assert winner.device.id == DEVICE
    assert winner.device.owner_id == OWNER.user_id and winner.device.status == "offline"
    assert winner.device.name == token.hints.name and winner.device.projects == token.hints.projects
    assert winner.device.excluded == ("network",)
    assert await stores.devices.identity(DEVICE) == winner.device.identity()
    assert await stores.devices.get(OWNER, DEVICE) == winner.device
    assert await stores.devices.list_devices(OWNER, before=DEVICE) == []
    assert await stores.devices.list_devices(OWNER, limit=1) == [winner.device]
    assert await stores.devices.get(OTHER, DEVICE) is None
    assert await stores.devices.list_devices(OTHER) == []
    assert await stores.events.list(OTHER) == []
    audit = await stores.events.list(OWNER)
    assert [event.type for event in audit] == ["device.enrollment_token.created", "device.enrolled"]
    assert audit[1].payload == {"device_id": str(DEVICE), "user_id": str(OWNER.user_id)}
    assert digest.hex() not in str(audit)


async def test_expiry_bad_certificate_and_foreign_issuance(stores: Stores) -> None:
    token, digest = await stores.issue(1311)
    now = stores.clock.now()
    with pytest.raises(ValueError, match="current account"):
        await stores.devices.create_enrollment(OTHER, token, b"x" * 32, now)
    assert await stores.devices.enroll(digest, token.expires_at, stores.candidate) is None
    assert await stores.devices.enroll(b"?" * 32, now, stores.candidate) is None

    def foreign_certificate(claim: EnrollmentToken) -> EnrollmentCandidate:
        return stores.candidate(replace(claim, owner_id=OTHER.user_id))

    with pytest.raises(ValueError, match="match the enrollment"):
        await stores.devices.enroll(digest, now, foreign_certificate)
    assert await stores.devices.get(OWNER, DEVICE) is None
    assert await stores.devices.enroll(digest, now, stores.candidate) is not None


async def test_capability_queries_preserve_owner_and_replace_one_snapshot(stores: Stores) -> None:
    _, digest = await stores.issue(1312)
    now = stores.clock.now()
    assert await stores.devices.enroll(digest, now, stores.candidate) is not None
    one = CapabilityAd("compute.job", 1, {"gpu": "fixture"}, {}, "ok", now)
    two = CapabilityAd("files.read", 1, {}, {"mode": "ask"}, "ok", now)
    assert await stores.devices.replace_ads(OWNER, DEVICE, [two, one])
    assert await stores.devices.list_ads(OWNER, DEVICE) == [one, two]
    assert await stores.devices.list_ads(OTHER, DEVICE) == []
    assert not await stores.devices.replace_ads(OTHER, DEVICE, [two])
    with pytest.raises(ValueError, match="only once"):
        await stores.devices.replace_ads(OWNER, DEVICE, [one, one])
    assert await stores.devices.list_ads(OWNER, DEVICE) == [one, two]
    assert await stores.devices.replace_ads(OWNER, DEVICE, [])
    assert await stores.devices.list_ads(OWNER, DEVICE) == []

    if (db := stores.database) is not None:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with db.tenant_transaction(OTHER) as conn:
                await conn.execute(
                    """
                    INSERT INTO public.capability_ads
                        (device_id, owner_kind, owner_id, capability, version, attributes,
                         policy, health, updated_at)
                    VALUES ($1, 'user', $2, 'compute.job', 1, '{}', '{}', 'ok', $3)
                    """,
                    DEVICE,
                    OTHER.user_id,
                    now,
                )
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with db.tenant_transaction(OWNER) as conn:
                await conn.fetchval("SELECT token_hash FROM public.device_enrollment_tokens")


async def test_claim_rolls_back_with_outer_transaction(stores: Stores) -> None:
    _, digest = await stores.issue(1313)
    now = stores.clock.now()
    db = stores.database
    if db is None:
        assert isinstance(stores.events, InMemoryEventLog)
        context = stores.events._unit_of_work(None)
    else:
        context = db.unscoped_unit_of_work()
    with pytest.raises(RuntimeError, match="abort fixture"):
        async with context as work:
            assert await stores.devices.enroll(digest, now, stores.candidate, work=work) is not None
            if db is not None:
                async with db.unscoped_transaction(work) as conn:
                    assert await conn.fetchval("SELECT count(*) FROM public.devices") == 0
                    assert (
                        await conn.fetchval(
                            "SELECT count(*) FROM public.events WHERE owner_id = $1", OWNER.user_id
                        )
                        == 0
                    )
            raise RuntimeError("abort fixture")
    assert await stores.devices.get(OWNER, DEVICE) is None
    assert await stores.devices.enroll(digest, now, stores.candidate) is not None


async def test_replacement_fences_old_connection_and_revocation_is_tenant_scoped(
    stores: Stores,
) -> None:
    _, digest = await stores.issue(1314)
    now = stores.clock.now()
    enrolled = await stores.devices.enroll(digest, now, stores.candidate)
    assert enrolled is not None
    current = enrolled.device.identity().registration
    service: DeviceLinkStore = stores.devices
    first = DeviceLink(DEVICE, UUID(int=1351), current.serial)
    second = DeviceLink(DEVICE, UUID(int=1352), current.serial)
    assert not await service.change_link(replace(first, serial="other"), "attach", now)
    assert await service.change_link(first, "attach", now)
    assert await service.change_link(second, "attach", now)
    assert not await service.current_link(first)
    assert not await service.change_link(first, "detach", now)
    assert await service.change_link(second, "touch", now)
    assert not await stores.devices.revoke(OTHER, DEVICE, now)
    assert await stores.devices.revoke(OWNER, DEVICE, now)
    assert not await stores.devices.revoke(OWNER, DEVICE, now)
    assert not await service.current_link(second)
    assert not await service.change_link(second, "attach", now)
    device = await stores.devices.get(OWNER, DEVICE)
    assert device is not None and device.status == "offline" and device.revoked_at == now
    events = await stores.events.list(OWNER)
    assert [event.type for event in events][-3:] == [
        "device.online",
        "device.offline",
        "device.revoked",
    ]


async def test_inventory_and_device_events_follow_the_current_owner_and_link(
    stores: Stores,
) -> None:
    _, digest = await stores.issue(1315)
    now = stores.clock.now()
    enrolled = await stores.devices.enroll(digest, now, stores.candidate)
    assert enrolled is not None
    link = DeviceLink(DEVICE, UUID(int=1360), enrolled.device.cert_serial)
    assert await stores.devices.change_link(link, "attach", now)
    assert not await stores.devices.update_inventory(
        replace(link, connection_id=UUID(int=1361)), now, lambda _: pytest.fail("stale writer")
    )
    update = InventoryUpdate(
        {"system": {"family": "linux"}},
        b"y" * 32,
        (),
        (CapabilityAd("files.read", 1, {}, {"mode": "ask"}, "ok", now),),
    )
    assert await stores.devices.update_inventory(link, now, lambda _: update)
    later = now + timedelta(seconds=1)
    assert await stores.devices.update_inventory(link, later, lambda _: update)
    assert await stores.devices.update_device(OTHER, DEVICE, name="wrong owner", labels=()) is None
    assert await stores.devices.list_device_events(OTHER, DEVICE) == []
    renamed = await stores.devices.update_device(OWNER, DEVICE, name="Renamed", labels=())
    assert renamed is not None and renamed.name == "Renamed" and renamed.labels == ()
    assert renamed.last_inventory_at == later
    events = await stores.devices.list_device_events(OWNER, DEVICE)
    assert [event.type for event in events] == [
        "device.enrolled",
        "device.online",
        "device.inventory_changed",
        "device.updated",
    ]
    assert await stores.devices.list_device_events(OWNER, DEVICE, after=events[1].id, limit=1) == [
        events[2]
    ]


@pytest.mark.parametrize("condition", ["race", "revoked", "removed"])
async def test_relay_tokens_cannot_rebind_or_orphan_a_device(
    stores: Stores, tmp_path: Path, condition: str
) -> None:
    from mantle.substrate.devices_protocol import EnrollmentRelay, RelayUnavailable
    from mantle.substrate.paths import PostgresPathStore
    from mantle.substrate.paths_protocol import PathLink

    now = stores.clock.now()
    _, first = await stores.issue(1380)
    store = stores.devices
    assert await store.enroll(first, now, stores.candidate)
    if stores.database:
        paths = PostgresPathStore(stores.database)
    else:
        assert isinstance(store, InMemoryDeviceRegistry)
        paths = store.paths
    link = PathLink(UUID(int=1381), DEVICE, None, "ssh", "lab", now)
    await paths.add(OWNER, link)
    hints = EnrollmentHints(relay=EnrollmentRelay(DEVICE, link.id))
    token = EnrollmentToken(UUID(int=1382), OWNER.user_id, hints, now + timedelta(minutes=15))
    with pytest.raises(RelayUnavailable):
        await store.create_enrollment(OTHER, replace(token, owner_id=OTHER.user_id), b"c" * 32, now)
    with pytest.raises(RelayUnavailable):
        await store.create_enrollment(
            OWNER,
            replace(token, hints=EnrollmentHints(relay=EnrollmentRelay(UUID(int=1385), link.id))),
            b"e" * 32,
            now,
        )
    await store.create_enrollment(OWNER, token, b"a" * 32, now)
    await store.create_enrollment(OWNER, replace(token, id=UUID(int=1383)), b"b" * 32, now)
    authority = load_device_ca(tmp_path, stores.clock)

    def candidate(claim: EnrollmentToken) -> EnrollmentCandidate:
        assert claim.hints.relay == hints.relay
        key = Ed25519PrivateKey.generate()
        csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, None)
        issued = authority.issue(
            UUID(int=claim.id.int + 100),
            OWNER.user_id,
            key.public_key().public_bytes_raw(),
            csr.public_bytes(Encoding.PEM),
        )
        return EnrollmentCandidate(issued, {}, b"v" * 32, (), 4, "0.1.0")

    if condition != "race":
        if condition == "removed":
            await paths.remove(OWNER, link.id)
        else:
            assert await store.revoke(OWNER, DEVICE, now)
        with pytest.raises(RelayUnavailable):
            await store.enroll(b"a" * 32, now, candidate)
        assert len(await store.list_devices(OWNER)) == 1
        return

    db = stores.database
    if db:
        context = db.unscoped_unit_of_work()
    else:
        assert isinstance(stores.events, InMemoryEventLog)
        context = stores.events._unit_of_work(None)
    with pytest.raises(RuntimeError, match="rollback"):
        async with context as unit:
            assert await store.enroll(b"a" * 32, now, candidate, work=unit)
            raise RuntimeError("rollback")
    assert (await paths.links(OWNER))[0].to_device is None

    async def redeem(digest: bytes):
        try:
            enrolled = await store.enroll(digest, now, candidate)
        except RelayUnavailable:
            return None
        assert enrolled
        return enrolled.device.id

    results = await asyncio.gather(redeem(b"a" * 32), redeem(b"b" * 32))
    (winner,) = [item for item in results if item is not None]
    assert (await paths.links(OWNER))[0].to_device == winner
    assert len(await store.list_devices(OWNER)) == 2
    with pytest.raises(RelayUnavailable):
        await store.create_enrollment(OWNER, replace(token, id=UUID(int=1384)), b"d" * 32, now)
