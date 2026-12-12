"""WOPI locking and expiry using a controlled clock."""

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mantle.files.office_locks import LockConflict, active, require_write, transition

NOW = datetime(2026, 1, 1, tzinfo=UTC)
LABEL = 'opaque { "id": "A-1" }'
HELD = transition(None, NOW, "LOCK", LABEL)


def test_refresh_replace_unlock_and_get():
    assert transition(None, NOW, "GET_LOCK") is None
    assert HELD.until == NOW + timedelta(minutes=30)
    assert LABEL not in repr(HELD)
    again = NOW + timedelta(minutes=3)
    refreshed = transition(HELD, again, "LOCK", LABEL)
    assert transition(HELD, again, "REFRESH_LOCK", LABEL) == refreshed
    assert transition(HELD, again, "GET_LOCK") == HELD
    assert active(HELD, HELD.until) is None
    assert active(refreshed, HELD.until)
    new = transition(refreshed, HELD.until, "LOCK", "B", old=LABEL)
    assert new.value == "B"
    assert transition(new, HELD.until, "UNLOCK", "B") is None


@pytest.mark.parametrize("op", ["UNLOCK", "REFRESH_LOCK", "LOCK"])
def test_mismatch_returns_exact_opaque_header_without_logging(op):
    with pytest.raises(LockConflict) as conflict:
        transition(HELD, NOW, op, "B")
    assert conflict.value.held == LABEL and LABEL not in repr(conflict.value)
    with pytest.raises(LockConflict) as expired:
        transition(HELD, HELD.until, op, "B", old=LABEL if op == "LOCK" else None)
    assert expired.value.held == ""


def test_write_checks_the_existing_file_and_the_current_lock():
    require_write(HELD, NOW, LABEL, size=1024)
    require_write(HELD, HELD.until, None, size=0)
    for lock, supplied, size in ((HELD, "x", 0), (HELD, None, 15), (None, None, 1)):
        with pytest.raises(LockConflict):
            require_write(lock, NOW, supplied, size=size)


@pytest.mark.parametrize(
    "value", ["", None, " ", "edge ", "a" * 1025, "中文", "invalid\r\n", "bad\0"]
)
def test_values_must_fit_a_single_header(value):
    with pytest.raises(ValueError):
        transition(None, NOW, "LOCK", value)
    assert transition(None, NOW, "LOCK", "b" * 1024)


@settings(derandomize=True, max_examples=200)
@given(st.integers(60, 3600), st.integers(0, 3601), st.booleans())
def test_changes_and_expiration_are_fenced(seconds, elapsed, matching):
    held = transition(None, NOW, "LOCK", LABEL, seconds=seconds)
    later = NOW + timedelta(seconds=elapsed)
    other = LABEL if matching else "other"
    if elapsed < seconds and matching:
        assert transition(held, later, "LOCK", "second", old=other).value == "second"
        require_write(held, later, other, size=8192)
    else:
        with pytest.raises(LockConflict):
            transition(held, later, "LOCK", "second", old=other)
        with pytest.raises(LockConflict):
            require_write(held, later, other, size=8192)
