from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import SecretBytes, SecretStr

from mantle.auth.credential_cipher import CredentialCipher
from mantle.auth.passwords import PasswordHasher
from mantle.auth.second_factor import SecondFactors
from mantle.auth.step_up import StepUpService
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import KeyRing
from mantle.core.settings import PasswordKdfSettings
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryMfaStore
from mantle.substrate.auth_protocol import SessionRecord, UserRecord
from mantle.substrate.events_fakes import InMemoryEventLog


async def test_step_up_limits_are_shared_between_sessions_and_client_sources() -> None:
    now = datetime(2026, 12, 9, tzinfo=UTC)
    clock = FakeClock(now)
    keys = KeyRing(SecretBytes(b"s" * 32), {})
    passwords = PasswordHasher(keys, PasswordKdfSettings(time_cost=1, memory_cost_kib=8))
    password = "synthetic cherry orchard sign"
    hashed = await passwords.hash_new(password, username="stepup_user", email="step@example.test")
    owner = UserRecord(
        UUID(int=1_130_001), "stepup_user", "step@example.test", hashed, "active", now
    )
    auth = InMemoryAuthStore()
    await auth.create_user(owner)
    primary = SessionRecord(
        UUID(int=1_130_002),
        owner.id,
        b"p" * 32,
        b"c" * 32,
        now,
        now,
        now + timedelta(hours=2),
        now + timedelta(hours=8),
    )
    secondary = replace(primary, id=UUID(int=1_130_003), token_hash=b"q" * 32)
    await auth.create_session(primary)
    await auth.create_session(secondary)
    store = InMemoryMfaStore(auth, InMemoryInstanceAdmin(clock), InMemoryEventLog(clock))
    service = StepUpService(
        auth,
        store,
        passwords,
        SecondFactors(auth, CredentialCipher(keys), keys),
        keys,
        clock,
        UUID7Source(clock),
    )

    with pytest.raises(MantleError) as missing_source:
        await service.confirm(primary, SecretStr(password), None, None)
    assert missing_source.value.code is ErrorCode.SERVICE_UNAVAILABLE

    for _ in range(5):
        with pytest.raises(MantleError) as wrong:
            await service.confirm(
                primary, SecretStr("synthetic wrong password"), None, "192.0.2.21"
            )
        assert wrong.value.code is ErrorCode.UNAUTHENTICATED

    with pytest.raises(MantleError) as limited:
        await service.confirm(secondary, SecretStr(password), None, "192.0.2.22")
    assert limited.value.code is ErrorCode.RATE_LIMITED
    assert limited.value.headers["Retry-After"] == "300"
    assert set(row.id for row in await auth.list_sessions(owner.id, now)) == {
        primary.id,
        secondary.id,
    }

    clock.advance(timedelta(minutes=5))
    renewed = await service.confirm(secondary, SecretStr(password), None, "192.0.2.22")
    assert renewed.record.step_up_at == clock.now()
    assert renewed.record.absolute_expires_at == secondary.absolute_expires_at
    assert set(row.id for row in await auth.list_sessions(owner.id, clock.now())) == {
        primary.id,
        renewed.record.id,
    }
