from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretBytes, SecretStr

from mantle.auth.fakes import RecordingMailer
from mantle.auth.login import LoginBurstLimiter, LoginInput, LoginRejected, LoginService
from mantle.auth.passwords import PasswordHasher
from mantle.auth.sessions import SessionService, new_secret
from mantle.auth.slider import SliderService, TracePoint, VisualProof
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import KeyRing
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.gateway.routes.login import login_service
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryLoginStore
from mantle.substrate.auth_protocol import LOGIN_LOCK_AFTER, LoginThrottle, UserRecord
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
        SessionService(store, admin, keys),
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


async def test_inactive_status_and_lockout_notification(identity: Fixture) -> None:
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
    for index in range(50):
        distinct = replace(window, identifier_key=f"{window.identifier_key}:{index}")
        await identity.store.fail_login(
            distinct, None, identity.clock.now(), ip=ip, user_agent=None
        )
    with pytest.raises(MantleError) as blocked:
        await identity.login.login(
            LoginInput("member", SecretStr(_PASSWORD)), _BINDING, "2001:db8:4242:7::2", None
        )
    assert blocked.value.code is ErrorCode.RATE_LIMITED
    assert blocked.value.headers["Retry-After"] == "900"
    with pytest.raises(MantleError) as no_address:
        await identity.login.login(LoginInput("member", SecretStr(_PASSWORD)), _BINDING, None, None)
    assert no_address.value.code is ErrorCode.SERVICE_UNAVAILABLE


async def test_locked_account_never_calls_the_password_hasher(
    identity: Fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = identity.clock.now()
    await identity.users.update_user(
        identity.account.id, {"locked_until": now + timedelta(minutes=15)}
    )
    window = identity.login._window(now, ip_address(_ADDRESS), identity.account.username)

    async def unexpected_verify(*_args: object) -> None:
        pytest.fail("A locked account reached the password verifier")

    monkeypatch.setattr(PasswordHasher, "verify", unexpected_verify)
    for login in (identity.account.username, identity.account.email):
        for password in (_PASSWORD, _WRONG):
            with pytest.raises(MantleError) as denied:
                await identity.login.login(
                    LoginInput(login, SecretStr(password)), _BINDING, _ADDRESS, None
                )
            assert denied.value.code is ErrorCode.LOCKED
            assert denied.value.headers["Retry-After"] == "900"
    assert await identity.store.login_failures(window, now) == LoginThrottle(0, 0)


async def test_locked_password_inputs_have_identical_http_responses(identity: Fixture) -> None:
    now = identity.clock.now()
    await identity.users.update_user(
        identity.account.id, {"locked_until": now + timedelta(minutes=15)}
    )
    absent = identity.login._window(now, ip_address(_ADDRESS), "absent")
    for _ in range(LOGIN_LOCK_AFTER):
        await identity.store.fail_login(absent, None, now, ip=ip_address(_ADDRESS), user_agent=None)

    app = create_app(Settings(features=frozenset({"m1"})), ids=lambda: UUID(int=171))
    app.dependency_overrides[login_service] = lambda: identity.login
    transport = ASGITransport(app=app, client=(_ADDRESS, 12345))
    async with AsyncClient(transport=transport, base_url="https://mantle.example.test") as client:
        responses = [
            await client.post("/v1/auth/login", json={"login": login, "password": password})
            for login, password in (
                (identity.account.username, _PASSWORD),
                (identity.account.username, _WRONG),
                ("absent", _WRONG),
            )
        ]
    response = responses[0]
    assert response.status_code == 423
    assert response.json()["error"]["code"] == "locked"
    assert all(item.status_code == response.status_code for item in responses)
    assert all(item.content == response.content for item in responses)
    assert all(item.headers["Retry-After"] == "900" for item in responses)
    assert all("Set-Cookie" not in item.headers for item in responses)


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


async def test_session_keeps_csrf_after_signing_key_rotation(identity: Fixture) -> None:
    signed_in = await identity.login.login(
        LoginInput(identity.account.username, SecretStr(_PASSWORD)), _BINDING, _ADDRESS, None
    )
    keys = KeyRing(SecretBytes(b"n" * 32), {"v1": SecretBytes(b"k" * 32)})
    service = SessionService(identity.store, identity.admin, keys)
    status = await service.authenticate(
        signed_in.session_token,
        None,
        method="GET",
        path="/v1/auth/session",
        now=identity.clock.now(),
    )
    assert status is not None
    assert service.status(status).csrf_token == signed_in.csrf_token
    assert await service.authenticate(
        signed_in.session_token,
        signed_in.csrf_token,
        method="POST",
        path="/v1/auth/logout",
        now=identity.clock.now(),
    )


async def test_legacy_session_keeps_its_original_csrf_after_refresh(identity: Fixture) -> None:
    signed_in = await identity.login.login(
        LoginInput(identity.account.username, SecretStr(_PASSWORD)), _BINDING, _ADDRESS, None
    )
    legacy, legacy_hash = new_secret()
    await identity.users.update_session(signed_in.session.id, {"csrf_hash": legacy_hash})
    now = identity.clock.now()
    status = await identity.session.authenticate(
        signed_in.session_token, None, method="GET", path="/v1/auth/session", now=now
    )
    assert status is not None
    refreshed = identity.session.status(status).csrf_token
    assert refreshed == identity.session.status(status).csrf_token
    assert refreshed != legacy
    for token in (legacy, refreshed):
        assert await identity.session.authenticate(
            signed_in.session_token, token, method="POST", path="/v1/auth/logout", now=now
        )
    stored = await identity.users.session_by_token_hash(signed_in.session.token_hash)
    assert stored is not None and stored.csrf_hash == legacy_hash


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
