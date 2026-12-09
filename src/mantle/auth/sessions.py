"""Cookie session authentication, CSRF and idle expiry."""

import logging
import re
import secrets
from base64 import urlsafe_b64encode
from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest, digest
from uuid import UUID

from pydantic import SecretBytes

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.secrets import KeyRing
from mantle.substrate.admin_protocol import InstanceAdmin, requires_mfa
from mantle.substrate.auth_protocol import (
    SESSION_ABSOLUTE,
    SESSION_IDLE,
    LoginStore,
    SessionIdentity,
    SessionRecord,
    recent_step_up,
)

from .principal import _issue_principal

SESSION_COOKIE = "__Host-mantle_session"
CSRF_HEADER = "X-CSRF-Token"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
_LIMITED_SESSION_ROUTES = frozenset(
    {
        ("GET", "/v1/auth/session"),
        ("POST", "/v1/auth/mfa"),
        ("POST", "/v1/auth/logout"),
    }
)
_MFA_SETUP_ROUTES = frozenset(
    {
        ("GET", "/v1/me"),
        ("GET", "/v1/me/mfa"),
        ("POST", "/v1/auth/step-up"),
        ("POST", "/v1/me/totp"),
        ("POST", "/v1/me/totp/confirm"),
        ("POST", "/v1/me/passkeys/options"),
        ("POST", "/v1/me/passkeys"),
    }
)
_LOGGER = logging.getLogger(__name__)


def session_digest(value: str | None) -> bytes | None:
    if value is None or _TOKEN.fullmatch(value) is None:
        return None
    return sha256(value.encode("ascii")).digest()


def new_secret() -> tuple[str, bytes]:
    value = secrets.token_urlsafe(32)
    return value, sha256(value.encode("ascii")).digest()


def derive_csrf(token_hash: bytes, key: SecretBytes) -> tuple[str, bytes]:
    material = digest(key.get_secret_value(), b"mantle:session-csrf:v1\0" + token_hash, "sha256")
    value = urlsafe_b64encode(material).rstrip(b"=").decode("ascii")
    return value, sha256(value.encode("ascii")).digest()


def authentication_required() -> MantleError:
    return MantleError(ErrorCode.UNAUTHENTICATED, "Authentication required", status_code=401)


def step_up_required() -> MantleError:
    return MantleError(ErrorCode.STEP_UP_REQUIRED, "Recent confirmation required", status_code=401)


def require_recent_session(session: SessionRecord, now: datetime) -> None:
    if session.mfa_pending or not session.active_at(now):
        raise authentication_required()
    if not recent_step_up(session.step_up_at, now):
        raise step_up_required()


def browser_session_id(principal: Principal) -> UUID:
    if principal.kind != PrincipalKind.SESSION or principal.session_id is None:
        raise authentication_required()
    return principal.session_id


def stepped_session(principal: Principal, now: datetime) -> UUID:
    if (
        principal.kind != PrincipalKind.SESSION
        or principal.session_id is None
        or not recent_step_up(principal.step_up_at, now)
    ):
        raise step_up_required()
    return principal.session_id


@dataclass(frozen=True, slots=True)
class SessionStatus:
    user_id: UUID
    mfa_pending: bool
    csrf_token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class RotatedSession:
    record: SessionRecord
    token: str = field(repr=False)
    csrf_token: str = field(repr=False)


def rotate_browser_session(
    previous: SessionRecord,
    session_id: UUID,
    now: datetime,
    *,
    step_up_at: datetime | None,
    csrf_key: SecretBytes,
) -> RotatedSession:
    token, hashed_token = new_secret()
    csrf, hashed_csrf = derive_csrf(hashed_token, csrf_key)
    absolute = now + SESSION_ABSOLUTE if previous.mfa_pending else previous.absolute_expires_at
    record = replace(
        previous,
        id=session_id,
        token_hash=hashed_token,
        csrf_hash=hashed_csrf,
        created_at=now,
        last_seen_at=now,
        idle_expires_at=min(now + SESSION_IDLE, absolute),
        absolute_expires_at=absolute,
        mfa_pending=False,
        step_up_at=step_up_at,
        revoked_at=None,
    )
    return RotatedSession(record, token, csrf)


class SessionService:
    def __init__(self, store: LoginStore, admin: InstanceAdmin, keys: KeyRing) -> None:
        self._store = store
        self._admin = admin
        self._keys = keys

    def _session_csrf(self, session: SessionRecord) -> tuple[str, bytes]:
        active = derive_csrf(session.token_hash, self._keys.active)
        if compare_digest(active[1], session.csrf_hash):
            return active
        for key in self._keys.previous.values():
            candidate = derive_csrf(session.token_hash, key)
            if compare_digest(candidate[1], session.csrf_hash):
                return candidate
        # Pre-upgrade sessions keep accepting their original random token.
        return active

    async def authenticate(
        self, token: str | None, csrf: str | None, *, method: str, path: str, now: datetime
    ) -> SessionIdentity | None:
        hashed_token = session_digest(token)
        if hashed_token is None:
            return None
        identity = await self._store.active_session(hashed_token, now)
        if identity is None:
            return None
        if method not in _SAFE_METHODS:
            supplied = session_digest(csrf)
            if supplied is None or not (
                compare_digest(supplied, identity.session.csrf_hash)
                or compare_digest(supplied, self._session_csrf(identity.session)[1])
            ):
                raise MantleError(
                    ErrorCode.FORBIDDEN,
                    "CSRF token is invalid",
                    status_code=403,
                    headers={"X-Mantle-CSRF-Refresh": "required", "Cache-Control": "no-store"},
                )
        if (method, path) in _LIMITED_SESSION_ROUTES:
            return identity
        if identity.session.mfa_pending:
            raise MantleError(
                ErrorCode.MFA_REQUIRED, "Second-factor verification required", status_code=401
            )
        if not identity.mfa_enabled:
            policy = (await self._admin.registration_policy()).mfa_required
            requires_setup = requires_mfa(policy, is_admin=identity.is_admin)
            if requires_setup and (method, path) not in _MFA_SETUP_ROUTES:
                raise MantleError(
                    ErrorCode.MFA_REQUIRED, "Second factor must be configured", status_code=401
                )
        return identity

    def status(self, identity: SessionIdentity) -> SessionStatus:
        secret, _ = self._session_csrf(identity.session)
        return SessionStatus(identity.session.user_id, identity.session.mfa_pending, secret)

    async def touch(self, session_id: UUID, now: datetime) -> None:
        try:
            await self._store.touch_session(session_id, now)
        except Exception:
            _LOGGER.warning("Session idle expiry update failed")

    @staticmethod
    def principal(identity: SessionIdentity) -> Principal:
        session = identity.session
        return _issue_principal(
            kind=PrincipalKind.SESSION,
            user_id=session.user_id,
            session_id=session.id,
            is_admin=identity.is_admin,
            step_up_at=session.step_up_at,
        )
