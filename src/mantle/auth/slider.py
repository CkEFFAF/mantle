"""Browser-bound, single-attempt account challenges."""

import asyncio
import re
import secrets
from base64 import b64decode, urlsafe_b64encode
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from hmac import compare_digest, digest
from http import HTTPStatus
from ipaddress import ip_address, ip_network
from math import isfinite
from statistics import mean, pstdev
from typing import Protocol
from uuid import UUID

from pydantic import SecretStr

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import KeyRing
from mantle.substrate.auth_protocol import AuthStore, ChallengeRecord
from mantle.substrate.protocol import UnitOfWork

from .slider_image import HEIGHT, PIECE_WIDTH, WIDTH, render_slider

BROWSER_COOKIE = "__Host-mantle_browser"
BROWSER_MAX_AGE = 365 * 24 * 60 * 60
_BROWSER = re.compile(r"[A-Za-z0-9_-]{43}")
_EMAIL_PROOF = re.compile(r"[A-Za-z0-9_-]{86}")
_EMAIL_CODE = re.compile(r"[0-9]{6}")
_MAILBOX = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)
_VISUAL_LIFETIME = timedelta(minutes=2)
_EMAIL_LIFETIME = timedelta(minutes=10)
_TOLERANCE = 6
_MAX_POINTS = 2048


class SliderCodeMailer(Protocol):
    async def send_slider_code(self, recipient: str, code: str) -> None: ...


@dataclass(frozen=True, slots=True)
class SliderChallenge:
    id: UUID
    background_png: str = field(repr=False)
    piece_png: str = field(repr=False)
    y: int
    width: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class EmailChallenge:
    id: UUID
    proof: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class TracePoint:
    x: float
    t_ms: float


@dataclass(frozen=True, slots=True)
class VisualProof:
    challenge_id: UUID
    x: float
    trace: tuple[TracePoint, ...]


@dataclass(frozen=True, slots=True)
class EmailProof:
    challenge_id: UUID
    code: SecretStr
    proof: SecretStr


def _encoded(value: bytes) -> str:
    return urlsafe_b64encode(value).decode("ascii").rstrip("=")


def new_browser_cookie() -> str:
    return _encoded(secrets.token_bytes(32))


def browser_binding(cookie: str | None) -> bytes | None:
    if cookie is None or _BROWSER.fullmatch(cookie) is None:
        return None
    decoded = b64decode(cookie + "=", altchars=b"-_", validate=True)
    if _encoded(decoded) != cookie:
        return None
    return sha256(decoded).digest()


def normalize_email_address(address: str) -> str:
    local, _, domain = address.rpartition("@")
    if len(address) > 254 or len(local) > 64 or _MAILBOX.fullmatch(address) is None:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "Invalid email address",
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            details={"field": "email"},
        )
    return f"{local}@{domain.lower()}"


def _failed() -> MantleError:
    return MantleError(
        ErrorCode.SLIDER_FAILED, "Challenge verification failed", status_code=HTTPStatus.BAD_REQUEST
    )


def _rate_limited() -> MantleError:
    return MantleError(
        ErrorCode.RATE_LIMITED,
        "Too many challenge requests",
        status_code=HTTPStatus.TOO_MANY_REQUESTS,
    )


def _mail_unavailable() -> MantleError:
    return MantleError(
        ErrorCode.SERVICE_UNAVAILABLE,
        "Email challenge delivery unavailable",
        status_code=HTTPStatus.SERVICE_UNAVAILABLE,
    )


def _trace_verdict(gap_x: int, x: float, trace: Sequence[TracePoint]) -> str:
    if not isfinite(x) or not 0 <= x <= WIDTH - PIECE_WIDTH or abs(x - gap_x) > _TOLERANCE:
        return "position"
    if not 8 <= len(trace) <= _MAX_POINTS:
        return "point_count"
    if any(
        not isfinite(point.x)
        or not 0 <= point.x <= WIDTH - PIECE_WIDTH
        or not isfinite(point.t_ms)
        or not 0 <= point.t_ms <= 20_000
        for point in trace
    ):
        return "bounds"
    if not 300 <= trace[-1].t_ms - trace[0].t_ms <= 20_000:
        return "duration"
    if abs(trace[-1].x - x) > _TOLERANCE:
        return "endpoint"

    speeds: list[float] = []
    furthest = trace[0].x
    for before, after in zip(trace[:-1], trace[1:], strict=True):
        elapsed = after.t_ms - before.t_ms
        if elapsed <= 0:
            return "time_order"
        furthest = max(furthest, after.x)
        if furthest - after.x > 15:
            return "backtrack"
        speed = abs(after.x - before.x) / elapsed
        if not isfinite(speed):
            return "velocity"
        speeds.append(speed)

    speed_scale = max(speeds)
    if speed_scale == 0 or trace[-1].x <= trace[0].x:
        return "movement"
    normalized = [speed / speed_scale for speed in speeds]
    return "passed" if pstdev(normalized) / mean(normalized) >= 0.15 else "uniform_speed"


def _code_digest(key: bytes, challenge_id: UUID, address: str, code: str) -> bytes:
    payload = challenge_id.bytes + address.casefold().encode("ascii") + b"\0" + code.encode("ascii")
    return digest(key, b"mantle:slider-code:v1\0" + payload, "sha256")


def _proof_signature(key: bytes, challenge_id: UUID, expected: bytes) -> bytes:
    return digest(key, b"mantle:slider-proof:v1\0" + challenge_id.bytes + expected, "sha256")


class SliderService:
    def __init__(
        self,
        store: AuthStore,
        clock: Clock,
        ids: IdSource,
        keys: KeyRing,
        mailer: SliderCodeMailer | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._ids = ids
        self._keys = keys
        self._mailer = mailer

    async def issue(self, binding_hash: bytes, client_ip: str | None) -> SliderChallenge:
        if client_ip is None:
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE,
                "Challenge origin unavailable",
                status_code=HTTPStatus.SERVICE_UNAVAILABLE,
            )
        address = ip_address(client_ip)
        prefix = ip_network((address, 32 if address.version == 4 else 64), strict=False)
        key = self._keys.active.get_secret_value()
        address_key = digest(key, b"mantle:slider-ip:v1\0" + str(prefix).encode("ascii"), "sha256")
        window = self._clock.now().replace(second=0, microsecond=0)
        if await self._store.hit(f"slider:ip:{address_key.hex()}", window) > 30:
            raise _rate_limited()
        x = 60 + secrets.randbelow(201)
        y = 20 + secrets.randbelow(HEIGHT - PIECE_WIDTH - 39)
        background, piece = await asyncio.to_thread(render_slider, x, y, secrets.randbits(64))
        now = self._clock.now()
        challenge = ChallengeRecord(self._ids(), binding_hash, x, now, now + _VISUAL_LIFETIME)
        await self._store.create_challenge(challenge)
        return SliderChallenge(
            challenge.id, background, piece, y, PIECE_WIDTH, challenge.expires_at
        )

    async def verify_proof(
        self,
        proof: VisualProof | EmailProof,
        binding: bytes | None,
        email: str,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        if binding is None:
            raise _failed()
        if isinstance(proof, VisualProof):
            await self.verify_slider(proof.challenge_id, binding, proof.x, proof.trace, work=work)
        else:
            await self.verify_email(
                proof.challenge_id,
                binding,
                email,
                proof.code.get_secret_value(),
                proof.proof.get_secret_value(),
                work=work,
            )

    async def verify_slider(
        self,
        challenge_id: UUID,
        binding_hash: bytes,
        x: float,
        trace: Sequence[TracePoint],
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        challenge = await self._store.take_challenge(
            challenge_id, binding_hash, self._clock.now(), work=work
        )
        if challenge is None:
            raise _failed()
        verdict = (
            "wrong_method" if challenge.gap_x == 0 else _trace_verdict(challenge.gap_x, x, trace)
        )
        await self._record(challenge.id, verdict, work=work)

    async def issue_email(
        self, challenge_id: UUID, binding_hash: bytes, email: str
    ) -> EmailChallenge:
        if self._mailer is None:
            raise _mail_unavailable()
        recipient = normalize_email_address(email)
        key = self._keys.active.get_secret_value()
        address_key = digest(
            key, b"mantle:slider-mail:v1\0" + recipient.casefold().encode("ascii"), "sha256"
        )
        now = self._clock.now()
        replacement = ChallengeRecord(self._ids(), binding_hash, 0, now, now + _EMAIL_LIFETIME)
        outcome = await self._store.replace_with_email_challenge(
            challenge_id,
            replacement,
            quota_key=f"slider:email:{address_key.hex()}",
            quota_window=now.replace(minute=0, second=0, microsecond=0),
            quota_limit=3,
        )
        if outcome == "unavailable":
            raise _failed()
        if outcome == "rate_limited":
            raise _rate_limited()
        code = f"{secrets.randbelow(1_000_000):06}"
        expected = _code_digest(key, replacement.id, recipient, code)
        proof = _encoded(expected + _proof_signature(key, replacement.id, expected))
        try:
            await self._mailer.send_slider_code(recipient, code)
        except Exception:
            # Delivery errors can contain credentials or addresses in SMTP diagnostics.
            raise _mail_unavailable() from None
        return EmailChallenge(replacement.id, proof, replacement.expires_at)

    async def verify_email(
        self,
        challenge_id: UUID,
        binding_hash: bytes,
        email: str,
        code: str,
        proof: str,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        challenge = await self._store.take_challenge(
            challenge_id, binding_hash, self._clock.now(), work=work
        )
        if challenge is None:
            raise _failed()
        if challenge.gap_x != 0:
            await self._record(challenge.id, "wrong_method", work=work)
        else:
            await self._record(
                challenge.id,
                "passed" if self._check_proof(challenge_id, email, code, proof) else "email_code",
                work=work,
            )

    def _check_proof(self, challenge_id: UUID, email: str, code: str, proof: str) -> bool:
        if _EMAIL_CODE.fullmatch(code) is None or _EMAIL_PROOF.fullmatch(proof) is None:
            return False
        try:
            recipient = normalize_email_address(email)
        except MantleError:
            return False
        decoded = b64decode(proof + "==", altchars=b"-_", validate=True)
        if _encoded(decoded) != proof:
            return False
        expected, signature = decoded[:32], decoded[32:]
        for stored_key in (self._keys.active, *self._keys.previous.values()):
            key = stored_key.get_secret_value()
            if compare_digest(signature, _proof_signature(key, challenge_id, expected)):
                return compare_digest(expected, _code_digest(key, challenge_id, recipient, code))
        return False

    async def _record(
        self, challenge_id: UUID, verdict: str, *, work: UnitOfWork | None = None
    ) -> None:
        passed = verdict == "passed"
        await self._store.finish_challenge(challenge_id, passed, verdict, work=work)
        if not passed:
            raise _failed()
