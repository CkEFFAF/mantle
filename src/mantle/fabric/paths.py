"""Plan a path by round trip delay and bottleneck throughput (m11)."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from heapq import heappop, heappush
from math import inf, isfinite
from uuid import UUID

SERVER = UUID(int=0)


@dataclass(frozen=True, slots=True)
class Edge:
    source: UUID
    target: UUID
    rtt_ms: float
    mbps: float


@dataclass(frozen=True, slots=True)
class Route:
    nodes: tuple[UUID, ...]
    latency_ms: float
    bandwidth_mbps: float
    cost_ms: float


def best_path(edges: Iterable[Edge], source: UUID, target: UUID, size: int = 0) -> Route | None:
    """Keep different bottlenecks at a node: the cheapest prefix needn't win."""
    if size < 0:
        raise ValueError("invalid size")
    if source == target:
        return Route((source,), 0, 0, 0)
    graph: dict[UUID, list[Edge]] = defaultdict(list)
    for edge in edges:
        if (
            not isfinite(edge.rtt_ms)
            or not isfinite(edge.mbps)
            or edge.rtt_ms < 0
            or edge.mbps <= 0
        ):
            raise ValueError("invalid path measurements")
        graph[edge.source].append(edge)
        graph[edge.target].append(Edge(edge.target, edge.source, edge.rtt_ms, edge.mbps))
    queue: list[tuple[float, float, tuple[UUID, ...], float]] = [(0.0, 0.0, (source,), inf)]
    seen: dict[UUID, list[tuple[float, float]]] = defaultdict(list)
    while queue:
        cost, delay, path, bandwidth = heappop(queue)
        node = path[-1]
        if node == target:
            return Route(path, delay, bandwidth, cost)
        if any(d <= delay and b >= bandwidth for d, b in seen[node]):
            continue
        seen[node].append((delay, bandwidth))
        for hop in graph[node]:
            if hop.target in path:
                continue
            latency = delay + hop.rtt_ms
            rate = min(bandwidth, hop.mbps)
            heappush(
                queue, (latency + size * 8 / (rate * 1000), latency, (*path, hop.target), rate)
            )
    return None
