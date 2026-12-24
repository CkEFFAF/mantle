"""The owner's run limits (0116): both stores, the ranges, and the Settings endpoint."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace

import pytest
from test_background_http import Site
from test_background_http import site as site
from test_device_store import OTHER, OWNER
from test_device_store import registry_db as registry_db

from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.run_limits import PostgresRunLimitStore
from mantle.substrate.run_limits_fakes import InMemoryRunLimitStore
from mantle.substrate.run_limits_protocol import (
    RANGES,
    RunLimits,
    RunLimitsConflict,
    RunLimitsInvalid,
    RunLimitStore,
)

NOW = SystemClock().now()
URL = "/v1/run-limits"


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> RunLimitStore:
    if request.param == "fake":
        return InMemoryRunLimitStore()
    return PostgresRunLimitStore(request.getfixturevalue("empty"))


@pytest.fixture
async def empty(registry_db: Database) -> AsyncIterator[Database]:
    await _clear(registry_db)
    yield registry_db
    await _clear(registry_db)


async def _clear(db: Database) -> None:
    for ctx in (OWNER, OTHER):
        async with db.tenant_transaction(ctx) as conn:
            await conn.execute("DELETE FROM public.run_limits WHERE owner_id=$1", ctx.user_id)


async def test_each_owner_has_their_own_and_a_stale_page_cannot_save(store: RunLimitStore) -> None:
    assert await store.get(OWNER) == RunLimits()
    chosen = await store.save(OWNER, RunLimits(steps=500, wakes=100), NOW)
    assert chosen == RunLimits(steps=500, wakes=100, version=1) == await store.get(OWNER)
    assert await store.get(OTHER) == RunLimits()

    later = await store.save(OWNER, replace(chosen, steps=RANGES["steps"].default), NOW)
    assert later == RunLimits(wakes=100, version=2)
    for stale in (RunLimits(), chosen):
        with pytest.raises(RunLimitsConflict):
            await store.save(OWNER, stale, NOW)
    with pytest.raises(RunLimitsConflict):
        await store.save(OTHER, replace(later, steps=20), NOW)
    assert await store.get(OWNER) == later


async def test_the_whole_range_can_be_saved_and_nothing_beyond(store: RunLimitStore) -> None:
    current = RunLimits()
    for end in ("least", "most"):
        values = {name: getattr(span, end) for name, span in RANGES.items()}
        current = await store.save(OWNER, RunLimits(**values, version=current.version), NOW)
    for name, span in RANGES.items():
        for value in (span.least - 1, span.most + 1):
            with pytest.raises(RunLimitsInvalid):
                RunLimits(**{name: value})


async def test_of_two_saves_at_once_one_wins(store: RunLimitStore) -> None:
    async def save(ctx: TenantContext, steps: int) -> bool:
        try:
            await store.save(ctx, RunLimits(steps=steps), NOW)
        except RunLimitsConflict:
            return False
        return True

    assert sorted(await asyncio.gather(*(save(OWNER, 100 + n) for n in range(2)))) == [False, True]


@pytest.mark.integration
async def test_settings_show_the_ranges_and_save(site: Site) -> None:
    await _clear(site.db)
    assert (await site.nobody.get(URL)).status_code == 401
    first = (await site.owner.get(URL)).json()
    assert first["version"] == 0
    assert first["limits"]["steps"] == {
        "value": 10_000, "default": 10_000, "least": 10, "most": 100_000,
    }  # fmt: skip
    body = {"version": 0, "values": {"steps": 50_000}}
    assert (await site.owner.put(URL, json=body)).status_code == 403  # No CSRF token.
    saved = await site.owner.put(URL, json=body, headers=site.mine)
    assert saved.status_code == 200 and saved.json()["limits"]["steps"]["value"] == 50_000
    assert (await site.guest.get(URL)).json()["version"] == 0
    assert (await site.owner.put(URL, json=body, headers=site.mine)).status_code == 409
    for values in ({"steps": 9}, {"steps": 100_001}, {"steps": "50"}, {"steps": True}, {"x": 1}):
        reply = await site.owner.put(URL, json={"version": 1, "values": values}, headers=site.mine)
        assert reply.status_code == 422, values
    back = await site.owner.put(URL, json={"version": 1, "values": {}}, headers=site.mine)
    assert back.json()["limits"]["steps"]["value"] == 10_000
    await _clear(site.db)
