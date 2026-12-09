from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from uuid import UUID

import pytest
from pydantic import SecretBytes, SecretStr

from mantle.auth.fakes import RecordingMailer
from mantle.auth.login import LoginBurstLimiter, LoginInput, LoginRejected, LoginService
from mantle.auth.passwords import PasswordHasher
from mantle.auth.sessions import SessionService
from mantle.auth.slider import SliderService, TracePoint, VisualProof
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import KeyRing
from mantle.core.settings import PasswordKdfSettings
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryLoginStore
from mantle.substrate.auth_protocol import UserRecord
from mantle.substrate.events_fakes import InMemoryEventLog

_PASSWORD = "morning synthetic cedar lake 73"
_WRONG = "synthetic alternate password"
_ADDRESS = "192.0.2.19"
_BINDING = b"b" * 32


@dataclass(frozen=True)
class Fixture:
    login: LoginService
    session: SessionService
    slider: SliderService
    clock: FakeClock
    users: InMemoryAuthStore
    store: InMemoryLoginStore
    admin: InMemoryInstanceAdmin
    mailer: RecordingMailer
    account: UserRecord

    async def proof(self) -> VisualProof:
        challenge = await self.slider.issue(_BINDING, _ADDRESS)
        x = self.users.challenges[challenge.id][0].gap_x
        return VisualProof(
            challenge.id,
            x,
            tuple(
                TracePoint(x + offset, elapsed)
                for offset, elapsed in zip(
                    (-50, -46, -38, -28, -19, -12, -4, 0),
                    (0, 61, 123, 201, 247, 301, 410, 510),
                    strict=True,
                )
            ),
        )


@pytest.fixture
async def identity() -> Fixture:
    clock = FakeClock(datetime(2026, 12, 9, tzinfo=UTC))
    ids = UUID7Source(clock)
    keys = KeyRing(SecretBytes(b"k" * 32), {})
    passwords = PasswordHasher(
        keys, PasswordKdfSettings(time_cost=1, memory_cost_kib=8), denied_prefixes=frozenset()
    )
    hashed = await passwords.hash_new(_PASSWORD, username="member", email="member@example.test")
    user = UserRecord(UUID(int=170), "member", "member@example.test", hashed, "active", clock.now())
    users = InMemoryAuthStore()
    await users.create_user(user)
    admin = InMemoryInstanceAdmin(clock)
    store = InMemoryLoginStore(users, InMemoryEventLog(clock))
    slider = SliderService(users, clock, ids, keys)
    mailer = RecordingMailer()
    return Fixture(
        LoginService(
            store, passwords, slider, clock, ids, keys, LoginBurstLimiter(), mailer=mailer
        ),
        SessionService(store, admin, clock),
        slider,
        clock,
        users,
        store,
        admin,
        mailer,
        user,
    )


async def test_wrong_credentials_have_equal_errors_and_slider_thresholds(identity: Fixture) -> None:
    for index in range(4):
        errors = []
        for login in ("member", "absent"):
            with pytest.raises(MantleError) as denied:
                await identity.login.login(
                    LoginInput(login, SecretStr(_WRONG)), _BINDING, _ADDRESS, None
                )
            errors.append(
                (
                    denied.value.code,
                    denied.value.status_code,
                    denied.value.message,
                    denied.value.details,
                )
            )
        assert errors[0] == errors[1]
        assert errors[0][0] is (
            ErrorCode.UNAUTHENTICATED if index < 3 else ErrorCode.SLIDER_REQUIRED
        )

    with pytest.raises(MantleError) as wrong_alias:
        await identity.login.login(
            LoginInput(identity.account.email, SecretStr(_WRONG)), _BINDING, _ADDRESS, None
        )
    assert wrong_alias.value.code is ErrorCode.UNAUTHENTICATED
    with pytest.raises(MantleError) as correct_alias:
        await identity.login.login(
            LoginInput(identity.account.email, SecretStr(_PASSWORD)), _BINDING, _ADDRESS, None
        )
    assert correct_alias.value.code is ErrorCode.SLIDER_REQUIRED
    signed_in = await identity.login.login(
        LoginInput(identity.account.email, SecretStr(_PASSWORD), await identity.proof()),
        _BINDING,
        _ADDRESS,
        None,
    )
    assert signed_in.session.user_id == identity.account.id
    account = await identity.users.user_by_login("member")
    assert account is not None and account.failed_logins == 0


async def test_correct_password_reveals_inactive_status_and_lock_with_valid_proof(
    identity: Fixture,
) -> None:
    await identity.users.update_user(identity.account.id, {"status": "pending_approval"})
    with pytest.raises(MantleError) as inactive:
        await identity.login.login(
            LoginInput("member", SecretStr(_PASSWORD)), _BINDING, _ADDRESS, None
        )
    assert inactive.value.code is ErrorCode.FORBIDDEN
    assert inactive.value.details == {"status": "pending_approval"}

    await identity.users.update_user(identity.account.id, {"status": "active"})
    window = identity.login._window(identity.clock.now(), ip_address(_ADDRESS), "member")
    for _ in range(9):
        await identity.store.fail_login(
            window, identity.account, identity.clock.now(), ip=ip_address(_ADDRESS), user_agent=None
        )
    with pytest.raises(LoginRejected) as locked:
        await identity.login.login(
            LoginInput("member", SecretStr(_WRONG), await identity.proof()),
            _BINDING,
            _ADDRESS,
            None,
        )
    assert locked.value.code is ErrorCode.UNAUTHENTICATED and locked.value.notice is not None
    await identity.login.deliver(locked.value.notice)
    assert len(identity.mailer.messages) == 1
    identity.clock.advance(timedelta(seconds=20))
    with pytest.raises(MantleError) as known_lock:
        await identity.login.login(
            LoginInput("member", SecretStr(_PASSWORD), await identity.proof()),
            _BINDING,
            _ADDRESS,
            None,
        )
    assert known_lock.value.code is ErrorCode.LOCKED
    assert known_lock.value.headers["Retry-After"] == "880"
    identity.clock.advance(timedelta(minutes=15))
    unlocked = await identity.login.login(
        LoginInput("member", SecretStr(_PASSWORD)), _BINDING, _ADDRESS, None
    )
    assert unlocked.session.active_at(identity.clock.now())


async def test_source_throttle_shares_ipv6_prefix_and_preserves_retry_after(
    identity: Fixture,
) -> None:
    ip = ip_address("2001:db8:4242:7::1")
    window = identity.login._window(identity.clock.now(), ip, "unrelated")
    for _ in range(50):
        await identity.store.fail_login(window, None, identity.clock.now(), ip=ip, user_agent=None)
    with pytest.raises(MantleError) as blocked:
        await identity.login.login(
            LoginInput("member", SecretStr(_PASSWORD)), _BINDING, "2001:db8:4242:7::2", None
        )
    assert blocked.value.code is ErrorCode.RATE_LIMITED
    assert blocked.value.headers["Retry-After"] == "900"
    with pytest.raises(MantleError) as no_address:
        await identity.login.login(LoginInput("member", SecretStr(_PASSWORD)), _BINDING, None, None)
    assert no_address.value.code is ErrorCode.SERVICE_UNAVAILABLE


def test_in_process_throttle_recovers_after_refill() -> None:
    limiter = LoginBurstLimiter()
    now = datetime(2026, 12, 9, tzinfo=UTC)
    for _ in range(50):
        assert limiter.retry_after("source", now) is None
    assert limiter.retry_after("source", now) == 1
    assert limiter.retry_after("different source", now) is None
    assert limiter.retry_after("source", now + timedelta(seconds=1)) is None


async def test_pending_mfa_session_allows_only_setup_paths_and_expires(identity: Fixture) -> None:
    input_ = LoginInput("member", SecretStr(_PASSWORD))
    await identity.users.update_user(identity.account.id, {"mfa_enabled": True})
    pending = await identity.login.login(input_, _BINDING, _ADDRESS, None)
    assert pending.session.mfa_pending
    now = identity.clock.now()
    with pytest.raises(MantleError) as protected:
        await identity.session.authenticate(
            pending.session_token, None, method="GET", path="/v1/me", now=now
        )
    assert protected.value.code is ErrorCode.MFA_REQUIRED
    assert await identity.session.authenticate(
        pending.session_token, pending.csrf_token, method="POST", path="/v1/auth/mfa", now=now
    )
    assert await identity.session.authenticate(
        pending.session_token, None, method="GET", path="/v1/auth/session", now=now
    )
    with pytest.raises(MantleError) as missing_csrf:
        await identity.session.authenticate(
            pending.session_token, None, method="POST", path="/v1/auth/logout", now=now
        )
    assert missing_csrf.value.code is ErrorCode.FORBIDDEN
    assert (
        await identity.session.authenticate(
            pending.session_token,
            None,
            method="GET",
            path="/v1/auth/session",
            now=now + timedelta(minutes=5),
        )
        is None
    )


async def test_mandatory_mfa_gates_unenrolled_users_after_login(identity: Fixture) -> None:
    policy = await identity.admin.registration_policy()
    await identity.admin.update_settings(policy.settings_version, {"mfa_required": "all"})
    result = await identity.login.login(
        LoginInput("member", SecretStr(_PASSWORD)), _BINDING, _ADDRESS, None
    )
    assert not result.session.mfa_pending
    now = identity.clock.now()
    assert await identity.session.authenticate(
        result.session_token, result.csrf_token, method="POST", path="/v1/me/totp/confirm", now=now
    )
    with pytest.raises(MantleError) as denied:
        await identity.session.authenticate(
            result.session_token, None, method="GET", path="/v1/me/totp-other", now=now
        )
    assert denied.value.code is ErrorCode.MFA_REQUIRED
