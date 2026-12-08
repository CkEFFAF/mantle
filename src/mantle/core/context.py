"""Per-request values that logging and error handling read without passing them around."""

from contextvars import ContextVar

request_id: ContextVar[str | None] = ContextVar("mantle_request_id", default=None)
