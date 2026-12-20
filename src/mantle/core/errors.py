from enum import StrEnum

from pydantic import BaseModel, JsonValue


class ErrorCode(StrEnum):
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


class ErrorBody(BaseModel):
    code: ErrorCode
    message: str
    details: dict[str, JsonValue]
    request_id: str


class ErrorEnvelope(BaseModel):
    error: ErrorBody


class MantleError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int,
        details: dict[str, JsonValue] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details if details is not None else {}
        self.headers = headers if headers is not None else {}
