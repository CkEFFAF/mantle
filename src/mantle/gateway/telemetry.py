import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from time import perf_counter
from urllib.parse import urlsplit

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, start_http_server
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mantle.core import context

from .readiness import DatabaseProvider

_SENSITIVE_FIELD = re.compile(
    r"(?i)(?P<key>(?<![\w-])(?:[\w-]+[_-])?"
    r"(?:password|token|secret|cookie|authorization|otp|code|credential|pepper|api_key|data_key)"
    r"(?:[_-][\w-]+)?(?![\w-])['\"]?\s*[:=]\s*)"
    r"(?:\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|[^\r\n]+)"
)
_CREDENTIAL = re.compile(r"(?i)\b(?:mtl_pat_[a-z0-9_-]+|Bearer\s+[a-z0-9_.~+/=-]+)")
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


def _redact(message: str) -> str:
    return _CREDENTIAL.sub("[REDACTED]", _SENSITIVE_FIELD.sub(r"\g<key>[REDACTED]", message))


class RequestLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _redact(record.getMessage())
        record.args = ()
        # Exception values and exception chains can contain unlabelled credentials.
        if record.exc_info and record.exc_info[0] is not None:
            record.msg += f" ({record.exc_info[0].__name__})"
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        record.request_id = context.request_id.get()
        record.user_id = context.user_id.get()
        record.device_id = context.device_id.get()
        return True


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "msg": record.getMessage(),
                "request_id": record.__dict__.get("request_id"),
                "user_id": record.__dict__.get("user_id"),
                "device_id": record.__dict__.get("device_id"),
            },
            ensure_ascii=False,
        )


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "mantle_http_requests_total",
            "Completed HTTP requests",
            ("route", "method", "status"),
            registry=self.registry,
        )
        self.latency = Histogram(
            "mantle_http_request_seconds",
            "HTTP request duration in seconds",
            ("route", "method"),
            registry=self.registry,
        )
        self.pool = Gauge(
            "mantle_database_pool_connections",
            "Application pool connection counts",
            ("state",),
            registry=self.registry,
        )
        for state in ("idle", "in_use"):
            self.pool.labels(state).set(0)
        self.logins = Counter(
            "mantle_auth_logins_total",
            "Login attempts by outcome",
            ("result",),
            registry=self.registry,
        )
        for result in ("success", "failure"):
            self.logins.labels(result).inc(0)
        self.lockouts = Counter(
            "mantle_auth_lockouts_total", "Account lockouts", registry=self.registry
        )


class MetricsMiddleware:
    def __init__(self, app: ASGIApp, metrics: Metrics, databases: DatabaseProvider) -> None:
        self.app = app
        self.metrics = metrics
        self.databases = databases

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = perf_counter()
        status = 500

        async def send_observed(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_observed)
        finally:
            route = getattr(scope.get("route"), "path", "<unmatched>")
            method = scope["method"] if scope["method"] in _METHODS else "OTHER"
            self.metrics.requests.labels(route, method, str(status)).inc()
            self.metrics.latency.labels(route, method).observe(perf_counter() - started)
            size, idle = self.databases.pool_sizes()
            self.metrics.pool.labels("idle").set(idle)
            self.metrics.pool.labels("in_use").set(size - idle)


@contextmanager
def serve_metrics(bind: str, metrics: Metrics) -> Iterator[None]:
    if not bind:
        yield
        return
    address = urlsplit(f"//{bind}")
    if (
        not address.hostname
        or not address.port
        or address.path
        or address.username
        or address.query
        or address.fragment
    ):
        raise ValueError("MANTLE_METRICS_BIND must use host:port syntax")
    server, thread = start_http_server(
        address.port, addr=address.hostname, registry=metrics.registry
    )
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
