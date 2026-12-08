"""Account registration and one-time email verification."""

import logging
import re
import secrets
from dataclasses import dataclass, field
from hashlib import sha256
from uuid import UUID

from pydantic import SecretStr

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.admin_protocol import InstanceAdmin, RegistrationMode
from mantle.substrate.auth_protocol import (
    DuplicateUser,
    RegistrationDraft,
    RegistrationForbidden,
    RegistrationStore,
    UserStatus,
)
from mantle.substrate.protocol import UnitOfWork

from .mail import MailDeliveryError, Mailer, MailMessage
from .passwords import InvalidPassword, PasswordHasher
from .slider import SliderService, TracePoint, normalize_email_address

_LOGGER = logging.getLogger(__name__)
_USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,31}")
_VERIFICATION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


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


@dataclass(frozen=True, slots=True)
class RegistrationInput:
    username: str
    email: str
    password: SecretStr
    invitation: SecretStr | None
    slider: VisualProof | EmailProof | None


@dataclass(frozen=True, slots=True)
class RegistrationConfig:
    registration_mode: RegistrationMode
    mail_enabled: bool
    mfa_methods: tuple[str, ...] = ()
    slider_required: bool = True


@dataclass(frozen=True, slots=True)
class RegistrationResult:
    user_id: UUID
    status: UserStatus
    verification: MailMessage | None = field(default=None, repr=False)


def _forbidden() -> MantleError:
    return MantleError(ErrorCode.FORBIDDEN, "Registration is not permitted", status_code=403)


def _not_found() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "Verification token was not found", status_code=404)


class RegistrationService:
    def __init__(
        self,
        store: RegistrationStore,
        admin: InstanceAdmin,
        passwords: PasswordHasher,
        slider: SliderService,
        clock: Clock,
        ids: IdSource,
        *,
        mailer: Mailer | None = None,
        public_url: str | None = None,
    ) -> None:
        self._store = store
        self._admin = admin
        self._passwords = passwords
        self._slider = slider
        self._clock = clock
        self._ids = ids
        self._mailer = mailer
        self._public_url = public_url

    @property
    def _mail_enabled(self) -> bool:
        return self._mailer is not None and self._public_url is not None

    async def config(self) -> RegistrationConfig:
        policy = await self._admin.registration_policy()
        return RegistrationConfig(
            policy.registration_mode if policy.has_admin else "open", self._mail_enabled
        )

    async def prepare(
        self, data: RegistrationInput, binding: bytes | None, *, work: UnitOfWork | None = None
    ) -> None:
        policy = await self._admin.registration_policy(work=work)
        if policy.has_admin and policy.registration_mode == "closed":
            raise _forbidden()
        proof = data.slider
        if proof is None:
            raise MantleError(ErrorCode.SLIDER_REQUIRED, "A challenge is required", status_code=400)
        if binding is None:
            raise MantleError(
                ErrorCode.SLIDER_FAILED, "Challenge verification failed", status_code=400
            )
        if isinstance(proof, VisualProof):
            await self._slider.verify_slider(
                proof.challenge_id, binding, proof.x, proof.trace, work=work
            )
        else:
            await self._slider.verify_email(
                proof.challenge_id,
                binding,
                data.email,
                proof.code.get_secret_value(),
                proof.proof.get_secret_value(),
                work=work,
            )

    async def register_prepared(
        self, data: RegistrationInput, *, work: UnitOfWork | None = None
    ) -> RegistrationResult:
        """Write the account after the caller's one-time challenge check has succeeded."""
        if _USERNAME.fullmatch(data.username) is None:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "Invalid username",
                status_code=422,
                details={"field": "username"},
            )
        email = normalize_email_address(data.email)
        try:
            password_hash = await self._passwords.hash_new(
                data.password.get_secret_value(), username=data.username, email=email
            )
        except InvalidPassword:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "Password does not meet policy",
                status_code=422,
                details={"field": "password"},
            ) from None
        invitation_hash = (
            sha256(data.invitation.get_secret_value().encode()).digest()
            if data.invitation is not None
            else None
        )
        token = secrets.token_urlsafe(32) if self._mail_enabled else None
        verification_hash = sha256(token.encode("ascii")).digest() if token is not None else None
        try:
            user = await self._store.register(
                RegistrationDraft(
                    user_id=self._ids(),
                    username=data.username,
                    email=email,
                    password_hash=password_hash,
                    now=self._clock.now(),
                    invitation_hash=invitation_hash,
                    verification_hash=verification_hash,
                ),
                work=work,
            )
        except RegistrationForbidden:
            raise _forbidden() from None
        except DuplicateUser as error:
            raise MantleError(
                ErrorCode.ALREADY_EXISTS,
                "Username or email already registered",
                status_code=409,
                details={"field": error.field},
            ) from None
        message = None
        if (
            user.status == "pending_verification"
            and token is not None
            and self._public_url is not None
        ):
            url = self._public_url.rstrip("/") + "/verify-email#token=" + token
            message = MailMessage(
                email, "Verify your Mantle email", f"Open this link within 30 minutes: {url}"
            )
        return RegistrationResult(user.id, user.status, message)

    async def deliver_verification(self, result: RegistrationResult) -> None:
        """Deliver after commit. A failed delivery leaves the committed account pending."""
        if self._mailer is None or result.verification is None:
            return
        try:
            await self._mailer.send(result.verification)
        except MailDeliveryError:
            _LOGGER.warning("Registration verification email delivery failed")

    async def verify_email(self, token: SecretStr) -> None:
        raw = token.get_secret_value()
        if _VERIFICATION_TOKEN.fullmatch(
            raw
        ) is None or not await self._store.verify_registration_email(
            sha256(raw.encode("ascii")).digest(), self._clock.now()
        ):
            raise _not_found()
