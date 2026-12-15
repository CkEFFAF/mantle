import asyncio
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from test_device_links import _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_device_store import registry_db as registry_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.substrate.database import Database
from mantle.substrate.paths import PostgresPathStore
from mantle.substrate.paths_fakes import InMemoryPathStore
from mantle.substrate.paths_protocol import LinkConflict, LinkMissing, PathLink, PathStore

SECOND = UUID(int=7282)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def backend(request: pytest.FixtureRequest) -> Database | None:
    if request.param == "fake":
        return None
    return request.getfixturevalue("registry_db")


@pytest.fixture
async def topology(backend: Database | None, tmp_path: Path) -> PathStore:
    if backend is None:
        return InMemoryPathStore(lambda ctx, d: ctx == OWNER and d in (DEVICE, SECOND))
    db = backend
    await _seed(db, tmp_path / "keys", FakeClock(SystemClock().now()))
    async with db.tenant_transaction(OWNER) as conn:
        await conn.execute(
            """
            INSERT INTO public.devices (
                id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,excluded,
                public_key,cert_serial,cert_expires_at,enrolled_at,last_inventory_at,protocol_version,client_version
            )
            SELECT $1,owner_kind,owner_id,'Other node',labels,projects,inventory,inventory_hash,excluded,
                $2,'7282',cert_expires_at,enrolled_at,last_inventory_at,protocol_version,client_version
            FROM public.devices WHERE id=$3
        """,
            SECOND,
            b"k" * 32,
            DEVICE,
        )
    return PostgresPathStore(db)


async def test_paths_bind_both_endpoints_and_reject_stale_measurements(topology: PathStore) -> None:
    now = SystemClock().now()
    link = PathLink(UUID(int=7200), DEVICE, None, "ssh", "lab", now)
    results = await asyncio.gather(
        topology.add(OWNER, link), topology.add(OWNER, link), return_exceptions=True
    )
    assert link in results and sum(isinstance(r, LinkConflict) for r in results) == 1
    assert await topology.links(OWNER) == [link]
    assert await topology.links(OTHER) == []
    with pytest.raises(LinkMissing):
        await topology.add(OTHER, link)
    with pytest.raises(LinkMissing):
        await topology.probe(OTHER, link.id, None, "pending", now, None)
    with pytest.raises(LinkMissing):
        await topology.probe(OWNER, link.id, UUID(int=800), "online", now, 3)
    assert not await topology.rate(OTHER, link.id, DEVICE, now, 10.0)
    assert not await topology.rate(OWNER, link.id, DEVICE, now, 10.0)
    with pytest.raises(LinkMissing):
        await topology.remove(OTHER, link.id)
    with pytest.raises(LinkConflict):
        await topology.probe(OWNER, link.id, DEVICE, "online", now, 3)
    updated = await topology.probe(OWNER, link.id, None, "unavailable", now, None)
    assert updated.status == "unavailable" and updated.last_probe_at == now
    with pytest.raises(LinkConflict):
        await topology.probe(OWNER, link.id, None, "pending", now - timedelta(seconds=1), 1)
    await topology.remove(OWNER, link.id)
    assert await topology.links(OWNER) == []


async def test_rate_applies_only_to_the_matching_confirmed_probe(topology: PathStore):
    now = SystemClock().now()
    row = await topology.add(OWNER, PathLink(UUID(int=7272), DEVICE, SECOND, "ssh", "compute", now))
    assert not await topology.rate(OWNER, row.id, SECOND, now, 33)
    confirmed = await topology.probe(OWNER, row.id, SECOND, "online", now, 4.25)
    assert not await topology.rate(OTHER, row.id, SECOND, now, 33)
    assert not await topology.rate(OWNER, row.id, DEVICE, now, 33)
    assert await topology.rate(OWNER, row.id, SECOND, now, 33)
    (latest,) = await topology.links(OWNER)
    assert (
        latest.rtt_ms == confirmed.rtt_ms
        and latest.last_probe_at == now
        and latest.bandwidth_mbps == 33
    )
    later = now + timedelta(seconds=5)
    updated = await topology.probe(OWNER, row.id, SECOND, "online", later, 5.5, 50)
    assert not await topology.rate(OWNER, row.id, SECOND, now, 33)
    assert await topology.links(OWNER) == [updated]
