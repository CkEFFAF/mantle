import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from mantle_protocol import ErrorPayload, ResultPayload

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceUnavailable
from mantle.gateway.relay_keeper import RelayKeeper
from mantle.substrate.paths_fakes import InMemoryPathStore
from mantle.substrate.paths_protocol import PathLink

NOW = datetime(2026, 1, 1, tzinfo=UTC)
OWNER = TenantContext(UUID(int=80))
LINK = PathLink(UUID(int=81), UUID(int=82), UUID(int=83), "ssh", "lab", NOW)
RELAY = (OWNER.user_id, LINK.from_device, UUID(int=90))


async def build(link=LINK):
    clock = FakeClock(NOW)
    links = Mock()
    links.relays.return_value = [RELAY]
    links.online.return_value = None
    links.invoke = AsyncMock(return_value=ResultPayload(ok=True, data={"active": True}))
    locks = [asyncio.Lock()]
    keeper = RelayKeeper(links, clock, lambda: UUID(int=86), locks)
    store = InMemoryPathStore(lambda ctx, d: ctx == OWNER)
    await store.add(OWNER, link)
    return clock, links, keeper, store, locks


async def test_offline_target_is_reopened_and_retried_with_growing_waits():
    clock, links, keeper, store, _ = await build()
    await keeper.tick(store)
    links.invoke.assert_awaited_once_with(
        OWNER.user_id,
        LINK.from_device,
        "relay.open",
        {"link": str(LINK.id), "alias": "lab", "target": str(LINK.to_device)},
        run_id=UUID(int=86),
        timeout_s=15,
    )
    assert keeper.blocked(LINK.id) is None
    for number, wait in enumerate((30, 60, 120, 300, 300), start=1):
        clock.advance(timedelta(seconds=wait - 1))
        await keeper.tick(store)
        assert links.invoke.await_count == number
        clock.advance(timedelta(seconds=1))
        await keeper.tick(store)
        assert links.invoke.await_count == number + 1
        assert keeper.blocked(LINK.id) == "unreachable"


async def test_relay_coming_back_is_retried_at_once():
    _, links, keeper, store, _ = await build()
    await keeper.tick(store)
    links.relays.return_value = []
    await keeper.tick(store)
    assert links.invoke.await_count == 1
    links.relays.return_value = [(OWNER.user_id, LINK.from_device, UUID(int=91))]
    await keeper.tick(store)
    assert links.invoke.await_count == 2


async def test_online_target_is_left_alone_and_a_later_drop_starts_over():
    clock, links, keeper, store, _ = await build()
    await keeper.tick(store)
    links.online.return_value = frozenset({"invoke.v1"})
    clock.advance(timedelta(minutes=10))
    await keeper.tick(store)
    assert links.invoke.await_count == 1
    links.online.return_value = None
    clock.advance(timedelta(minutes=1))
    await keeper.tick(store)
    assert links.invoke.await_count == 2
    clock.advance(timedelta(seconds=30))
    await keeper.tick(store)
    assert links.invoke.await_count == 3


@pytest.mark.parametrize(
    "link",
    [
        replace(LINK, to_device=None),
        replace(LINK, kind="lan"),
        replace(LINK, from_device=UUID(int=99)),
    ],
)
async def test_unregistered_or_foreign_routes_are_never_opened(link):
    _, links, keeper, store, _ = await build(link)
    await keeper.tick(store)
    links.invoke.assert_not_called()


async def test_local_refusal_waits_five_minutes():
    clock, links, keeper, store, _ = await build()
    links.invoke.return_value = ResultPayload(
        ok=False, error=ErrorPayload(code="forbidden", message="no")
    )
    await keeper.tick(store)
    assert keeper.blocked(LINK.id) == "refused"
    clock.advance(timedelta(seconds=299))
    await keeper.tick(store)
    assert links.invoke.await_count == 1
    clock.advance(timedelta(seconds=1))
    await keeper.tick(store)
    assert links.invoke.await_count == 2


async def test_failures_do_not_escape_and_a_busy_link_is_skipped():
    clock, links, keeper, store, locks = await build()
    links.invoke.side_effect = DeviceUnavailable("gone")
    await keeper.tick(store)
    clock.advance(timedelta(seconds=30))
    async with locks[0]:
        await keeper.tick(store)
    assert links.invoke.await_count == 1
    links.invoke.side_effect = RuntimeError
    await keeper.tick(store)
    assert links.invoke.await_count == 2
    store.links = AsyncMock(side_effect=OSError)
    await keeper.tick(store)
