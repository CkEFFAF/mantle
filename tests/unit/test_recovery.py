from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hmac import digest
from uuid import UUID

import pytest
from pydantic import SecretBytes, SecretStr

from mantle.auth.credential_cipher import CredentialCipher
from mantle.auth.fakes import RecordingMailer
from mantle.auth.passwords import PasswordHasher
from mantle.auth.principal import _issue_principal
from mantle.auth.recovery import RecoveryService
from mantle.auth.second_factor import SecondFactors, totp_code
from mantle.auth.sessions import new_secret
from mantle.auth.slider import SliderService, TracePoint, VisualProof
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.principal import PrincipalKind
from mantle.core.secrets import KeyRing
from mantle.core.settings import PasswordKdfSettings
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryRecoveryStore
from mantle.substrate.auth_protocol import TOTP_INTERVAL, CredentialRecord, RecoveryLink, UserRecord
from mantle.substrate.events_fakes import InMemoryEventLog

_KEYS = KeyRing(SecretBytes(b"u" * 32), {})
_NOW = datetime(2026, 12, 9, tzinfo=UTC)
_USER = UserRecord(UUID(int=1_000_001), "reader", "reader@example.test", "fixture", "active", _NOW)
_ADDRESS = "192.0.2.91"
_BINDING = b"b" * 32


@dataclass(frozen=True)
class Fixture:
    auth: InMemoryAuthStore
    clock: FakeClock
    slider: SliderService
    store: InMemoryRecoveryStore
    service: RecoveryService
    mailer: RecordingMailer | None

    async def proof(self) -> VisualProof:
        challenge = await self.slider.issue(_BINDING, _ADDRESS)
        x = self.auth.challenges[challenge.id][0].gap_x
        offsets = (-50, -46, -38, -28, -19, -12, -4, 0)
        timings = (0, 61, 123, 201, 247, 301, 410, 510)
        return VisualProof(
            challenge.id,
            x,
            tuple(
                TracePoint(x + offset, elapsed)
                for offset, elapsed in zip(offsets, timings, strict=True)
            ),
        )


async def _fixture(*, smtp: bool) -> Fixture:
    clock = FakeClock(_NOW)
    ids = UUID7Source(clock)
    auth = InMemoryAuthStore()
    await auth.create_user(_USER)
    store = InMemoryRecoveryStore(auth, InMemoryEventLog(clock))
    slider = SliderService(auth, clock, ids, _KEYS)
    passwords = PasswordHasher(
        _KEYS, PasswordKdfSettings(time_cost=1, memory_cost_kib=8), denied_prefixes=frozenset()
    )
    mailer = RecordingMailer() if smtp else None
    service = RecoveryService(
        auth,
        store,
        passwords,
        SecondFactors(auth, CredentialCipher(_KEYS), _KEYS),
        slider,
        clock,
        ids,
        _KEYS,
        mailer=mailer,
        public_url="https://mantle.example.test",
    )
    return Fixture(auth, clock, slider, store, service, mailer)


async def test_public_request_requires_challenge_and_throttles_addresses() -> None:
    fixture = await _fixture(smtp=True)
    with pytest.raises(MantleError) as missing:
        await fixture.service.prepare_reset(_USER.email, None, _BINDING, _ADDRESS)
    assert missing.value.code is ErrorCode.SLIDER_REQUIRED
    for address in (_USER.email, "absent@example.test", _USER.email, _USER.email):
        normalized = await fixture.service.prepare_reset(
            address, await fixture.proof(), _BINDING, _ADDRESS
        )
        await fixture.service.deliver_reset(normalized)
    assert fixture.mailer is not None
    assert len(fixture.mailer.messages) == 3
    assert all(message.recipient == _USER.email for message in fixture.mailer.messages)
    with pytest.raises(MantleError) as limited:
        await fixture.service.prepare_reset(_USER.email, await fixture.proof(), _BINDING, _ADDRESS)
    assert limited.value.code is ErrorCode.RATE_LIMITED
    assert limited.value.headers["Retry-After"] == "3600"


async def test_without_smtp_issues_no_public_token_and_rejects_email_change() -> None:
    fixture = await _fixture(smtp=False)
    email = await fixture.service.prepare_reset(
        _USER.email, await fixture.proof(), _BINDING, _ADDRESS
    )
    await fixture.service.deliver_reset(email)
    assert fixture.auth.one_time == {}
    principal = _issue_principal(
        kind=PrincipalKind.SESSION,
        user_id=_USER.id,
        session_id=UUID(int=1_000_002),
        step_up_at=_NOW,
    )
    with pytest.raises(MantleError) as unconfigured:
        await fixture.service.begin_email_change(principal, "next@example.test")
    assert unconfigured.value.code is ErrorCode.SERVICE_UNAVAILABLE


async def test_bad_new_password_leaves_token_usable_until_it_expires() -> None:
    fixture = await _fixture(smtp=False)
    raw, token_hash = new_secret()
    assert await fixture.store.issue_reset(
        _USER, RecoveryLink(UUID(int=1_000_003), token_hash, _NOW)
    )
    token = SecretStr(raw)
    with pytest.raises(MantleError) as policy:
        await fixture.service.reset_password(token, SecretStr("short"), None, _ADDRESS)
    assert policy.value.code is ErrorCode.VALIDATION_FAILED
    assert await fixture.store.reset_account(token_hash, _NOW) == _USER
    fixture.clock.advance(timedelta(minutes=30))
    with pytest.raises(MantleError) as expired:
        await fixture.service.reset_password(
            token, SecretStr("new synthetic autumn phrase"), None, _ADDRESS
        )
    assert expired.value.code is ErrorCode.NOT_FOUND


async def test_second_factors_verify_only_confirmed_keys_and_usable_codes() -> None:
    auth = InMemoryAuthStore()
    cipher = CredentialCipher(_KEYS)
    factors = SecondFactors(auth, cipher, _KEYS)
    totp_id = UUID(int=1_000_004)
    step = int(_NOW.timestamp()) // TOTP_INTERVAL
    seed = b"12345678901234567890"
    assert totp_code(seed, 1) == "287082"
    sealed = cipher.encrypt(totp_id, seed)
    credential = CredentialRecord(
        totp_id,
        _USER.id,
        "totp",
        _NOW,
        secret=sealed.ciphertext,
        key_version=sealed.key_id,
        confirmed_at=_NOW,
    )
    await auth.add_credential(credential)
    code = totp_code(seed, step)
    verified = await factors.verify(_USER.id, code, _NOW)
    assert verified is not None and verified.step == step
    updates = verified.updates(credential, _NOW)
    assert updates is not None
    await auth.update_credential(totp_id, updates)
    assert await factors.verify(_USER.id, code, _NOW) is None
    assert await factors.verify(_USER.id, totp_code(seed, step + 2), _NOW) is None

    raw = "ABCDE23456"
    recovery_id = UUID(int=1_000_005)
    await auth.add_credential(
        CredentialRecord(
            recovery_id,
            _USER.id,
            "recovery_code",
            _NOW,
            secret=digest(_KEYS.active.get_secret_value(), raw.encode(), "sha256"),
            key_version=_KEYS.active_id,
        )
    )
    recovered = await factors.verify(_USER.id, "abcde-23456", _NOW)
    assert recovered is not None and recovered.verified.id == recovery_id
    assert await auth.use_credential_once(_USER.id, recovery_id, _NOW)
    assert await factors.verify(_USER.id, raw, _NOW) is None
