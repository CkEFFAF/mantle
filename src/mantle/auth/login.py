"""Password login with browser challenges and transactional session issuance."""

import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from hmac import digest
from ipaddress import ip_address, ip_network
from math import ceil

from pydantic import SecretStr

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import KeyRing
from mantle.substrate.auth_protocol import (
    LOGIN_IP_LIMIT,
    LOGIN_SLIDER_AFTER,
    LOGIN_WINDOW,
    MFA_PENDING_TTL,
    SESSION_ABSOLUTE,
    SESSION_IDLE,
    ClientAddress,
    LoginStore,
    LoginWindow,
    SessionRecord,
)

from .mail import MailDeliveryError, Mailer, MailMessage
from .passwords import PasswordHasher
from .sessions import derive_csrf, new_secret, session_digest
from .slider import EmailProof, SliderService, VisualProof

_LOGGER = logging.getLogger(__name__)


class LoginBurstLimiter:
    """Admission control per source, shared by requests in one process."""

    def __init__(self) -> None:
        self._sources: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def retry_after(
        self, key: str, now: datetime, *, limit: float = 50.0, per_second: float = 5.0
    ) -> int | None:
        instant = now.timestamp()
        balance, updated = self._sources.pop(key, (limit, instant))
        instant = max(instant, updated)
        balance = min(limit, balance + (instant - updated) * per_second)
        delay = None if balance >= 1 else ceil((1 - balance) / per_second)
        self._sources[key] = (balance - 1 if delay is None else balance, instant)
        if len(self._sources) > 4096:
            self._sources.popitem(last=False)
        return delay


@dataclass(frozen=True, slots=True)
class LoginInput:
    login: str
    password: SecretStr
    slider: VisualProof | EmailProof | None = None


@dataclass(frozen=True, slots=True)
class LoginResult:
    session: SessionRecord
    session_token: str = field(repr=False)
    csrf_token: str = field(repr=False)
    notice: MailMessage | None = field(default=None, repr=False)


class LoginRejected(MantleError):
    """A failed login with an account notification to deliver."""

    def __init__(self, error: MantleError, notice: MailMessage | None) -> None:
        super().__init__(
            error.code,
            error.message,
            status_code=error.status_code,
            details=error.details,
            headers=error.headers,
        )
        self.notice = notice


def new_browser_notice(email: str) -> MailMessage:
    return MailMessage(
        email,
        "New browser used for Mantle",
        "Mantle accepted a sign-in attempt from a browser your account has not used before.",
    )


async def deliver_login_notice(mailer: Mailer | None, notice: MailMessage) -> None:
    if mailer is not None:
        try:
            await mailer.send(notice)
        except MailDeliveryError:
            _LOGGER.warning("Login notification delivery failed")


def _limited(seconds: int) -> MantleError:
    return MantleError(
        ErrorCode.RATE_LIMITED,
        "Too many login attempts",
        status_code=429,
        headers={"Retry-After": str(max(1, seconds)), "Cache-Control": "no-store"},
    )


def _slider_required() -> MantleError:
    return MantleError(ErrorCode.SLIDER_REQUIRED, "A challenge is required", status_code=400)


def _invalid_login() -> MantleError:
    return MantleError(ErrorCode.UNAUTHENTICATED, "Authentication failed", status_code=401)


def _locked(until: datetime, now: datetime) -> MantleError:
    return MantleError(
        ErrorCode.LOCKED,
        "Account is temporarily locked",
        status_code=423,
        headers={"Retry-After": str(max(1, ceil((until - now).total_seconds())))},
    )


def _window_retry(window: LoginWindow, now: datetime) -> int:
    return ceil((window.started_at + LOGIN_WINDOW - now).total_seconds())


class LoginService:
    def __init__(
        self,
        store: LoginStore,
        passwords: PasswordHasher,
        slider: SliderService,
        clock: Clock,
        ids: IdSource,
        keys: KeyRing,
        burst: LoginBurstLimiter,
        *,
        mailer: Mailer | None = None,
    ) -> None:
        self._store = store
        self._passwords = passwords
        self._slider = slider
        self._clock = clock
        self._ids = ids
        self._keys = keys
        self._burst = burst
        self._mailer = mailer

    def _window(self, now: datetime, source: ClientAddress, login: str) -> LoginWindow:
        prefix = ip_network((source, 32 if source.version == 4 else 64), strict=False)
        key = self._keys.active.get_secret_value()
        ip_hash = digest(key, b"mantle:login-ip:v1\0" + str(prefix).encode(), "sha256")
        login_hash = digest(
            key,
            b"mantle:login-identifier:v1\0" + login.casefold().encode("utf-8", errors="replace"),
            "sha256",
        )
        start = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
        return LoginWindow(
            start, f"login:ip:{ip_hash.hex()}", f"login:identifier:{login_hash.hex()}"
        )

    async def login(
        self,
        data: LoginInput,
        binding: bytes | None,
        client_ip: str | None,
        user_agent: str | None,
        *,
        previous_token: str | None = None,
    ) -> LoginResult:
        if client_ip is None:
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE, "Login origin unavailable", status_code=503
            )
        source = ip_address(client_ip)
        now = self._clock.now()
        presented = data.login.strip()
        window = self._window(now, source, presented)
        if (delay := self._burst.retry_after(window.ip_key, now)) is not None:
            raise _limited(delay)
        throttle = await self._store.login_failures(window, now)
        if throttle.ip_failures >= LOGIN_IP_LIMIT:
            raise _limited(_window_retry(window, now))
        user = (
            await self._store.user_by_login(presented)
            if presented.isascii() and presented.isprintable()
            else None
        )
        if (locked_until := throttle.locked_until(user, now)) is not None:
            raise _locked(locked_until, now)

        if data.slider is not None:
            await self._slider.verify_proof(data.slider, binding, presented)
        elif throttle.identifier_failures >= LOGIN_SLIDER_AFTER:
            raise _slider_required()
        if binding is None:
            raise MantleError(
                ErrorCode.SLIDER_FAILED, "Challenge verification failed", status_code=400
            )

        stored = user.password_hash if user is not None else None
        checked = await self._passwords.verify(data.password.get_secret_value(), stored)
        now = self._clock.now()
        agent = (
            "".join(character for character in (user_agent or "")[:512] if character.isprintable())
            or None
        )
        if user is None or not checked.verified:
            failure = await self._store.fail_login(window, user, now, ip=source, user_agent=agent)
            if failure.locked_until is not None:
                raise _locked(failure.locked_until, now)
            error = (
                _limited(_window_retry(window, now))
                if failure.ip_failures >= LOGIN_IP_LIMIT
                else _invalid_login()
            )
            if failure.newly_locked:
                notice = None
                if user is not None and self._mailer is not None:
                    notice = MailMessage(
                        user.email,
                        "Mantle account temporarily locked",
                        "Mantle paused sign-in for 15 minutes after repeated unsuccessful attempts.",
                    )
                raise LoginRejected(error, notice)
            raise error
        if user.status != "active":
            raise MantleError(
                ErrorCode.FORBIDDEN,
                "Account is not active",
                status_code=403,
                details={"status": user.status},
            )

        secret, token_hash = new_secret()
        csrf, csrf_hash = derive_csrf(token_hash, self._keys.active)
        pending = user.mfa_enabled
        session = SessionRecord(
            self._ids(),
            user.id,
            token_hash,
            csrf_hash,
            now,
            now,
            now + (MFA_PENDING_TTL if pending else SESSION_IDLE),
            now + (MFA_PENDING_TTL if pending else SESSION_ABSOLUTE),
            mfa_pending=pending,
            user_agent=agent,
            client_ip=source,
            browser_binding_hash=binding,
        )
        completion = await self._store.finish_login(
            window,
            user,
            session,
            challenge_passed=data.slider is not None,
            replacement_hash=checked.replacement_hash,
            previous_token_hash=session_digest(previous_token),
        )
        match completion.status:
            case "stale":
                raise _invalid_login()
            case "locked":
                assert completion.locked_until is not None
                raise _locked(completion.locked_until, now)
            case "rate_limited":
                raise _limited(_window_retry(window, now))
            case "slider_required":
                raise _slider_required()
        notice = None
        if completion.new_browser and self._mailer is not None:
            notice = new_browser_notice(user.email)
        return LoginResult(session, secret, csrf, notice)

    async def deliver(self, notice: MailMessage) -> None:
        await deliver_login_notice(self._mailer, notice)
