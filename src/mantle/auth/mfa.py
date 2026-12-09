"""TOTP enrollment, recovery codes and completion of browser sign-in."""

import secrets
from base64 import b32encode
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote, urlencode
from uuid import UUID

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import KeyRing
from mantle.substrate.auth_protocol import (
    TOTP_INTERVAL,
    AuthStore,
    CredentialRecord,
    MfaResult,
    MfaStore,
    SessionRecord,
)

from .credential_cipher import CredentialCipher
from .second_factor import SecondFactors, new_recovery_codes
from .sessions import (
    RotatedSession,
    authentication_required,
    require_recent_session,
    rotate_browser_session,
    step_up_required,
)
from .throttle import AttemptLimits, client_source


def _not_found() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "TOTP enrollment was not found", status_code=404)


def _write_error(status: MfaResult) -> None:
    match status:
        case "done":
            return
        case "unauthenticated":
            raise authentication_required()
        case "step_up_required":
            raise step_up_required()
        case "not_found":
            raise _not_found()
        case "already_exists":
            raise MantleError(
                ErrorCode.ALREADY_EXISTS, "TOTP is already configured", status_code=409
            )
        case "required":
            raise MantleError(
                ErrorCode.FORBIDDEN, "At least one second factor is required", status_code=403
            )
        case "mfa_required":
            raise MantleError(
                ErrorCode.MFA_REQUIRED, "Second factor must be configured", status_code=401
            )


@dataclass(frozen=True, slots=True)
class TotpEnrollment:
    secret: str = field(repr=False)
    otpauth_uri: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class TotpConfirmation:
    session: RotatedSession
    recovery_codes: tuple[str, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class PasskeySummary:
    id: UUID
    label: str | None
    created_at: datetime
    last_used_at: datetime | None


class MfaService:
    def __init__(
        self,
        auth: AuthStore,
        store: MfaStore,
        cipher: CredentialCipher,
        tokens: KeyRing,
        clock: Clock,
        ids: IdSource,
    ) -> None:
        self._auth = auth
        self._store = store
        self._cipher = cipher
        self._tokens = tokens
        self._clock = clock
        self._ids = ids
        self._factors = SecondFactors(auth, cipher, tokens)
        self._limits = AttemptLimits(
            auth, tokens, family="mfa", message="Too many second-factor attempts"
        )

    async def methods(self, session: SessionRecord) -> tuple[bool, tuple[PasskeySummary, ...]]:
        totp = await self._auth.credentials(session.user_id, "totp")
        passkeys = await self._auth.credentials(session.user_id, "passkey")
        return (
            any(credential.confirmed_at is not None for credential in totp),
            tuple(
                PasskeySummary(key.id, key.label, key.created_at, key.last_used_at)
                for key in passkeys
                if key.confirmed_at is not None
            ),
        )

    async def _verification_limit(
        self, scope: str, session: SessionRecord, client_ip: str | None, now: datetime
    ) -> None:
        source = client_source(client_ip)
        await self._limits.check(scope + "-ip", source.encode(), now, minutes=15, limit=50)
        await self._limits.check(scope + "-account", session.user_id.bytes, now, minutes=5, limit=5)

    async def begin_totp(self, session: SessionRecord) -> TotpEnrollment:
        now = self._clock.now()
        require_recent_session(session, now)
        user = await self._auth.user_by_id(session.user_id)
        if user is None or user.status != "active":
            raise authentication_required()
        credential_id = self._ids()
        seed = secrets.token_bytes(20)
        encrypted = self._cipher.encrypt(credential_id, seed)
        pending = CredentialRecord(
            credential_id,
            user.id,
            "totp",
            now,
            secret=encrypted.ciphertext,
            key_version=encrypted.key_id,
            public_data={"setup_session_id": str(session.id)},
        )
        _write_error(await self._store.begin_totp(session.id, pending, now))
        secret = b32encode(seed).decode("ascii")
        label = quote(f"Mantle:{user.username}", safe="")
        query = urlencode(
            {
                "secret": secret,
                "issuer": "Mantle",
                "algorithm": "SHA1",
                "digits": 6,
                "period": TOTP_INTERVAL,
            }
        )
        return TotpEnrollment(secret, f"otpauth://totp/{label}?{query}")

    async def confirm_totp(
        self, session: SessionRecord, code: str, client_ip: str | None
    ) -> TotpConfirmation:
        now = self._clock.now()
        require_recent_session(session, now)
        await self._verification_limit("setup", session, client_ip, now)
        pending = await self._store.pending_totp(session.user_id, session.id, now)
        if pending is None:
            raise _not_found()
        step = self._factors.totp_step(pending, code, now)
        if step is None:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED, "Invalid verification code", status_code=422
            )
        now = self._clock.now()
        replacement = rotate_browser_session(
            session, self._ids(), now, step_up_at=now, csrf_key=self._tokens.active
        )
        records, shown = new_recovery_codes(session.user_id, now, self._tokens, self._ids)
        _write_error(
            await self._store.confirm_totp(session.id, replacement.record, pending, step, records)
        )
        return TotpConfirmation(replacement, shown)

    async def disable_totp(self, session: SessionRecord) -> RotatedSession:
        now = self._clock.now()
        require_recent_session(session, now)
        replacement = rotate_browser_session(
            session, self._ids(), now, step_up_at=session.step_up_at, csrf_key=self._tokens.active
        )
        _write_error(await self._store.disable_totp(session.id, replacement.record))
        return replacement

    async def regenerate_recovery_codes(self, session: SessionRecord) -> tuple[str, ...]:
        now = self._clock.now()
        require_recent_session(session, now)
        records, shown = new_recovery_codes(session.user_id, now, self._tokens, self._ids)
        _write_error(
            await self._store.regenerate_recovery_codes(session.user_id, session.id, records, now)
        )
        return shown

    async def complete_login(
        self, session: SessionRecord, code: str, client_ip: str | None
    ) -> RotatedSession:
        now = self._clock.now()
        if not session.mfa_pending or not session.active_at(now):
            raise authentication_required()
        await self._verification_limit("login", session, client_ip, now)
        factor = await self._factors.verify(session.user_id, code, now)
        if factor is None:
            raise MantleError(ErrorCode.UNAUTHENTICATED, "Authentication failed", status_code=401)
        now = self._clock.now()
        replacement = rotate_browser_session(
            session, self._ids(), now, step_up_at=now, csrf_key=self._tokens.active
        )
        _write_error(await self._store.complete_mfa(session.id, replacement.record, factor))
        return replacement
