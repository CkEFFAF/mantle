from base64 import b64decode
from datetime import timedelta
from hashlib import sha256
from io import BytesIO

import pytest
from httpx2 import ASGITransport, AsyncClient
from PIL import Image
from pydantic import SecretBytes

from mantle.auth.slider import BROWSER_COOKIE, SliderService, TracePoint, browser_binding
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.secrets import KeyRing
from mantle.core.settings import Settings
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes.slider import slider_service
from mantle.substrate.auth_fakes import InMemoryAuthStore

_BROWSER = sha256(b"test-browser-fixture").digest()
_OTHER_BROWSER = sha256(b"other-browser-fixture").digest()
_KEYS = KeyRing(SecretBytes(b"t" * 32), {})
_IP = "192.0.2.12"


class RecordingCodes:
    def __init__(self) -> None:
        self.deliveries: list[tuple[str, str]] = []

    async def send_slider_code(self, recipient: str, code: str) -> None:
        self.deliveries.append((recipient, code))


def _fixture() -> tuple[SliderService, InMemoryAuthStore, FakeClock, RecordingCodes]:
    clock = FakeClock()
    store = InMemoryAuthStore()
    mailer = RecordingCodes()
    return SliderService(store, clock, UUID7Source(clock), _KEYS, mailer), store, clock, mailer


async def test_visual_challenge_has_no_answer_in_the_response_and_is_bound_once() -> None:
    service, store, _, _ = _fixture()
    challenge = await service.issue(_BROWSER, _IP)
    assert 20 <= challenge.y <= 96
    with Image.open(BytesIO(b64decode(challenge.background_png))) as background:
        assert background.size == (320, 160)
        assert background.format == "PNG"
    with Image.open(BytesIO(b64decode(challenge.piece_png))) as piece:
        assert piece.size == (44, 44)
        assert piece.mode == "RGBA"

    gap = store.challenges[challenge.id][0].gap_x
    points = [
        TracePoint(gap + offset, stamp)
        for offset, stamp in zip(
            (-50, -46, -38, -28, -19, -12, -4, 0),
            (0, 61, 123, 201, 247, 301, 410, 510),
            strict=True,
        )
    ]
    with pytest.raises(MantleError) as rejected:
        await service.verify_slider(challenge.id, _OTHER_BROWSER, gap, points)
    assert rejected.value.code is ErrorCode.SLIDER_FAILED
    await service.verify_slider(challenge.id, _BROWSER, gap, points)
    assert store.challenge_verdicts[challenge.id] == (True, "passed")
    with pytest.raises(MantleError):
        await service.verify_slider(challenge.id, _BROWSER, gap, points)


@pytest.mark.parametrize(
    ("issue", "expected"),
    [
        ("constant", "uniform_speed"),
        ("invalid_point", "bounds"),
        ("short", "point_count"),
        ("wrong_position", "position"),
        ("backwards", "backtrack"),
    ],
)
async def test_visual_failure_consumes_the_attempt(issue: str, expected: str) -> None:
    service, store, clock, _ = _fixture()
    challenge = await service.issue(_BROWSER, _IP)
    gap = store.challenges[challenge.id][0].gap_x
    points = [
        TracePoint(gap - 42 + index * 6, stamp) for index, stamp in enumerate(range(0, 480, 60))
    ]
    position = float(gap)
    if issue == "short":
        points.pop(0)
    elif issue == "invalid_point":
        points[3] = TracePoint(float("nan"), 180)
    elif issue == "wrong_position":
        position -= 20
    elif issue == "backwards":
        points[4] = TracePoint(gap - 41, 240)
    with pytest.raises(MantleError):
        await service.verify_slider(challenge.id, _BROWSER, position, points)
    assert store.challenge_verdicts[challenge.id] == (False, expected)
    assert await store.take_challenge(challenge.id, _BROWSER, clock.now()) is None


async def test_expiry_rejects_the_visual_challenge_at_its_deadline() -> None:
    service, store, clock, _ = _fixture()
    challenge = await service.issue(_BROWSER, _IP)
    clock.advance(timedelta(minutes=2))
    assert challenge.expires_at == clock.now()
    with pytest.raises(MantleError):
        await service.verify_slider(challenge.id, _BROWSER, 100, [])
    assert challenge.id not in store.challenge_verdicts


async def test_email_code_works_once_and_requires_the_same_browser_and_mailbox() -> None:
    service, store, _, mailer = _fixture()
    visual = await service.issue(_BROWSER, _IP)
    fallback = await service.issue_email(visual.id, _BROWSER, "Case@Example.TEST")
    [(recipient, code)] = mailer.deliveries
    assert recipient == "Case@example.test"
    assert len(code) == 6 and code.isascii() and code.isdecimal()
    assert fallback.expires_at - visual.expires_at == timedelta(minutes=8)
    assert store.challenge_verdicts[visual.id] == (False, "email_fallback")
    assert recipient not in repr(store.challenges)
    with pytest.raises(MantleError):
        await service.verify_email(fallback.id, _OTHER_BROWSER, recipient, code, fallback.proof)
    await service.verify_email(fallback.id, _BROWSER, "case@example.TEST", code, fallback.proof)
    assert store.challenge_verdicts[fallback.id] == (True, "passed")
    with pytest.raises(MantleError):
        await service.verify_email(fallback.id, _BROWSER, recipient, code, fallback.proof)


async def test_email_proof_survives_key_rotation_but_not_expiry() -> None:
    service, store, clock, mailer = _fixture()
    first = await service.issue(_BROWSER, _IP)
    second = await service.issue(_BROWSER, _IP)
    email = "account@example.test"
    valid = await service.issue_email(first.id, _BROWSER, email)
    expiring = await service.issue_email(second.id, _BROWSER, email)
    rotated_keys = KeyRing(SecretBytes(b"r" * 32), {"v1": _KEYS.active})
    rotated = SliderService(store, clock, UUID7Source(clock), rotated_keys, mailer)
    await rotated.verify_email(valid.id, _BROWSER, email, mailer.deliveries[0][1], valid.proof)
    clock.advance(timedelta(minutes=10))
    with pytest.raises(MantleError):
        await rotated.verify_email(
            expiring.id, _BROWSER, email, mailer.deliveries[1][1], expiring.proof
        )
    assert expiring.id not in store.challenge_verdicts


@pytest.mark.parametrize("issue", ["mailbox", "code", "proof"])
async def test_forged_or_mismatched_email_proof_is_rejected_in_one_attempt(issue: str) -> None:
    service, store, clock, mailer = _fixture()
    visual = await service.issue(_BROWSER, _IP)
    fallback = await service.issue_email(visual.id, _BROWSER, "account@example.test")
    [(email, code)] = mailer.deliveries
    proof = fallback.proof
    if issue == "mailbox":
        email = "other@example.test"
    elif issue == "code":
        code = "000000" if code != "000000" else "000001"
    else:
        proof = ("A" if proof[0] != "A" else "B") + proof[1:]
    with pytest.raises(MantleError):
        await service.verify_email(fallback.id, _BROWSER, email, code, proof)
    assert store.challenge_verdicts[fallback.id] == (False, "email_code")
    assert await store.take_challenge(fallback.id, _BROWSER, clock.now()) is None


async def test_email_rate_limit_is_case_insensitive_and_resets_at_the_hour() -> None:
    service, store, clock, mailer = _fixture()
    visual = await service.issue(_BROWSER, _IP)
    with pytest.raises(MantleError) as wrong_browser:
        await service.issue_email(visual.id, _OTHER_BROWSER, "Case@example.test")
    assert wrong_browser.value.code is ErrorCode.SLIDER_FAILED
    for email in ("Case@example.test", "case@example.test", "case@EXAMPLE.test"):
        challenge = await service.issue(_BROWSER, _IP)
        await service.issue_email(challenge.id, _BROWSER, email)
    challenge = await service.issue(_BROWSER, _IP)
    with pytest.raises(MantleError) as error:
        await service.issue_email(challenge.id, _BROWSER, "case@example.test")
    assert error.value.code is ErrorCode.RATE_LIMITED
    assert len(mailer.deliveries) == 3
    assert await store.take_challenge(challenge.id, _BROWSER, clock.now()) is not None
    clock.advance(timedelta(hours=1))
    challenge = await service.issue(_BROWSER, _IP)
    await service.issue_email(challenge.id, _BROWSER, "case@example.test")
    assert len(mailer.deliveries) == 4


async def test_email_unavailable_keeps_the_original_attempt_usable() -> None:
    _, store, clock, _ = _fixture()
    service = SliderService(store, clock, UUID7Source(clock), _KEYS)
    challenge = await service.issue(_BROWSER, _IP)
    with pytest.raises(MantleError) as error:
        await service.issue_email(challenge.id, _BROWSER, "account@example.test")
    assert error.value.code is ErrorCode.SERVICE_UNAVAILABLE
    assert await store.take_challenge(challenge.id, _BROWSER, clock.now()) is not None


async def test_routes_are_opt_in_and_apply_secure_browser_cookie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, mailer = _fixture()
    disabled = create_app(Settings(features=frozenset()), readiness=FakeReadiness())
    assert "/v1/auth/slider" not in disabled.openapi()["paths"]

    monkeypatch.setenv("MANTLE_FEATURES", " m1,m2 ")
    enabled = create_app(Settings(), readiness=FakeReadiness())
    enabled.dependency_overrides[slider_service] = lambda: service
    transport = ASGITransport(app=enabled, client=(_IP, 12345))
    async with AsyncClient(transport=transport, base_url="https://mantle.example.test") as client:
        response = await client.post("/v1/auth/slider")
        assert response.status_code == 201
        assert response.headers["cache-control"] == "no-store"
        attributes = response.headers["set-cookie"].lower()
        assert all(flag in attributes for flag in ("secure", "httponly", "path=/", "samesite=lax"))
        assert browser_binding(client.cookies.get(BROWSER_COOKIE)) is not None
        payload = response.json()
        assert "gap_x" not in payload
        assert payload["width"] == 44
        path = f"/v1/auth/slider/{payload['id']}/email-fallback"
        invalid = await client.post(path, json={"email": "invalid"})
        assert invalid.status_code == 422
        fallback = await client.post(path, json={"email": "account@example.test"})
        assert fallback.status_code == 202
        assert fallback.headers["cache-control"] == "no-store"
        assert fallback.json().keys() == {"id", "proof", "expires_at"}
        assert len(mailer.deliveries) == 1

    async with AsyncClient(transport=transport, base_url="https://mantle.example.test") as outsider:
        rejected = await outsider.post(path, json={"email": "account@example.test"})
        assert rejected.status_code == 400
    assert len(mailer.deliveries) == 1
