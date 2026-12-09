from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from pydantic import SecretBytes
from webauthn import base64url_to_bytes

from mantle.auth.passkeys import PasskeyService, RelyingParty
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import KeyRing
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryMfaStore
from mantle.substrate.events_fakes import InMemoryEventLog


@pytest.mark.parametrize(
    ("url", "party"),
    [
        (None, None),
        ("http://127.0.0.1:8000", None),
        ("http://localhost:8000", RelyingParty("localhost", "http://localhost:8000")),
        (
            "https://Mantle.Example.test:443",
            RelyingParty("mantle.example.test", "https://mantle.example.test"),
        ),
        ("http://mantle.example.test", None),
    ],
)
def test_passkey_relying_party_requires_a_configured_browser_origin(
    url: str | None, party: RelyingParty | None
) -> None:
    assert RelyingParty.from_public_url(url) == party


async def test_login_options_store_only_a_browser_bound_challenge_digest_and_limit_sources() -> (
    None
):
    clock = FakeClock(datetime(2026, 12, 9, tzinfo=UTC))
    keys = KeyRing(SecretBytes(b"s" * 32), {})
    auth = InMemoryAuthStore()
    store = InMemoryMfaStore(auth, InMemoryInstanceAdmin(clock), InMemoryEventLog(clock))
    ids = UUID7Source(clock)
    service = PasskeyService(
        auth,
        store,
        RelyingParty("mantle.example.test", "https://mantle.example.test"),
        keys,
        clock,
        ids,
    )
    binding = b"b" * 32
    source = "2001:db8:a13::5"
    unavailable = PasskeyService(auth, store, None, keys, clock, ids)
    with pytest.raises(MantleError) as no_origin:
        await unavailable.login_options(binding, source)
    assert no_origin.value.code is ErrorCode.SERVICE_UNAVAILABLE
    with pytest.raises(MantleError) as no_source:
        await service.login_options(binding, None)
    assert no_source.value.code is ErrorCode.SERVICE_UNAVAILABLE

    first = await service.login_options(binding, source)
    raw = first.public_key["challenge"]
    assert isinstance(raw, str)
    challenge = auth.passkey_challenges[first.challenge_id]
    assert challenge.challenge_hash == sha256(base64url_to_bytes(raw)).digest()
    assert challenge.expires_at == clock.now() + timedelta(minutes=2)
    assert challenge.binding_hash == binding
    assert raw not in repr(first)
    for _ in range(49):
        await service.login_options(binding, source)
    with pytest.raises(MantleError) as limited:
        await service.login_options(binding, "2001:db8:a13::6")
    assert limited.value.code is ErrorCode.RATE_LIMITED
    assert limited.value.headers["Retry-After"] == "900"
    clock.advance(timedelta(minutes=15))
    renewed = await service.login_options(binding, source)
    assert list(auth.passkey_challenges) == [renewed.challenge_id]
