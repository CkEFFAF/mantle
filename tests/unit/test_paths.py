from uuid import UUID

import pytest

from mantle.fabric.paths import Edge, best_path


def test_bottleneck_path_depends_on_transfer_size_and_not_just_first_hop() -> None:
    a, b, c, d, e = (UUID(int=i) for i in range(5))
    links = [Edge(a, c, 1, 1), Edge(a, b, 2, 100), Edge(b, c, 2, 100), Edge(c, d, 3, 50)]
    short = best_path(links, a, d)
    assert short and short.nodes == (a, c, d) and short.cost_ms == 4
    long = best_path(reversed(links), d, a, 1_000_000)
    assert long and long.nodes == (d, c, b, a) and long.cost_ms == 167 and long.bandwidth_mbps == 50
    assert best_path(links, e, a) is None
    assert best_path(links, e, e)
    with pytest.raises(ValueError):
        best_path([Edge(a, b, 1, 0)], a, b)
    with pytest.raises(ValueError):
        best_path(links, a, d, -1)


def test_three_hop_topology_loses_the_path_without_revoking_the_target() -> None:
    from mantle.core.clock import SystemClock
    from mantle.gateway.routes.network import _graph
    from mantle.runtime.devices import DeviceView
    from mantle.substrate.paths_protocol import PathLink

    a, b, c, x, y = (UUID(int=i + 1) for i in range(5))
    now = SystemClock().now()
    links = [
        PathLink(x, a, b, "ssh", "bridge", now, "online", now),
        PathLink(y, b, c, "ssh", "gpu", now, "online", now),
    ]
    nodes = {
        a: DeviceView(a, "one", True, frozenset({"relay.v1"})),
        b: DeviceView(b, "two", True, frozenset({"relay.v1", "via." + x.hex})),
        c: DeviceView(c, "three", True, frozenset({"via." + y.hex})),
    }
    assert _graph(nodes, links).devices[-1].path == [a, b, c]
    del nodes[b]
    lost = _graph(nodes, links)
    assert lost.devices[-1].path == [] and lost.links[1].status == "unavailable"


def test_via_claim_without_a_confirmed_probe_is_not_a_trusted_path() -> None:
    from mantle.core.clock import SystemClock
    from mantle.gateway.routes.network import _graph
    from mantle.runtime.devices import DeviceView
    from mantle.substrate.paths_protocol import PathLink

    a, b, x = (UUID(int=i + 1) for i in range(3))
    now = SystemClock().now()
    nodes = {
        a: DeviceView(a, "one", True, frozenset({"relay.v1"})),
        b: DeviceView(b, "two", True, frozenset({"via." + x.hex})),
    }
    assert not _graph(nodes, [PathLink(x, a, b, "ssh", "gpu", now)]).devices[-1].path
    assert (
        not _graph(nodes, [PathLink(x, a, b, "ssh", "gpu", now, "unavailable", now)])
        .devices[-1]
        .path
    )
