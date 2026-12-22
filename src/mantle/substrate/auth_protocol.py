"""Persistence contract for accounts, sessions, credentials and sign-in throttling.

These records live in the ``auth`` schema, which is read before sign-in and therefore has
no tenant row-level security. Only the authentication service uses this contract.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from ipaddress import IPv4Address, IPv6Address, ip_network
from typing import Literal, Protocol, TypedDict
from uuid import UUID

from mantle.core.grants import grant_scope
from mantle.core.principal import Grant
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .admin_protocol import Invite, RegistrationMode, RegistrationPolicy
from .events_protocol import EventDraft
from .protocol import UnitOfWork

type UserStatus = Literal[
    "pending_verification", "pending_approval", "active", "suspended", "deleted"
]
type CredentialKind = Literal["totp", "passkey", "recovery_code"]
type OneTimePurpose = Literal["verify_email", "reset_password"]
type ClientAddress = IPv4Address | IPv6Address
_VERIFICATION_TTL = timedelta(minutes=30)
STEP_UP_TTL = timedelta(minutes=10)
TOTP_INTERVAL = 30


def recent_step_up(confirmed: datetime | None, now: datetime) -> bool:
    return confirmed is not None and now - STEP_UP_TTL <= confirmed <= now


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
    browser_binding_hash: bytes | None = field(default=None, repr=False)

    def active_at(self, now: datetime) -> bool:
        return self.revoked_at is None and min(self.idle_expires_at, self.absolute_expires_at) > now


LOGIN_SLIDER_AFTER = 3
LOGIN_LOCK_AFTER = 10
LOGIN_IP_LIMIT = 50
LOGIN_WINDOW = timedelta(minutes=15)
SESSION_IDLE = timedelta(days=14)
SESSION_ABSOLUTE = timedelta(days=30)
SESSION_TOUCH_INTERVAL = timedelta(minutes=1)
MFA_PENDING_TTL = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class LoginWindow:
    started_at: datetime
    ip_key: str
    identifier_key: str

    def account_key(self, user_id: UUID) -> str:
        return f"login:user:{user_id}"

    @property
    def identifier_lock_key(self) -> str:
        return f"{self.identifier_key}:lock"


@dataclass(frozen=True, slots=True)
class LoginThrottle:
    ip_failures: int
    identifier_failures: int
    identifier_locked_until: datetime | None = None

    def locked_until(self, user: UserRecord | None, now: datetime) -> datetime | None:
        if user is not None:
            if user.locked_until is not None and user.locked_until > now:
                return user.locked_until
            if user.status == "active":
                return None
        return self.identifier_locked_until


def login_audit(ip: ClientAddress | None, user_agent: str | None) -> JsonObject:
    metadata: JsonObject = {}
    if ip is not None:
        metadata["client_ip_prefix"] = client_network(ip)
    if user_agent is not None:
        metadata["user_agent_digest"] = sha256(user_agent.encode()).hexdigest()
    return metadata


def client_network(ip: ClientAddress) -> str:
    return str(ip_network((ip, 24 if ip.version == 4 else 48), strict=False))


@dataclass(frozen=True, slots=True)
class LoginFailure:
    ip_failures: int
    newly_locked: bool = False
    locked_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class LoginCommit:
    status: Literal["created", "stale", "locked", "rate_limited", "slider_required"]
    new_browser: bool = False
    locked_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class SessionIdentity:
    session: SessionRecord
    is_admin: bool
    mfa_enabled: bool


@dataclass(frozen=True, slots=True)
class AccountProfile:
    user_id: UUID
    username: str
    email: str
    email_verified_at: datetime | None
    is_admin: bool
    mfa_enabled: bool
    locale: str | None
    time_zone: str | None
    delete_after: datetime | None = None


class ProfileChanges(TypedDict, total=False):
    locale: str | None
    time_zone: str | None


class UnknownTimeZone(ValueError):
    """The requested time zone is absent from the database time zone catalog."""


class AccountStore(Protocol):
    async def profile(self, user_id: UUID) -> AccountProfile | None: ...

    async def update_profile(
        self, user_id: UUID, changes: ProfileChanges, now: datetime
    ) -> AccountProfile | None: ...

    async def list_sessions(self, user_id: UUID, now: datetime) -> list[SessionRecord]: ...

    async def revoke_session(self, user_id: UUID, session_id: UUID, now: datetime) -> bool: ...

    async def revoke_all_sessions(
        self, user_id: UUID, now: datetime, *, keep: UUID | None = None
    ) -> int: ...


type ClosureOutcome = Literal["scheduled", "last_admin", "group_owner", "unavailable"]


class AccountClosureStore(Protocol):
    """Deletion waits, so a mistake or a stolen session can be undone."""

    async def request(self, ctx: TenantContext, at: datetime, now: datetime) -> ClosureOutcome: ...

    async def cancel(self, ctx: TenantContext, now: datetime) -> bool: ...

    async def due(self, now: datetime) -> list[UUID]: ...

    async def close(self, user_id: UUID, now: datetime) -> list[str]:
        """Sign the account out for good and return the hashes of its stored files."""

    async def purge(self, user_id: UUID, now: datetime) -> None:
        """Remove every row the account owns, then the account itself."""


class LoginStore(Protocol):
    async def user_by_login(self, login: str) -> UserRecord | None: ...

    async def login_failures(self, window: LoginWindow, now: datetime) -> LoginThrottle:
        """Return the source and identifier counters and any identifier lock."""

    async def fail_login(
        self,
        window: LoginWindow,
        user: UserRecord | None,
        now: datetime,
        *,
        ip: ClientAddress,
        user_agent: str | None,
    ) -> LoginFailure: ...

    async def finish_login(
        self,
        window: LoginWindow,
        user: UserRecord,
        session: SessionRecord,
        *,
        challenge_passed: bool,
        replacement_hash: str | None,
        previous_token_hash: bytes | None,
    ) -> LoginCommit: ...

    async def active_session(self, token_hash: bytes, now: datetime) -> SessionIdentity | None: ...

    async def touch_session(self, session_id: UUID, now: datetime) -> None: ...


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
class RecoveryLink:
    id: UUID
    token_hash: bytes = field(repr=False)
    issued_at: datetime

    @property
    def expires_at(self) -> datetime:
        return self.issued_at + _VERIFICATION_TTL


@dataclass(frozen=True, slots=True)
class SecondFactorUse:
    verified: CredentialRecord = field(repr=False)
    step: int | None = None

    def updates(self, current: CredentialRecord, now: datetime) -> dict[str, object] | None:
        expected = self.verified
        if (
            current.id != expected.id
            or current.user_id != expected.user_id
            or current.kind != expected.kind
            or current.key_version != expected.key_version
            or current.used_at is not None
            or current.secret is None
            or expected.secret is None
            or not compare_digest(current.secret, expected.secret)
        ):
            return None
        if current.kind == "recovery_code" and self.step is None:
            return {"used_at": now, "last_used_at": now}
        if (
            current.kind != "totp"
            or self.step is None
            or current.confirmed_at is None
            or abs(int(now.timestamp()) // TOTP_INTERVAL - self.step) > 1
        ):
            return None
        last_step = current.public_data.get("last_step", -1)
        if type(last_step) is not int or last_step >= self.step:
            return None
        return {"public_data": {**current.public_data, "last_step": self.step}, "last_used_at": now}


TOTP_SETUP_TTL = timedelta(minutes=10)


def valid_totp_setup(credential: CredentialRecord, session_id: UUID, now: datetime) -> bool:
    return (
        credential.kind == "totp"
        and credential.confirmed_at is None
        and credential.used_at is None
        and credential.created_at <= now
        and now - credential.created_at < TOTP_SETUP_TTL
        and credential.public_data.get("setup_session_id") == str(session_id)
    )


def same_totp_setup(
    current: CredentialRecord,
    expected: CredentialRecord,
    session_id: UUID,
    now: datetime,
    step: int,
) -> bool:
    return (
        current.id == expected.id
        and current.user_id == expected.user_id
        and valid_totp_setup(current, session_id, now)
        and current.key_version == expected.key_version
        and current.secret is not None
        and expected.secret is not None
        and compare_digest(current.secret, expected.secret)
        and abs(int(now.timestamp()) // TOTP_INTERVAL - step) <= 1
    )


type MfaResult = Literal[
    "done",
    "unauthenticated",
    "step_up_required",
    "mfa_required",
    "not_found",
    "already_exists",
    "required",
]


type StepUpProof = UserRecord | SecondFactorUse


class MfaStore(Protocol):
    async def begin_totp(
        self, session_id: UUID, pending: CredentialRecord, now: datetime
    ) -> MfaResult: ...

    async def pending_totp(
        self, user_id: UUID, session_id: UUID, now: datetime
    ) -> CredentialRecord | None: ...

    async def confirm_totp(
        self,
        previous_id: UUID,
        replacement: SessionRecord,
        pending: CredentialRecord,
        step: int,
        recovery_codes: tuple[CredentialRecord, ...],
    ) -> MfaResult: ...

    async def disable_totp(self, previous_id: UUID, replacement: SessionRecord) -> MfaResult: ...

    async def regenerate_recovery_codes(
        self,
        user_id: UUID,
        session_id: UUID,
        recovery_codes: tuple[CredentialRecord, ...],
        now: datetime,
    ) -> MfaResult: ...

    async def complete_mfa(
        self, previous_id: UUID, replacement: SessionRecord, factor: SecondFactorUse
    ) -> MfaResult: ...

    async def step_up(
        self, previous_id: UUID, replacement: SessionRecord, proof: StepUpProof
    ) -> bool: ...


type PasskeyPurpose = Literal["enroll", "login"]


@dataclass(frozen=True, slots=True)
class PasskeyChallenge:
    id: UUID
    purpose: PasskeyPurpose
    challenge_hash: bytes = field(repr=False)
    binding_hash: bytes = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class PasskeyAssertion:
    credential: CredentialRecord = field(repr=False)
    sign_count: int

    def previous_counter(self, current: CredentialRecord) -> int | None:
        if (
            not 0 <= self.sign_count <= 0xFFFFFFFF
            or current.kind != "passkey"
            or current.confirmed_at is None
            or current.user_id != self.credential.user_id
            or current.id != self.credential.id
            or current.public_data.get("public_key")
            != self.credential.public_data.get("public_key")
            or current.public_data.get("credential_id")
            != self.credential.public_data.get("credential_id")
        ):
            return None
        count = current.public_data.get("sign_count")
        return count if type(count) is int and 0 <= count <= 0xFFFFFFFF else None

    def counter_rejected(self, previous: int) -> bool:
        return (previous != 0 or self.sign_count != 0) and self.sign_count <= previous


@dataclass(frozen=True, slots=True)
class PasskeyLoginCommit:
    status: Literal["created", "rejected", "counter_rejected"]
    contact: str | None = field(default=None, repr=False)


class PasskeyStore(Protocol):
    async def issue_passkey_challenge(self, challenge: PasskeyChallenge, now: datetime) -> None: ...

    async def take_passkey_challenge(
        self, challenge_id: UUID, purpose: PasskeyPurpose, binding: bytes, now: datetime
    ) -> bytes | None: ...

    async def passkey_by_external_id(self, external_id: str) -> CredentialRecord | None: ...

    async def add_passkey(
        self,
        previous_id: UUID,
        replacement: SessionRecord,
        credential: CredentialRecord,
        recovery_codes: tuple[CredentialRecord, ...],
    ) -> tuple[MfaResult, bool]: ...

    async def remove_passkey(
        self, previous_id: UUID, replacement: SessionRecord, credential_id: UUID
    ) -> MfaResult: ...

    async def finish_passkey_login(
        self, assertion: PasskeyAssertion, session: SessionRecord, previous_token_hash: bytes | None
    ) -> PasskeyLoginCommit: ...


type TokenKind = Literal["personal", "agent_session", "plugin"]
type TokenWriteResult = Literal[
    "done", "unauthenticated", "step_up_required", "scope_forbidden", "prefix_conflict", "not_found"
]
TOKEN_TOUCH_INTERVAL = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class TokenInfo:
    id: UUID
    name: str
    prefix: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TokenListing:
    info: TokenInfo
    grants: tuple[Grant, ...]


@dataclass(frozen=True, slots=True)
class TokenDraft:
    info: TokenInfo
    session_id: UUID
    secret_hash: bytes = field(repr=False)
    key_id: str
    grants: tuple[tuple[UUID, Grant], ...]

    def writable_scopes(self, tenant: TenantContext) -> frozenset[str] | None:
        personal_root = f"user:{tenant.user_id}"
        allowed_roots = {personal_root, *(f"group:{group}" for group in tenant.group_write_ids)}
        scopes = frozenset(grant_scope(grant.scope_pattern) for _, grant in self.grants)
        if any(scope.partition("/")[0] not in allowed_roots for scope in scopes):
            return None
        return scopes - {personal_root}


@dataclass(frozen=True, slots=True)
class TokenLookup:
    id: UUID
    owner_id: UUID
    secret_hash: bytes = field(repr=False)
    key_id: str
    expires_at: datetime
    revoked_at: datetime | None
    kind: TokenKind


@dataclass(frozen=True, slots=True)
class TokenAuthorization:
    grants: tuple[Grant, ...]
    last_used_at: datetime | None


class TokenStore(Protocol):
    async def resolve_token_prefix(self, prefix: str) -> TokenLookup | None: ...

    async def authorize_token(
        self, tenant: TenantContext, token_id: UUID, now: datetime
    ) -> TokenAuthorization | None: ...

    async def list_tokens(
        self, tenant: TenantContext, *, before: UUID | None, limit: int
    ) -> list[TokenListing]: ...

    async def create_token(
        self, tenant: TenantContext, draft: TokenDraft, *, work: UnitOfWork | None = None
    ) -> TokenWriteResult: ...

    async def revoke_token(
        self,
        tenant: TenantContext,
        token_id: UUID,
        session_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> TokenWriteResult: ...

    async def touch_token(self, tenant: TenantContext, token_id: UUID, now: datetime) -> None: ...

    async def record_access_denied(
        self, tenant: TenantContext, token_id: UUID, event: EventDraft, now: datetime
    ) -> None: ...


type ManagementAction = Literal[
    "approve", "suspend", "reactivate", "delete", "reset_mfa", "promote", "demote"
]
type ManagementRejection = Literal[
    "unauthenticated",
    "forbidden",
    "step_up_required",
    "mfa_required",
    "not_found",
    "state_conflict",
    "version_conflict",
]


class ManagementDenied(RuntimeError):
    def __init__(self, reason: ManagementRejection) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class AdminSession:
    tenant: TenantContext
    session_id: UUID
    now: datetime


@dataclass(frozen=True, slots=True)
class ManagedUser:
    id: UUID
    username: str
    email: str
    status: UserStatus
    is_admin: bool
    created_at: datetime
    email_verified_at: datetime | None
    approved_at: datetime | None
    mfa_enabled: bool
    deleted_at: datetime | None = None
    last_seen_at: datetime | None = None
    """When any of the user's sessions was last used, to the nearest few minutes."""

    @classmethod
    def from_account(
        cls,
        user: UserRecord,
        deleted_at: datetime | None = None,
        last_seen_at: datetime | None = None,
    ) -> "ManagedUser":
        return cls(
            user.id,
            user.username,
            user.email,
            user.status,
            user.is_admin,
            user.created_at,
            user.email_verified_at,
            user.approved_at,
            user.mfa_enabled,
            deleted_at,
            last_seen_at,
        )


@dataclass(frozen=True, slots=True)
class AccountChange:
    status: UserStatus
    event: str
    retire_access: bool = False
    is_admin: bool = False


def check_managed_user(
    user: UserRecord | None, actor: UUID | None = None, action: ManagementAction | None = None
) -> UserRecord:
    """Administrators are off limits, except that another one may take the role away."""
    if user is None or user.status == "deleted":
        raise ManagementDenied("not_found")
    if user.is_admin and (action != "demote" or user.id == actor):
        raise ManagementDenied("forbidden")
    return user


def account_change(user: UserRecord, action: ManagementAction) -> AccountChange:
    match action:
        case "approve" if user.status == "pending_approval":
            return AccountChange("active", "user.approved")
        case "suspend" if user.status == "active":
            return AccountChange("suspended", "user.suspended", retire_access=True)
        case "reactivate" if user.status == "suspended":
            return AccountChange("active", "user.reactivated")
        case "promote" if user.status == "active" and not user.is_admin:
            return AccountChange("active", "user.promoted", is_admin=True)
        case "demote" if user.is_admin:
            return AccountChange(user.status, "user.demoted")
        case "delete":
            return AccountChange("deleted", "user.deleted", retire_access=True)
        case "reset_mfa" if user.status == "active" and user.mfa_enabled:
            return AccountChange("active", "user.mfa_reset", retire_access=True)
        case _:
            raise ManagementDenied("state_conflict")


class ManagementStore(Protocol):
    async def settings(self, actor: AdminSession) -> RegistrationPolicy: ...

    async def update_settings(
        self,
        actor: AdminSession,
        version: int,
        changes: Mapping[str, str],
        *,
        work: UnitOfWork | None = None,
    ) -> RegistrationPolicy: ...

    async def list_invites(
        self, actor: AdminSession, limit: int, before: UUID | None
    ) -> list[Invite]: ...

    async def issue_invite(
        self,
        actor: AdminSession,
        invite_id: UUID,
        code_hash: bytes,
        expires_at: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Invite: ...

    async def revoke_invite(
        self, actor: AdminSession, invite_id: UUID, *, work: UnitOfWork | None = None
    ) -> None: ...

    async def list_users(
        self, actor: AdminSession, limit: int, before: UUID | None, status: UserStatus | None
    ) -> list[ManagedUser]: ...

    async def create_user(
        self, actor: AdminSession, user: UserRecord, *, work: UnitOfWork | None = None
    ) -> ManagedUser: ...

    async def change_user(
        self,
        actor: AdminSession,
        user_id: UUID,
        action: ManagementAction,
        *,
        work: UnitOfWork | None = None,
    ) -> None: ...

    async def issue_reset(
        self,
        actor: AdminSession,
        user_id: UUID,
        link: RecoveryLink,
        *,
        work: UnitOfWork | None = None,
    ) -> str: ...


type RecoveryStatus = Literal[
    "done", "not_found", "unauthenticated", "step_up_required", "mfa_required"
]


def same_account_credentials(current: UserRecord | None, expected: UserRecord) -> bool:
    return (
        current is not None
        and current.status == "active"
        and current.id == expected.id
        and current.email == expected.email
        and compare_digest(current.password_hash.encode(), expected.password_hash.encode())
    )


class RecoveryStore(Protocol):
    async def issue_reset(self, user: UserRecord, link: RecoveryLink) -> bool: ...

    async def reset_account(self, token_hash: bytes, now: datetime) -> UserRecord | None: ...

    async def reset_password(
        self,
        user: UserRecord,
        token_hash: bytes,
        password_hash: str,
        now: datetime,
        *,
        factor: SecondFactorUse | None,
    ) -> RecoveryStatus: ...

    async def change_password(
        self, user: UserRecord, session_id: UUID, password_hash: str, now: datetime
    ) -> RecoveryStatus: ...

    async def begin_email_change(
        self, user_id: UUID, session_id: UUID, email: str, link: RecoveryLink
    ) -> RecoveryStatus: ...

    async def confirm_email_change(self, token_hash: bytes, now: datetime) -> bool: ...


@dataclass(frozen=True, slots=True)
class ChallengeRecord:
    id: UUID
    binding_hash: bytes
    gap_x: int
    created_at: datetime
    expires_at: datetime


type EmailChallengeResult = Literal["replaced", "unavailable", "rate_limited"]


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
        self,
        challenge_id: UUID,
        replacement: ChallengeRecord,
        *,
        quota_key: str,
        quota_window: datetime,
        quota_limit: int,
    ) -> EmailChallengeResult:
        """Exchange a bound visual challenge for an email challenge if quota is available."""

    async def finish_challenge(
        self, challenge_id: UUID, passed: bool, verdict: str, *, work: UnitOfWork | None = None
    ) -> None: ...

    # Throttling
    async def hit(self, key: str, window_start: datetime) -> int:
        """Count one event for ``key`` in the window and return the window's total."""

    async def purge_expired(self, now: datetime) -> None:
        """Delete expired challenges and throttling windows older than a day."""
