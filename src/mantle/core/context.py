"""Per-request values that logging and error handling read without passing them around."""

from contextvars import ContextVar

request_id: ContextVar[str | None] = ContextVar("mantle_request_id", default=None)
user_id: ContextVar[str | None] = ContextVar("mantle_user_id", default=None)
device_id: ContextVar[str | None] = ContextVar("mantle_device_id", default=None)
