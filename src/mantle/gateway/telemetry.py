import json
import logging
import re
import traceback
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


# Field names that match the sensitive pattern but never carry credentials.
_BENIGN_FIELDS = frozenset(
    {"status_code", "error_code", "http_code", "exit_code", "code_path", "token_count", "tokens"}
)
_FIELD_NAME = re.compile(r"[\w-]+")
_MAX_FRAMES = 30


def _redact_field(match: re.Match[str]) -> str:
    name = _FIELD_NAME.search(match["key"])
    if name is not None and name.group().lower().replace("-", "_") in _BENIGN_FIELDS:
        # Keep only this field's own value; the rest of the line is checked again.
        value = match.group()[len(match["key"]) :]
        parts = re.split(r"(\s+)", value, maxsplit=1)
        head, separator, tail = (parts + ["", ""])[:3]
        return f"{match['key']}{head}{separator}{_SENSITIVE_FIELD.sub(_redact_field, tail)}"
    return f"{match['key']}[REDACTED]"


def _redact(message: str) -> str:
    return _CREDENTIAL.sub("[REDACTED]", _SENSITIVE_FIELD.sub(_redact_field, message))


class RequestLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _redact(record.getMessage())
        record.args = ()
        # Exception values and exception chains can contain unlabelled credentials, so only
        # the exception type and the code locations of the traceback are kept.
        record.exc_type = None
        record.stack = None
        if record.exc_info and record.exc_info[0] is not None:
            record.msg += f" ({record.exc_info[0].__name__})"
            record.exc_type = record.exc_info[0].__name__
            frames = traceback.extract_tb(record.exc_info[2])[-_MAX_FRAMES:]
            record.stack = [f"{frame.filename}:{frame.lineno} {frame.name}" for frame in frames]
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
                **(
                    {"exc_type": record.__dict__["exc_type"], "stack": record.__dict__["stack"]}
                    if record.__dict__.get("exc_type")
                    else {}
                ),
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

    def observe_pool(self, databases: DatabaseProvider) -> None:
        """Read pool sizes when metrics are scraped, so idle periods are reported correctly."""

        def in_use() -> float:
            size, idle = databases.pool_sizes()
            return size - idle

        self.pool.labels("idle").set_function(lambda: databases.pool_sizes()[1])
        self.pool.labels("in_use").set_function(in_use)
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
    def __init__(self, app: ASGIApp, metrics: Metrics) -> None:
        self.app = app
        self.metrics = metrics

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
    try:
        server, thread = start_http_server(
            address.port, addr=address.hostname, registry=metrics.registry
        )
    except OSError:
        raise RuntimeError(f"Cannot listen for metrics on {bind}") from None
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
