"""Pure WOPI lock decisions. Call under the library owner write lock."""

from datetime import datetime, timedelta
from typing import Literal

from mantle.substrate.library_protocol import OfficeLock

type Action = Literal["LOCK", "GET_LOCK", "REFRESH_LOCK", "UNLOCK"]


class LockConflict(Exception):
    """Expose the held value only through the authenticated X-WOPI-Lock header."""

    def __init__(self, current: OfficeLock | None):
        super().__init__("Office lock conflict")
        self.held = current.value if current else ""


def checked(value: str | None) -> str:
    if (
        not value
        or value != value.strip()
        or len(value) > 1024
        or not value.isascii()
        or not value.isprintable()
    ):
        raise ValueError("Invalid WOPI lock")
    return value


def active(lock: OfficeLock | None, now: datetime) -> OfficeLock | None:
    return lock if lock and lock.until > now else None


def transition(
    lock: OfficeLock | None,
    now: datetime,
    action: Action,
    value: str | None = None,
    *,
    old: str | None = None,
    seconds: int = 1800,
) -> OfficeLock | None:
    current = active(lock, now)
    if old is not None and action != "LOCK":
        raise ValueError("Only LOCK permits replacement")
    if action == "GET_LOCK":
        return current
    if action not in ("LOCK", "REFRESH_LOCK", "UNLOCK"):
        raise ValueError("Unsupported lock operation")
    requested = checked(value)
    if not 60 <= seconds <= 3600:
        raise ValueError("Invalid lock timeout")
    expected = checked(old) if old is not None else requested
    if current:
        if current.value != expected:
            raise LockConflict(current)
    elif action != "LOCK" or old is not None:
        raise LockConflict(None)
    if action == "UNLOCK":
        return None
    return OfficeLock(requested, now + timedelta(seconds=seconds))


def require_write(lock: OfficeLock | None, now: datetime, value: str | None, *, size: int) -> None:
    current = active(lock, now)
    if value is not None:
        checked(value)
    if current is None:
        if size != 0:
            raise LockConflict(None)
    elif current.value != value:
        raise LockConflict(current)
