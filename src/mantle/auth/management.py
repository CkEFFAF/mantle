"""Instance settings, registration invitations and managed account lifecycle."""

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from pydantic import SecretStr

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.admin_protocol import (
    InvalidSetting,
    Invite,
    RegistrationPolicy,
    validate_settings_patch,
)
from mantle.substrate.auth_protocol import (
    AdminSession,
    DuplicateUser,
    ManagedUser,
    ManagementAction,
    ManagementDenied,
    ManagementRejection,
    ManagementStore,
    RecoveryLink,
    UserRecord,
    UserStatus,
)
from mantle.substrate.protocol import UnitOfWork

from .mail import MailDeliveryError, Mailer, MailMessage
from .passwords import InvalidPassword, PasswordHasher
from .registration import validate_username
from .sessions import browser_session_id, new_secret, stepped_session
from .slider import normalize_email_address

_LOGGER = logging.getLogger(__name__)
_DENIALS: Mapping[ManagementRejection, tuple[ErrorCode, int, str]] = {
    "unauthenticated": (ErrorCode.UNAUTHENTICATED, 401, "Authentication required"),
    "mfa_required": (ErrorCode.MFA_REQUIRED, 401, "Second factor must be configured"),
    "forbidden": (ErrorCode.FORBIDDEN, 403, "Administrator operation not permitted"),
    "step_up_required": (ErrorCode.STEP_UP_REQUIRED, 401, "Recent confirmation required"),
    "not_found": (ErrorCode.NOT_FOUND, 404, "Managed resource was not found"),
    "state_conflict": (
        ErrorCode.STATE_CONFLICT,
        409,
        "Resource state does not permit this operation",
    ),
    "version_conflict": (ErrorCode.VERSION_CONFLICT, 409, "Instance settings have changed"),
}


@contextmanager
def _translate_errors() -> Iterator[None]:
    try:
        yield
    except ManagementDenied as error:
        code, status, message = _DENIALS[error.reason]
        raise MantleError(code, message, status_code=status) from None
    except DuplicateUser as error:
        raise MantleError(
            ErrorCode.ALREADY_EXISTS,
            "Username or email already registered",
            status_code=409,
            details={"field": error.field},
        ) from None
    except InvalidSetting:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "Invalid instance settings",
            status_code=422,
        ) from None


def administrator(principal: Principal) -> Principal:
    if principal.kind is not PrincipalKind.SESSION or not principal.is_admin:
        raise MantleError(ErrorCode.FORBIDDEN, "Administrator session required", status_code=403)
    return principal


@dataclass(frozen=True, slots=True)
class IssuedInvite:
    invite: Invite
    code: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ManagedReset:
    expires_at: datetime
    recipient: str = field(repr=False)
    url: str = field(repr=False)


class ManagementService:
    def __init__(
        self,
        store: ManagementStore,
        passwords: PasswordHasher,
        clock: Clock,
        ids: IdSource,
        *,
        mailer: Mailer | None,
        public_url: str | None,
    ) -> None:
        self._store = store
        self._passwords = passwords
        self._clock = clock
        self._ids = ids
        self._mailer = mailer
        self._public_url = public_url

    def _actor(self, principal: Principal, *, recent: bool = False) -> AdminSession:
        administrator(principal)
        now = self._clock.now()
        session = stepped_session(principal, now) if recent else browser_session_id(principal)
        return AdminSession(principal.tenant(), session, now)

    async def settings(self, principal: Principal) -> RegistrationPolicy:
        with _translate_errors():
            return await self._store.settings(self._actor(principal))

    async def update_settings(
        self,
        principal: Principal,
        version: int,
        changes: Mapping[str, str],
        *,
        work: UnitOfWork | None = None,
    ) -> RegistrationPolicy:
        actor = self._actor(principal, recent=True)
        with _translate_errors():
            if not changes:
                raise InvalidSetting("No changes specified")
            validate_settings_patch(changes)
            return await self._store.update_settings(actor, version, changes, work=work)

    async def list_invites(
        self, principal: Principal, limit: int, before: UUID | None
    ) -> list[Invite]:
        with _translate_errors():
            return await self._store.list_invites(self._actor(principal), limit, before)

    async def issue_invite(
        self, principal: Principal, expires_at: datetime, *, work: UnitOfWork | None = None
    ) -> IssuedInvite:
        actor = self._actor(principal, recent=True)
        if expires_at.utcoffset() is None or expires_at <= actor.now:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "Invite expiration must be in the future",
                status_code=422,
                details={"field": "expires_at"},
            )
        code, code_hash = new_secret()
        with _translate_errors():
            invite = await self._store.issue_invite(
                actor, self._ids(), code_hash, expires_at, work=work
            )
        return IssuedInvite(invite, code)

    async def revoke_invite(
        self, principal: Principal, invite_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        with _translate_errors():
            await self._store.revoke_invite(
                self._actor(principal, recent=True), invite_id, work=work
            )

    async def list_users(
        self,
        principal: Principal,
        limit: int,
        before: UUID | None,
        status: UserStatus | None,
    ) -> list[ManagedUser]:
        with _translate_errors():
            return await self._store.list_users(self._actor(principal), limit, before, status)

    async def create_user(
        self,
        principal: Principal,
        username: str,
        email: str,
        password: SecretStr,
        *,
        work: UnitOfWork | None = None,
    ) -> ManagedUser:
        self._actor(principal, recent=True)
        validate_username(username)
        email = normalize_email_address(email)
        try:
            hashed = await self._passwords.hash_new(
                password.get_secret_value(), username=username, email=email
            )
        except InvalidPassword:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "Password does not meet policy",
                status_code=422,
                details={"field": "password"},
            ) from None
        actor = self._actor(principal, recent=True)
        user = UserRecord(
            self._ids(), username, email, hashed, "active", actor.now, approved_at=actor.now
        )
        with _translate_errors():
            return await self._store.create_user(actor, user, work=work)

    async def change_user(
        self,
        principal: Principal,
        user_id: UUID,
        action: ManagementAction,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        with _translate_errors():
            await self._store.change_user(
                self._actor(principal, recent=True), user_id, action, work=work
            )

    async def issue_reset(
        self, principal: Principal, user_id: UUID, *, manual: bool, work: UnitOfWork | None = None
    ) -> ManagedReset:
        actor = self._actor(principal, recent=True)
        if manual and self._mailer is not None:
            raise MantleError(
                ErrorCode.STATE_CONFLICT,
                "Use email delivery for password recovery",
                status_code=409,
            )
        if not manual and (self._mailer is None or self._public_url is None):
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE,
                "Password recovery email is unavailable",
                status_code=503,
            )
        raw, token_hash = new_secret()
        link = RecoveryLink(self._ids(), token_hash, actor.now)
        with _translate_errors():
            email = await self._store.issue_reset(actor, user_id, link, work=work)
        origin = self._public_url or ""
        return ManagedReset(link.expires_at, email, f"{origin}/password-reset#token={raw}")

    async def deliver_reset(self, reset: ManagedReset) -> None:
        if self._mailer is not None:
            try:
                await self._mailer.send(
                    MailMessage(
                        reset.recipient,
                        "Reset your Mantle password",
                        f"Open this link within 30 minutes: {reset.url}",
                    )
                )
            except MailDeliveryError:
                _LOGGER.warning("Managed password recovery message delivery failed")
