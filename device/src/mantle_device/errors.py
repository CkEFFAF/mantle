class DeviceError(RuntimeError):
    """A client error suitable for display without credentials or request data."""


class OperationError(Exception):
    """A refusal whose message is safe to show; code is a protocol error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AlreadyRunning(DeviceError):
    """Another process on this machine holds the connection."""
