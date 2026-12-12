"""Exercise WOPI authentication with fake keys, synthetic IDs and a controlled clock."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import SecretBytes

from mantle.core.fakes import FakeClock
from mantle.core.secrets import KeyRing
from mantle.files.office_access import Access, InvalidAccess, issue, verify

KEYS = KeyRing(SecretBytes(bytes(range(32))), {})
NEXT = SecretBytes(bytes(reversed(range(32))))
NOW = datetime(2026, 1, 1, tzinfo=UTC)
USER, FILE, SESSION, LAUNCH = [UUID(int=i + 1) for i in range(4)]


@pytest.mark.parametrize("allow", [False, True])
def test_scope_and_expiry(allow):
    clock = FakeClock(NOW)
    claims = Access(USER, FILE, SESSION, LAUNCH, allow)
    result = issue(KEYS, clock, claims)
    token = result.access_token.get_secret_value()
    assert result.access_token_ttl == int((NOW + timedelta(minutes=30)).timestamp() * 1000)
    assert token not in repr(result)
    assert verify(KEYS, clock, token, FILE, write=allow) == claims
    if not allow:
        with pytest.raises(InvalidAccess):
            verify(KEYS, clock, token, FILE, write=True)
    with pytest.raises(InvalidAccess):
        verify(KEYS, clock, token, UUID(int=8), write=False)
    clock.advance(timedelta(minutes=30))
    with pytest.raises(InvalidAccess):
        verify(KEYS, clock, token, FILE, write=False)


def test_rotation_and_encoding():
    clock = FakeClock(NOW)
    claims = Access(USER, FILE, SESSION, LAUNCH, True)
    raw = issue(KEYS, clock, claims).access_token.get_secret_value()
    assert verify(KeyRing(NEXT, {"v1": KEYS.active}), clock, raw, FILE, write=False) == claims
    with pytest.raises(InvalidAccess):
        verify(KeyRing(NEXT, {}), clock, raw, FILE, write=False)
    damaged = [raw[:i] + ("B" if raw[i] == "A" else "A") + raw[i + 1 :] for i in range(len(raw))]
    for other in ["", "异常", "A" * 193, raw + "=", raw[:-1], *damaged]:
        with pytest.raises(InvalidAccess) as caught:
            verify(KEYS, clock, other, FILE, write=False)
        assert raw not in str(caught.value)
