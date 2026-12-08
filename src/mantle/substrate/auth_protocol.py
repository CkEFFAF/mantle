"""Persistence contract for accounts, sessions, credentials and sign-in throttling.

These records live in the ``auth`` schema, which is read before sign-in and therefore has
no tenant row-level security. Only the authentication service uses this contract.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from ipaddress import IPv4Address, IPv6Address
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject

from .admin_protocol import RegistrationMode
from .protocol import UnitOfWork

type UserStatus = Literal[
    "pending_verification", "pending_approval", "active", "suspended", "deleted"
]
type CredentialKind = Literal["totp", "passkey", "recovery_code"]
type OneTimePurpose = Literal["verify_email", "reset_password"]
type ClientAddress = IPv4Address | IPv6Address
_VERIFICATION_TTL = timedelta(minutes=30)


class DuplicateUser(ValueError):
    """The username or email already belongs to an account."""

    def __init__(self, field_name: Literal["username", "email"]) -> None:
        super().__init__(f"The {field_name} is already registered")
        self.field = field_name


class RegistrationForbidden(ValueError):
    """Instance policy or the invitation prevents registration."""

    def __init__(self) -> None:
        super().__init__("Registration is unavailable")


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: UUID
    username: str
    email: str
    password_hash: str
    status: UserStatus
    created_at: datetime
    is_admin: bool = False
    email_verified_at: datetime | None = None
    approved_at: datetime | None = None
    failed_logins: int = 0
    locked_until: datetime | None = None
    mfa_enabled: bool = False


@dataclass(frozen=True, slots=True)
class RegistrationDraft:
    user_id: UUID
    username: str
    email: str
    password_hash: str = field(repr=False)
    now: datetime
    invitation_hash: bytes | None = field(default=None, repr=False)
    verification_hash: bytes | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.verification_hash is not None and len(self.verification_hash) != 32:
            raise ValueError("Invalid email verification digest")

    @property
    def verification_expires_at(self) -> datetime:
        return self.now + _VERIFICATION_TTL

    def account(self, *, is_admin: bool, mode: RegistrationMode) -> UserRecord:
        status: UserStatus = "active"
        if not is_admin:
            if self.verification_hash is not None:
                status = "pending_verification"
            elif mode == "open":
                status = "pending_approval"
        return UserRecord(
            self.user_id,
            self.username,
            self.email,
            self.password_hash,
            status,
            self.now,
            is_admin=is_admin,
        )


class RegistrationStore(Protocol):
    async def register(
        self, draft: RegistrationDraft, *, work: UnitOfWork | None = None
    ) -> UserRecord:
        """Apply registration policy, write the user and audit the registration atomically."""

    async def verify_registration_email(self, token_hash: bytes, now: datetime) -> bool:
        """Consume a valid registration link and activate its pending account once."""


@dataclass(frozen=True, slots=True)
class SessionRecord:
    id: UUID
    user_id: UUID
    token_hash: bytes
    csrf_hash: bytes
    created_at: datetime
    last_seen_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime
    step_up_at: datetime | None = None
    mfa_pending: bool = False
    revoked_at: datetime | None = None
    user_agent: str | None = None
    client_ip: ClientAddress | None = None


@dataclass(frozen=True, slots=True)
class CredentialRecord:
    id: UUID
    user_id: UUID
    kind: CredentialKind
    created_at: datetime
    label: str | None = None
    secret: bytes | None = None
    key_version: str | None = None
    public_data: JsonObject = field(default_factory=dict)
    confirmed_at: datetime | None = None
    last_used_at: datetime | None = None
    used_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ChallengeRecord:
    id: UUID
    binding_hash: bytes
    gap_x: int
    created_at: datetime
    expires_at: datetime


# Columns of auth.users that the service may change. Identity columns never change here.
USER_UPDATABLE = frozenset(
    {
        "password_hash",
        "status",
        "is_admin",
        "email",
        "email_verified_at",
        "approved_at",
        "locked_until",
        "mfa_enabled",
    }
)
SESSION_UPDATABLE = frozenset(
    {"last_seen_at", "idle_expires_at", "step_up_at", "mfa_pending", "token_hash", "csrf_hash"}
)
CREDENTIAL_UPDATABLE = frozenset({"confirmed_at", "last_used_at", "public_data", "label"})


def check_fields(changes: dict[str, object], allowed: frozenset[str]) -> None:
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f"Cannot update {', '.join(sorted(unknown))}")


class AuthStore(Protocol):
    # Users
    async def create_user(self, user: UserRecord) -> None:
        """Insert a user; raise DuplicateUser when the username or email is taken."""

    async def user_by_id(self, user_id: UUID) -> UserRecord | None: ...

    async def user_by_login(self, login: str) -> UserRecord | None:
        """Find a user by username or email, ignoring case."""

    async def update_user(self, user_id: UUID, changes: dict[str, object]) -> None: ...

    async def record_failed_login(
        self, user_id: UUID, lock_after: int, lock_until: datetime
    ) -> int:
        """Count a failed sign-in and lock the account once ``lock_after`` is reached.

        Returns the new failure count. Concurrent failures are all counted.
        """

    async def reset_failed_logins(self, user_id: UUID) -> None: ...

    async def list_users(self, limit: int = 50) -> list[UserRecord]: ...

    # Sessions
    async def create_session(self, session: SessionRecord) -> None: ...

    async def session_by_token_hash(self, token_hash: bytes) -> SessionRecord | None: ...

    async def update_session(self, session_id: UUID, changes: dict[str, object]) -> None: ...

    async def revoke_session(self, user_id: UUID, session_id: UUID, at: datetime) -> bool:
        """Revoke one of the user's own sessions; false if it is not theirs or not active."""

    async def revoke_user_sessions(
        self, user_id: UUID, at: datetime, *, keep: UUID | None = None
    ) -> int: ...

    async def list_sessions(self, user_id: UUID, now: datetime) -> list[SessionRecord]:
        """The user's sessions that are neither revoked nor expired, most recent first."""

    # Credentials
    async def add_credential(self, credential: CredentialRecord) -> None: ...

    async def credentials(self, user_id: UUID, kind: CredentialKind) -> list[CredentialRecord]: ...

    async def update_credential(self, credential_id: UUID, changes: dict[str, object]) -> None: ...

    async def delete_credentials(self, user_id: UUID, kind: CredentialKind) -> int: ...

    async def use_credential_once(self, user_id: UUID, credential_id: UUID, at: datetime) -> bool:
        """Mark a single-use credential (a recovery code) used; false if already used."""

    # One-time links
    async def create_one_time(
        self,
        token_id: UUID,
        user_id: UUID,
        purpose: OneTimePurpose,
        token_hash: bytes,
        created_at: datetime,
        expires_at: datetime,
    ) -> None: ...

    async def consume_one_time(
        self, purpose: OneTimePurpose, token_hash: bytes, now: datetime
    ) -> UUID | None:
        """Use a link once; returns its user, or None when unknown, used or expired."""

    # Slider challenges
    async def create_challenge(self, challenge: ChallengeRecord) -> None: ...

    async def take_challenge(
        self,
        challenge_id: UUID,
        binding_hash: bytes,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> ChallengeRecord | None:
        """Claim the single attempt of an unexpired challenge bound to this browser."""

    async def replace_with_email_challenge(
        self, challenge_id: UUID, replacement: ChallengeRecord
    ) -> bool:
        """Consume a bound visual challenge and create its email alternative atomically."""

    async def finish_challenge(
        self, challenge_id: UUID, passed: bool, verdict: str, *, work: UnitOfWork | None = None
    ) -> None: ...

    # Throttling
    async def hit(self, key: str, window_start: datetime) -> int:
        """Count one event for ``key`` in the window and return the window's total."""

    async def purge_expired(self, now: datetime) -> None:
        """Delete expired challenges and throttling windows older than a day."""
