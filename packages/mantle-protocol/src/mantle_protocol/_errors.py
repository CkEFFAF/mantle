from enum import IntEnum, StrEnum
from typing import Final

VERSION: Final = 4


class CloseCode(IntEnum):
    INVALID_FRAME = 4400
    INVALID_IDENTITY = 4401
    UNSUPPORTED_VERSION = 4406
    HEARTBEAT_TIMEOUT = 4408
    CONNECTION_REPLACED = 4409
    RECONNECT_RATE_LIMITED = 4429


class ProtocolError(ValueError):
    """A protocol violation with the WebSocket close code for the caller."""

    def __init__(self, close_code: CloseCode, message: str) -> None:
        super().__init__(message)
        self.close_code = close_code


class ErrorCode(StrEnum):
    """Shared wire values for device and HTTP error envelopes."""

    UNAUTHENTICATED = "unauthenticated"
    MFA_REQUIRED = "mfa_required"
    STEP_UP_REQUIRED = "step_up_required"
    SLIDER_REQUIRED = "slider_required"
    SLIDER_FAILED = "slider_failed"
    FORBIDDEN = "forbidden"
    SCOPE_FORBIDDEN = "scope_forbidden"
    APPROVAL_REQUIRED = "approval_required"
    NOT_FOUND = "not_found"
    VERSION_CONFLICT = "version_conflict"
    STATE_CONFLICT = "state_conflict"
    ALREADY_EXISTS = "already_exists"
    VALIDATION_FAILED = "validation_failed"
    IDEMPOTENCY_MISMATCH = "idempotency_mismatch"
    IDEMPOTENCY_IN_PROGRESS = "idempotency_in_progress"
    QUOTA_EXCEEDED = "quota_exceeded"
    RANGE_NOT_SATISFIABLE = "range_not_satisfiable"
    RATE_LIMITED = "rate_limited"
    USAGE_LIMIT_REACHED = "usage_limit_reached"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    DEVICE_UNAVAILABLE = "device_unavailable"
    LOCKED = "locked"
    LOCKED_ACTION = "locked_action"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    HTTP_ERROR = "http_error"
    SERVICE_UNAVAILABLE = "service_unavailable"
    INTERNAL_ERROR = "internal_error"
