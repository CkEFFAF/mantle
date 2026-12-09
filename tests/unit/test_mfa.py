from base64 import b32decode
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from pydantic import SecretBytes

from mantle.auth.credential_cipher import CredentialCipher
from mantle.auth.mfa import MfaService
from mantle.auth.second_factor import totp_code
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import KeyRing
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryMfaStore
from mantle.substrate.auth_protocol import TOTP_INTERVAL, SessionRecord, UserRecord
from mantle.substrate.events_fakes import InMemoryEventLog

_NOW = datetime(2026, 12, 9, tzinfo=UTC)
_OWNER = UserRecord(UUID(int=1_100_001), "user_mfa", "mfa@example.test", "fixture", "active", _NOW)


async def _service(
    *, enabled: bool = False
) -> tuple[MfaService, InMemoryAuthStore, FakeClock, SessionRecord]:
    clock = FakeClock(_NOW)
    keys = KeyRing(SecretBytes(b"t" * 32), {})
    auth = InMemoryAuthStore()
    await auth.create_user(replace(_OWNER, mfa_enabled=enabled))
    session = SessionRecord(
        UUID(int=1_100_002),
        _OWNER.id,
        b"t" * 32,
        b"c" * 32,
        _NOW,
        _NOW,
        _NOW + timedelta(minutes=5),
        _NOW + timedelta(hours=3),
        step_up_at=None if enabled else _NOW,
        mfa_pending=enabled,
    )
    await auth.create_session(session)
    events = InMemoryEventLog(clock)
    store = InMemoryMfaStore(auth, InMemoryInstanceAdmin(clock), events)
    return (
        MfaService(auth, store, CredentialCipher(keys), keys, clock, UUID7Source(clock)),
        auth,
        clock,
        session,
    )


async def test_enrollment_returns_a_valid_uri_and_stores_only_encrypted_seed_and_hashed_codes() -> (
    None
):
    service, auth, clock, original = await _service()
    enrollment = await service.begin_totp(original)
    parsed = urlsplit(enrollment.otpauth_uri)
    assert parsed.scheme == "otpauth" and parsed.netloc == "totp"
    params = parse_qs(parsed.query)
    assert params["secret"] == [enrollment.secret]
    assert params["issuer"] == ["Mantle"] and params["period"] == ["30"]
    seed = b32decode(enrollment.secret)
    pending = (await auth.credentials(_OWNER.id, "totp"))[0]
    assert pending.confirmed_at is None and pending.secret != seed
    assert len(seed) == 20 and enrollment.secret not in repr(enrollment)
    step = int(clock.now().timestamp()) // TOTP_INTERVAL
    with pytest.raises(MantleError) as wrong:
        invalid = "111111" if totp_code(seed, step) != "111111" else "222222"
        await service.confirm_totp(original, invalid, "192.0.2.16")
    assert wrong.value.code is ErrorCode.VALIDATION_FAILED
    confirmed = await service.confirm_totp(original, totp_code(seed, step), "192.0.2.16")
    new = confirmed.session.record
    assert new.absolute_expires_at == original.absolute_expires_at
    assert new.token_hash == sha256(confirmed.session.token.encode()).digest()
    assert len(set(confirmed.recovery_codes)) == 10
    stored = await auth.credentials(_OWNER.id, "recovery_code")
    assert len(stored) == 10
    assert all(
        code.replace("-", "").encode() != row.secret
        for row in stored
        for code in confirmed.recovery_codes
    )


async def test_mfa_quota_applies_across_pending_sessions() -> None:
    service, auth, _, pending = await _service(enabled=True)
    other = replace(pending, id=UUID(int=1_100_003), token_hash=b"r" * 32)
    await auth.create_session(other)
    for _ in range(5):
        with pytest.raises(MantleError) as rejected:
            await service.complete_login(pending, "123456", "192.0.2.41")
        assert rejected.value.code is ErrorCode.UNAUTHENTICATED
    with pytest.raises(MantleError) as limited:
        await service.complete_login(other, "123456", "192.0.2.42")
    assert limited.value.code is ErrorCode.RATE_LIMITED
    assert limited.value.headers["Retry-After"] == "300"
