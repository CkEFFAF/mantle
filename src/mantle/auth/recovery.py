"""Password recovery and authenticated account credential changes."""

import logging
from datetime import datetime
from hmac import digest
from ipaddress import ip_address, ip_network
from math import ceil
from uuid import UUID

from pydantic import SecretStr

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import KeyRing
from mantle.substrate.auth_protocol import (
    AuthStore,
    DuplicateUser,
    RecoveryLink,
    RecoveryStatus,
    RecoveryStore,
    UserRecord,
    recent_step_up,
)

from .mail import MailDeliveryError, Mailer, MailMessage
from .passwords import InvalidPassword, PasswordHasher
from .second_factor import SecondFactors
from .sessions import authentication_required, new_secret, session_digest
from .slider import EmailProof, SliderService, VisualProof, normalize_email_address

_LOGGER = logging.getLogger(__name__)


def email_unavailable() -> MantleError:
    return MantleError(
        ErrorCode.ALREADY_EXISTS,
        "Email address is already registered",
        status_code=409,
        details={"field": "email"},
    )


def _not_found() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "Recovery token was not found", status_code=404)


def _mfa_required() -> MantleError:
    return MantleError(
        ErrorCode.MFA_REQUIRED, "Second-factor verification required", status_code=401
    )


def _write_error(status: RecoveryStatus) -> None:
    if status == "not_found":
        raise _not_found()
    if status == "step_up_required":
        raise MantleError(
            ErrorCode.STEP_UP_REQUIRED, "Recent confirmation required", status_code=401
        )
    if status == "mfa_required":
        raise _mfa_required()
    if status == "unauthenticated":
        raise authentication_required()


class RecoveryService:
    def __init__(
        self,
        auth: AuthStore,
        store: RecoveryStore,
        passwords: PasswordHasher,
        factors: SecondFactors,
        slider: SliderService,
        clock: Clock,
        ids: IdSource,
        keys: KeyRing,
        *,
        mailer: Mailer | None = None,
        public_url: str | None = None,
    ) -> None:
        self._auth = auth
        self._store = store
        self._passwords = passwords
        self._factors = factors
        self._slider = slider
        self._clock = clock
        self._ids = ids
        self._throttle_key = keys.active
        self._mailer = mailer
        self._public_url = public_url

    @staticmethod
    def _source(client_ip: str | None) -> str:
        if client_ip is None:
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE, "Recovery origin unavailable", status_code=503
            )
        address = ip_address(client_ip)
        return str(ip_network((address, 32 if address.version == 4 else 64), strict=False))

    async def _limit(
        self, scope: str, subject: bytes, now: datetime, *, minutes: int, limit: int
    ) -> None:
        domain = f"mantle:recovery:{scope}:v1\0".encode("ascii")
        fingerprint = digest(self._throttle_key.get_secret_value(), domain + subject, "sha256")
        start = now.replace(minute=now.minute - now.minute % minutes, second=0, microsecond=0)
        count = await self._auth.hit(f"recovery:{scope}:{fingerprint.hex()}", start)
        if count > limit:
            delay = max(1, ceil(minutes * 60 - (now - start).total_seconds()))
            raise MantleError(
                ErrorCode.RATE_LIMITED,
                "Too many recovery attempts",
                status_code=429,
                headers={"Retry-After": str(delay), "Cache-Control": "no-store"},
            )

    async def prepare_reset(
        self,
        email: str,
        proof: VisualProof | EmailProof | None,
        binding: bytes | None,
        client_ip: str | None,
    ) -> str:
        source = self._source(client_ip)
        now = self._clock.now()
        await self._limit("request-ip", source.encode(), now, minutes=15, limit=15)
        address = normalize_email_address(email)
        if proof is None:
            raise MantleError(ErrorCode.SLIDER_REQUIRED, "A challenge is required", status_code=400)
        await self._slider.verify_proof(proof, binding, address)
        await self._limit("request-address", address.casefold().encode(), now, minutes=60, limit=3)
        return address

    async def deliver_reset(self, email: str) -> None:
        """Look up the address and send after a uniform public response."""
        if self._mailer is None or self._public_url is None:
            return
        try:
            user = await self._auth.user_by_login(email)
            if user is None or user.status != "active" or user.email.casefold() != email.casefold():
                return
            raw, token_hash = new_secret()
            link = RecoveryLink(self._ids(), token_hash, self._clock.now())
            if not await self._store.issue_reset(user, link):
                return
            await self.deliver(
                self._mail(user.email, "Reset your Mantle password", "/password-reset", raw)
            )
        except Exception:
            _LOGGER.warning("Password recovery request could not be completed")

    async def reset_password(
        self, token: SecretStr, password: SecretStr, code: SecretStr | None, client_ip: str | None
    ) -> None:
        now = self._clock.now()
        await self._limit("confirm-ip", self._source(client_ip).encode(), now, minutes=15, limit=30)
        token_hash = session_digest(token.get_secret_value())
        if token_hash is None:
            raise _not_found()
        user = await self._store.reset_account(token_hash, now)
        if user is None:
            raise _not_found()
        await self._limit("confirm-token", token_hash, now, minutes=15, limit=5)
        factor = None
        if user.mfa_enabled:
            if code is not None:
                factor = await self._factors.verify(user.id, code.get_secret_value(), now)
            if factor is None:
                raise _mfa_required()
        hashed = await self._new_password(user, password, field="password")
        status = await self._store.reset_password(
            user, token_hash, hashed, self._clock.now(), factor=factor
        )
        _write_error(status)

    async def change_password(
        self, principal: Principal, current: SecretStr, new: SecretStr
    ) -> None:
        session_id = self._stepped_session(principal)
        user = await self._auth.user_by_id(principal.user_id)
        stored = user.password_hash if user is not None else None
        checked = await self._passwords.verify(current.get_secret_value(), stored)
        if user is None or user.status != "active" or not checked.verified:
            raise MantleError(ErrorCode.UNAUTHENTICATED, "Authentication failed", status_code=401)
        hashed = await self._new_password(user, new, field="new")
        status = await self._store.change_password(user, session_id, hashed, self._clock.now())
        _write_error(status)

    async def begin_email_change(self, principal: Principal, email: str) -> MailMessage:
        session_id = self._stepped_session(principal)
        if self._mailer is None or self._public_url is None:
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE, "Email verification is unavailable", status_code=503
            )
        address = normalize_email_address(email)
        raw, token_hash = new_secret()
        link = RecoveryLink(self._ids(), token_hash, self._clock.now())
        try:
            status = await self._store.begin_email_change(
                principal.user_id, session_id, address, link
            )
        except DuplicateUser:
            raise email_unavailable() from None
        _write_error(status)
        return self._mail(address, "Confirm your new Mantle email", "/verify-email", raw)

    async def deliver(self, message: MailMessage) -> None:
        if self._mailer is not None:
            try:
                await self._mailer.send(message)
            except MailDeliveryError:
                _LOGGER.warning("Recovery or email change message delivery failed")

    def _mail(self, address: str, subject: str, path: str, raw: str) -> MailMessage:
        assert self._public_url is not None
        link = self._public_url.rstrip("/") + path + "#token=" + raw
        return MailMessage(address, subject, f"Open this link within 30 minutes: {link}")

    def _stepped_session(self, principal: Principal) -> UUID:
        if (
            principal.kind != PrincipalKind.SESSION
            or principal.session_id is None
            or not recent_step_up(principal.step_up_at, self._clock.now())
        ):
            raise MantleError(
                ErrorCode.STEP_UP_REQUIRED, "Recent confirmation required", status_code=401
            )
        return principal.session_id

    async def _new_password(self, user: UserRecord, password: SecretStr, *, field: str) -> str:
        try:
            return await self._passwords.hash_new(
                password.get_secret_value(), username=user.username, email=user.email
            )
        except InvalidPassword:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "Password does not meet policy",
                status_code=422,
                details={"field": field},
            ) from None
