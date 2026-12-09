from http.client import HTTPConnection, HTTPSConnection
from ipaddress import ip_address
from math import ceil
from time import perf_counter
from urllib.parse import urlsplit

ENDPOINTS = ("/v1/health", "/v1/openapi.json")


def loopback_connection(base_url: str) -> HTTPConnection:
    url = urlsplit(base_url)
    host = url.hostname
    if (
        url.scheme not in {"http", "https"}
        or not host
        or url.path not in {"", "/"}
        or url.username is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("Base URL must be a loopback HTTP(S) origin")
    if host != "localhost":
        try:
            is_loopback = ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
        if not is_loopback:
            raise ValueError("Base URL must be a loopback HTTP(S) origin")
    connection_type = HTTPSConnection if url.scheme == "https" else HTTPConnection
    return connection_type(host, url.port, timeout=5)


def p95(samples: list[float]) -> float:
    if not samples:
        raise ValueError("Sample count must be positive")
    return sorted(samples)[ceil(len(samples) * 0.95) - 1]


def measure_reads(base_url: str, samples: int) -> dict[str, float]:
    """Return nearest rank p95 timings in milliseconds using one HTTP connection."""
    if samples < 1:
        raise ValueError("Sample count must be positive")
    connection = loopback_connection(base_url)
    try:
        timings = {}
        for path in ENDPOINTS:
            _get(connection, path)
            timings[path] = p95([_get(connection, path) for _ in range(samples)])
        return timings
    finally:
        connection.close()


def _get(connection: HTTPConnection, path: str) -> float:
    start = perf_counter()
    connection.request("GET", path, headers={"Accept": "application/json"})
    with connection.getresponse() as response:
        response.read()
        if response.status != 200:
            raise ValueError(f"GET {path} returned HTTP {response.status}")
    return (perf_counter() - start) * 1_000
