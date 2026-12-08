from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretBytes, SecretStr, ValidationError

from mantle.auth.fakes import RecordingMailer
from mantle.auth.mail import MailDeliveryError, MailMessage
from mantle.auth.passwords import PasswordHasher
from mantle.auth.registration import RegistrationInput, RegistrationService
from mantle.auth.slider import BROWSER_COOKIE, SliderService, browser_binding, new_browser_cookie
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import KeyRing
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway import idempotency
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes.registration import registration_service
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryRegistrationStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.idempotency_fakes import InMemoryIdempotencyStore

_KEYS = KeyRing(SecretBytes(b"v" * 32), {})
_PASSWORD = "bright synthetic lake moss 70"


def _service(
    mailer: RecordingMailer | None = None,
) -> tuple[RegistrationService, InMemoryAuthStore, InMemoryInstanceAdmin, SliderService, FakeClock]:
    clock = FakeClock()
    ids = UUID7Source(clock)
    users = InMemoryAuthStore()
    admin = InMemoryInstanceAdmin(clock)
    slider = SliderService(users, clock, ids, _KEYS)
    passwords = PasswordHasher(
        _KEYS, PasswordKdfSettings(time_cost=1, memory_cost_kib=8), denied_prefixes=frozenset()
    )
    store = InMemoryRegistrationStore(users, admin, InMemoryEventLog(clock))
    service = RegistrationService(
        store,
        admin,
        passwords,
        slider,
        clock,
        ids,
        mailer=mailer,
        public_url="https://accounts.example.test" if mailer else None,
    )
    return service, users, admin, slider, clock


def _input(username: str) -> RegistrationInput:
    return RegistrationInput(username, f"{username}@example.test", SecretStr(_PASSWORD), None, None)


@pytest.mark.parametrize(
    "url",
    [
        "http://accounts.example.test",
        "https://user@accounts.example.test",
        "https://accounts.example.test/a/path",
        "https://accounts.example.test/?",
        "https://accounts.example.test/#",
    ],
)
def test_mail_origin_rejects_urls_outside_its_contract(url: str) -> None:
    with pytest.raises(ValidationError, match="MANTLE_PUBLIC_URL"):
        Settings(public_url=url)


def test_m1_requires_a_public_origin_only_when_mail_is_configured() -> None:
    mail = {"smtp_host": "smtp.example.test", "smtp_from": "sender@example.test"}
    with pytest.raises(ValueError, match="MANTLE_PUBLIC_URL"):
        create_app(Settings(features=frozenset({"m1"}), **mail))
    assert create_app(
        Settings(features=frozenset({"m1"}), public_url="https://accounts.example.test/", **mail)
    )
    assert Settings(public_url="http://127.0.0.1:8080/").public_url == "http://127.0.0.1:8080"


async def _set_mode(admin: InMemoryInstanceAdmin, mode: str) -> None:
    current = await admin.registration_policy()
    assert (
        await admin.update_settings(current.settings_version, {"registration_mode": mode})
        is not None
    )


async def test_config_and_preparation_enforce_closed_policy_and_challenge() -> None:
    service, _, admin, _, _ = _service()
    await _set_mode(admin, "closed")
    # Closed mode does not prevent bootstrapping the first admin.
    assert (await service.config()).registration_mode == "open"
    with pytest.raises(MantleError) as missing:
        await service.prepare(_input("founder"), None)
    assert missing.value.code is ErrorCode.SLIDER_REQUIRED
    assert await admin.claim_first_admin(UUID(int=42))
    assert (await service.config()).registration_mode == "closed"
    with pytest.raises(MantleError) as blocked:
        await service.prepare(_input("member"), None)
    assert blocked.value.code is ErrorCode.FORBIDDEN


async def test_open_registration_without_mail_waits_for_approval_and_maps_duplicates() -> None:
    service, users, admin, _, _ = _service()
    first = await service.register_prepared(_input("founder"))
    assert first.status == "active"
    account = await users.user_by_id(first.user_id)
    assert account is not None and account.is_admin
    await _set_mode(admin, "open")
    pending = await service.register_prepared(_input("member"))
    assert pending.status == "pending_approval"
    assert pending.verification is None
    with pytest.raises(MantleError) as duplicate:
        await service.register_prepared(replace(_input("Member"), email="other@example.test"))
    assert duplicate.value.status_code == 409
    assert duplicate.value.code is ErrorCode.ALREADY_EXISTS
    assert duplicate.value.details == {"field": "username"}


@pytest.mark.parametrize(
    ("changes", "invalid_field"),
    [
        ({"username": "-short"}, "username"),
        ({"email": "not-a-mailbox"}, "email"),
        ({"password": SecretStr("tiny")}, "password"),
    ],
)
async def test_data_rejection_uses_a_safe_field_error(
    changes: dict[str, object], invalid_field: str
) -> None:
    service, _, _, _, _ = _service()
    with pytest.raises(MantleError) as invalid:
        await service.register_prepared(replace(_input("member"), **changes))
    assert invalid.value.code is ErrorCode.VALIDATION_FAILED
    assert invalid.value.details == {"field": invalid_field}


async def test_verification_expires_and_failing_delivery_keeps_committed_account(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class UnavailableMailer(RecordingMailer):
        async def send(self, message: MailMessage) -> None:
            await super().send(message)
            raise MailDeliveryError("synthetic private SMTP diagnostic")

    mailer = UnavailableMailer()
    service, users, admin, _, clock = _service(mailer)
    await service.register_prepared(_input("founder"))
    await _set_mode(admin, "open")
    pending = await service.register_prepared(_input("member"))
    await service.deliver_verification(pending)
    assert "Registration verification email delivery failed" in caplog.text
    assert "synthetic private SMTP diagnostic" not in caplog.text
    token = SecretStr(mailer.messages[0].text.rsplit("#token=", 1)[1])
    clock.advance(timedelta(minutes=30))
    with pytest.raises(MantleError) as expired:
        await service.verify_email(token)
    assert expired.value.code is ErrorCode.NOT_FOUND
    user = await users.user_by_id(pending.user_id)
    assert user is not None and user.status == "pending_verification"


async def test_register_replay_skips_slider_and_mail_and_distinguishes_passwords(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mailer = RecordingMailer()
    service, users, admin, slider, _ = _service(mailer)
    await service.register_prepared(_input("founder"))
    await _set_mode(admin, "open")

    cookie = new_browser_cookie()
    binding = browser_binding(cookie)
    assert binding is not None
    visual = await slider.issue(binding, "192.0.2.42")
    x = users.challenges[visual.id][0].gap_x
    trace = [
        {"x": x + offset, "t_ms": elapsed}
        for offset, elapsed in zip(
            (-50, -46, -38, -28, -19, -12, -4, 0),
            (0, 61, 123, 201, 247, 301, 410, 510),
            strict=True,
        )
    ]
    payload = {
        "username": "member",
        "email": "member@example.test",
        "password": _PASSWORD,
        "slider": {"challenge_id": str(visual.id), "x": x, "trace": trace},
    }

    class Provider:
        async def get(self) -> object:
            return object()

    cache = InMemoryIdempotencyStore()
    monkeypatch.setattr(idempotency, "PostgresIdempotencyStore", lambda _database: cache)
    app = create_app(Settings(features=frozenset({"m1"})), readiness=FakeReadiness())
    app.dependency_overrides[registration_service] = lambda: service
    app.state.databases = Provider()
    app.state.secrets = SimpleNamespace(token_hmac_key=_KEYS)
    client = ASGITransport(app=app, client=("192.0.2.42", 12345))
    async with AsyncClient(transport=client, base_url="https://accounts.example.test") as http:
        http.cookies.set(BROWSER_COOKIE, cookie)
        key = {"Idempotency-Key": "registration-fixture-key"}
        first = await http.post("/v1/auth/register", json=payload, headers=key)
        assert first.status_code == 201
        assert first.json().keys() == {"user_id", "status"}
        assert first.json()["status"] == "pending_verification"
        assert len(mailer.messages) == 1
        replay = await http.post("/v1/auth/register", json=payload, headers=key)
        assert replay.status_code == 201
        assert replay.json() == first.json()
        assert replay.headers["idempotent-replayed"] == "true"
        assert len(mailer.messages) == 1
        mismatch = await http.post(
            "/v1/auth/register",
            json={**payload, "password": "a different synthetic passphrase"},
            headers=key,
        )
        assert mismatch.status_code == 422
        assert mismatch.json()["error"]["code"] == "idempotency_mismatch"

        token = mailer.messages[0].text.rsplit("#token=", 1)[1]
        assert await users.user_by_id(UUID(first.json()["user_id"])) is not None
        verified = await http.post("/v1/auth/verify-email", json={"token": token})
        assert verified.status_code == 204
        replay_token = await http.post("/v1/auth/verify-email", json={"token": token})
        bogus = await http.post("/v1/auth/verify-email", json={"token": "invalid"})
        for invalid in (replay_token, bogus):
            assert invalid.status_code == 404
            assert invalid.json()["error"]["code"] == "not_found"
        unreadable = await http.post(
            "/v1/auth/verify-email",
            content=b"\xff",
            headers={"Content-Type": "application/json"},
        )
        assert unreadable.status_code == 400
        assert unreadable.json()["error"]["code"] == "validation_failed"
        schema = app.openapi()
        assert "400" in schema["paths"]["/v1/auth/verify-email"]["post"]["responses"]
    final = await users.user_by_id(UUID(first.json()["user_id"]))
    assert final is not None and final.status == "active"
