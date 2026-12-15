import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from mantle_protocol import ResultPayload

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import RoutedDevice, TransferRate, _via
from mantle.gateway.path_sampling import PathSampler
from mantle.substrate.paths_fakes import InMemoryPathStore
from mantle.substrate.paths_protocol import PathLink

NOW = datetime(2026, 1, 1, tzinfo=UTC)
OWNER = TenantContext(UUID(int=80))
LINK = PathLink(UUID(int=81), UUID(int=82), UUID(int=83), "ssh", "lab", NOW)
SESSION = RoutedDevice(OWNER.user_id, LINK.to_device, UUID(int=84), LINK.id, False, None)


async def build():
    clock = FakeClock(NOW)
    links = Mock()
    links.rates.return_value = []
    links.connection.return_value = UUID(int=998)
    links.routed.return_value = [SESSION]
    links.online.return_value = frozenset({"invoke.v1", "relay.v1"})
    links.invoke = AsyncMock(return_value=ResultPayload(ok=True, data={"active": True}))
    links.route_rtt = AsyncMock(return_value=7.25)
    sampler = PathSampler(links, clock, lambda: UUID(int=86), [asyncio.Lock()])
    store = InMemoryPathStore(lambda ctx, d: ctx == OWNER)
    await store.add(OWNER, LINK)
    return clock, links, sampler, store


async def test_only_existing_links_are_checked_at_idle_and_active_intervals():
    clock, links, sampler, store = await build()
    await sampler.tick(store)
    (row,) = await store.links(OWNER)
    assert row.rtt_ms == 7.25 and row.status == "online" and row.bandwidth_mbps is None
    links.invoke.assert_awaited_once_with(
        OWNER.user_id,
        LINK.from_device,
        "relay.probe",
        {"link": str(LINK.id), "alias": "lab", "target": str(LINK.to_device)},
        run_id=UUID(int=86),
        timeout_s=5,
    )
    clock.advance(timedelta(seconds=299))
    await sampler.tick(store)
    assert links.invoke.await_count == 1
    clock.advance(timedelta(seconds=1))
    await sampler.tick(store)
    assert links.invoke.await_count == 2
    links.routed.return_value = [replace(SESSION, busy=True, mbps=62.5)]
    clock.advance(timedelta(seconds=59))
    await sampler.tick(store)
    assert links.invoke.await_count == 2
    clock.advance(timedelta(seconds=1))
    await sampler.tick(store)
    (row,) = await store.links(OWNER)
    assert row.bandwidth_mbps == 62.5 and links.invoke.await_count == 3
    links.routed.return_value = []
    await sampler.tick(store)
    assert not sampler._checked


@pytest.mark.parametrize("field", ["owner", "link", "target"])
async def test_inconsistent_route_cannot_trigger_an_invocation(field):
    clock, links, sampler, store = await build()
    links.routed.return_value = [replace(SESSION, **{field: UUID(int=92)})]
    await sampler.tick(store)
    links.invoke.assert_not_called()
    assert await store.links(OWNER) == [LINK]


async def test_no_measurement_if_relay_inactive_or_target_did_not_answer():
    clock, links, sampler, store = await build()
    links.invoke.return_value = ResultPayload(ok=True, data={"active": False})
    await sampler.tick(store)
    links.route_rtt.assert_not_called()
    (row,) = await store.links(OWNER)
    assert row.status == "unavailable" and row.rtt_ms is None
    clock.advance(timedelta(minutes=5))
    links.invoke.return_value = ResultPayload(ok=True, data={"active": True})
    links.route_rtt.side_effect = TimeoutError
    await sampler.tick(store)
    (row,) = await store.links(OWNER)
    assert row.status == "unavailable" and row.rtt_ms is None


def test_ambiguous_via_tags_never_select_a_device():
    tag = "via." + LINK.id.hex
    assert _via(frozenset([tag])) == LINK.id
    assert _via(frozenset([tag, "via." + UUID(int=94).hex])) is None
    assert _via(frozenset(["via." + "z" * 32])) is None


async def test_rate_survives_disconnect_without_overwriting_the_next_probe():
    clock, links, sampler, store = await build()
    await sampler.tick(store)
    links.routed.return_value = []
    sample = TransferRate(SESSION.owner, LINK.id, SESSION.target, NOW, 14.3)
    links.rates.return_value = [sample]
    await sampler.tick(store)
    links.collected.assert_called_once_with(sample)
    (row,) = await store.links(OWNER)
    assert row.bandwidth_mbps == 14.3 and row.rtt_ms == 7.25 and row.last_probe_at == NOW
    await store.probe(OWNER, LINK.id, SESSION.target, "online", NOW + timedelta(seconds=1), 8, 90.0)
    await sampler.tick(store)
    (row,) = await store.links(OWNER)
    assert row.bandwidth_mbps == 90.0 and row.rtt_ms == 8


async def test_transient_read_failure_does_not_consume_the_sampling_interval():
    clock, links, sampler, store = await build()
    old = store.links
    store.links = AsyncMock(side_effect=OSError)
    await sampler.tick(store)
    links.invoke.assert_not_called()
    store.links = old
    await sampler.tick(store)
    assert links.invoke.await_count == 1


def test_current_graph_requires_both_ends_to_match_the_last_probe():
    from mantle.gateway.routes.network import _graph
    from mantle.runtime.devices import DeviceView

    edge = replace(LINK, status="online", last_probe_at=NOW)
    views = {
        LINK.from_device: DeviceView(LINK.from_device, "relay", True, frozenset({"relay.v1"})),
        LINK.to_device: DeviceView(
            LINK.to_device, "target", True, frozenset({"via." + LINK.id.hex})
        ),
    }
    assert _graph(views, [edge], {LINK.id}).devices[-1].path == [LINK.from_device, LINK.to_device]
    assert _graph(views, [edge], set()).devices[-1].path == []
    views[LINK.to_device] = replace(
        views[LINK.to_device], features=frozenset({"via." + LINK.id.hex, "via." + UUID(int=91).hex})
    )
    assert _graph(views, [edge], {LINK.id}).devices[-1].path == []


def test_confirmation_bound_to_each_connection_and_coalescing(monkeypatch):
    from mantle.fabric.links import DeviceLinks

    clock = FakeClock(NOW)
    links = DeviceLinks(Mock(), clock, lambda: UUID(int=892))

    def session(device, via):
        return Mock(
            link=Mock(connection_id=device),
            identity=Mock(owner_id=OWNER.user_id, expires_at=NOW + timedelta(days=1)),
            features=via,
            mbps=None,
            confirmed=None,
        )

    src = UUID(int=851)
    links._active[LINK.from_device] = session(src, {"relay.v1"})
    links._active[SESSION.target] = session(SESSION.connection, {"via." + LINK.id.hex})
    assert links.confirm(SESSION, LINK.from_device, src, NOW)
    args = OWNER.user_id, LINK.from_device, SESSION.target, LINK.id, NOW
    assert links.confirmed(*args)
    ticks = iter([1.0, 1.25, 2.0, 2.25])
    monkeypatch.setattr("mantle.fabric.links.perf_counter", lambda: next(ticks))
    links.transfer_meter(SESSION.owner, SESSION.target)(24576)
    (first,) = links.rates()
    assert first.mbps == pytest.approx(0.786432)
    links.transfer_meter(SESSION.owner, SESSION.target)(49152)
    links.collected(first)
    (second,) = links.rates()
    assert second.mbps > first.mbps
    links._active[LINK.from_device] = session(UUID(int=852), {"relay.v1"})
    assert not links.confirmed(*args)
    assert not links.confirm(SESSION, LINK.from_device, src, NOW)
    links._active[LINK.to_device] = session(UUID(int=854), {"via." + LINK.id.hex})
    assert not links.confirm(SESSION, LINK.from_device, UUID(int=852), NOW)
    links.collected(second)
    assert not links.rates()
