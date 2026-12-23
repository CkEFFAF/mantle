"""In-memory authentication store with the same rules as the PostgreSQL implementation."""

from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from hmac import compare_digest
from typing import Any, cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext

from .admin_fakes import InMemoryInstanceAdmin
from .admin_protocol import Invite, RegistrationPolicy, requires_mfa
from .auth_protocol import (
    CREDENTIAL_UPDATABLE,
    LOGIN_IP_LIMIT,
    LOGIN_LOCK_AFTER,
    LOGIN_SLIDER_AFTER,
    LOGIN_WINDOW,
    SESSION_IDLE,
    SESSION_TOUCH_INTERVAL,
    SESSION_UPDATABLE,
    TOKEN_TOUCH_INTERVAL,
    USER_UPDATABLE,
    AccountProfile,
    AdminSession,
    ChallengeRecord,
    ClientAddress,
    ClosureOutcome,
    CredentialKind,
    CredentialRecord,
    DuplicateUser,
    EmailChallengeResult,
    LoginCommit,
    LoginFailure,
    LoginThrottle,
    LoginWindow,
    ManagedUser,
    ManagementAction,
    ManagementDenied,
    MfaResult,
    OneTimePurpose,
    PasskeyAssertion,
    PasskeyChallenge,
    PasskeyLoginCommit,
    PasskeyPurpose,
    ProfileChanges,
    RecoveryLink,
    RecoveryStatus,
    RegistrationDraft,
    RegistrationForbidden,
    SecondFactorUse,
    SessionIdentity,
    SessionRecord,
    StepUpProof,
    TokenAuthorization,
    TokenDraft,
    TokenListing,
    TokenLookup,
    TokenWriteResult,
    UnknownTimeZone,
    UserRecord,
    UserStatus,
    account_change,
    check_fields,
    check_managed_user,
    login_audit,
    recent_step_up,
    same_account_credentials,
    same_totp_setup,
    valid_totp_setup,
)
from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .events_protocol import AccountEventType, EventDraft, account_event, management_event
from .protocol import InvalidUnitOfWork, UnitOfWork, validate_scope_limit


@dataclass(frozen=True, slots=True)
class _PendingEmail:
    user_id: UUID
    email: str
    link: RecoveryLink
    used_at: datetime | None = None

    def usable_at(self, now: datetime) -> bool:
        return self.used_at is None and now < self.link.expires_at


class InMemoryAuthStore:
    def __init__(self) -> None:
        self.users: dict[UUID, UserRecord] = {}
        self.profile_settings: dict[UUID, ProfileChanges] = {}
        self.closing: dict[UUID, datetime] = {}
        self.sessions: dict[UUID, SessionRecord] = {}
        self.credential_rows: dict[UUID, CredentialRecord] = {}
        self.one_time: dict[bytes, tuple[UUID, OneTimePurpose, datetime, datetime | None]] = {}
        self.pending_emails: dict[bytes, _PendingEmail] = {}
        self.challenges: dict[UUID, tuple[ChallengeRecord, datetime | None]] = {}
        self.passkey_challenges: dict[UUID, PasskeyChallenge] = {}
        self.challenge_verdicts: dict[UUID, tuple[bool, str]] = {}
        self.buckets: dict[tuple[str, datetime], int] = {}

    # Users
    def _check_new_user(self, user: UserRecord) -> None:
        if user.id in self.users:
            raise DuplicateUser("username")
        for existing in self.users.values():
            if existing.username.casefold() == user.username.casefold():
                raise DuplicateUser("username")
            if existing.email.casefold() == user.email.casefold():
                raise DuplicateUser("email")

    async def create_user(self, user: UserRecord) -> None:
        self._check_new_user(user)
        self.users[user.id] = user

    async def user_by_id(self, user_id: UUID) -> UserRecord | None:
        return self.users.get(user_id)

    async def user_by_login(self, login: str) -> UserRecord | None:
        folded = login.casefold()
        return next(
            (
                user
                for user in self.users.values()
                if folded in (user.username.casefold(), user.email.casefold())
            ),
            None,
        )

    async def update_user(self, user_id: UUID, changes: dict[str, object]) -> None:
        check_fields(changes, USER_UPDATABLE)
        if user_id in self.users:
            self.users[user_id] = replace(self.users[user_id], **cast(dict[str, Any], changes))

    async def record_failed_login(
        self, user_id: UUID, lock_after: int, lock_until: datetime
    ) -> int:
        user = self.users.get(user_id)
        if user is None:
            return 0
        count = user.failed_logins + 1
        locked = lock_until if count >= lock_after else user.locked_until
        self.users[user_id] = replace(user, failed_logins=count, locked_until=locked)
        return count

    async def reset_failed_logins(self, user_id: UUID) -> None:
        if user_id in self.users:
            self.users[user_id] = replace(self.users[user_id], failed_logins=0, locked_until=None)

    async def list_users(self, limit: int = 50) -> list[UserRecord]:
        if not 1 <= limit <= 200:
            raise ValueError("User list limit must be between 1 and 200")
        return sorted(self.users.values(), key=lambda user: (user.created_at, user.id))[:limit]

    # Sessions
    async def create_session(self, session: SessionRecord) -> None:
        self.sessions[session.id] = session

    async def session_by_token_hash(self, token_hash: bytes) -> SessionRecord | None:
        return next((s for s in self.sessions.values() if s.token_hash == token_hash), None)

    async def update_session(self, session_id: UUID, changes: dict[str, object]) -> None:
        check_fields(changes, SESSION_UPDATABLE)
        if session_id in self.sessions:
            self.sessions[session_id] = replace(
                self.sessions[session_id], **cast(dict[str, Any], changes)
            )

    async def revoke_session(self, user_id: UUID, session_id: UUID, at: datetime) -> bool:
        session = self.sessions.get(session_id)
        if session is None or session.user_id != user_id or session.revoked_at is not None:
            return False
        self.sessions[session_id] = replace(session, revoked_at=at)
        return True

    async def revoke_user_sessions(
        self, user_id: UUID, at: datetime, *, keep: UUID | None = None
    ) -> int:
        revoked = 0
        for session in list(self.sessions.values()):
            if session.user_id == user_id and session.revoked_at is None and session.id != keep:
                self.sessions[session.id] = replace(session, revoked_at=at)
                revoked += 1
        return revoked

    async def list_sessions(self, user_id: UUID, now: datetime) -> list[SessionRecord]:
        active = [
            s
            for s in self.sessions.values()
            if s.user_id == user_id
            and s.revoked_at is None
            and s.idle_expires_at > now
            and s.absolute_expires_at > now
        ]
        return sorted(active, key=lambda s: (s.last_seen_at, s.id), reverse=True)

    # Credentials
    async def add_credential(self, credential: CredentialRecord) -> None:
        self.credential_rows[credential.id] = credential

    async def credentials(self, user_id: UUID, kind: CredentialKind) -> list[CredentialRecord]:
        rows = [c for c in self.credential_rows.values() if c.user_id == user_id and c.kind == kind]
        return sorted(rows, key=lambda c: (c.created_at, c.id))

    async def update_credential(self, credential_id: UUID, changes: dict[str, object]) -> None:
        check_fields(changes, CREDENTIAL_UPDATABLE)
        if credential_id in self.credential_rows:
            row = self.credential_rows[credential_id]
            self.credential_rows[credential_id] = replace(row, **cast(dict[str, Any], changes))

    async def delete_credentials(self, user_id: UUID, kind: CredentialKind) -> int:
        doomed = [c.id for c in await self.credentials(user_id, kind)]
        for credential_id in doomed:
            del self.credential_rows[credential_id]
        return len(doomed)

    async def use_credential_once(self, user_id: UUID, credential_id: UUID, at: datetime) -> bool:
        row = self.credential_rows.get(credential_id)
        if row is None or row.user_id != user_id or row.used_at is not None:
            return False
        self.credential_rows[credential_id] = replace(row, used_at=at, last_used_at=at)
        return True

    def _factor_updates(
        self, user_id: UUID, factor: SecondFactorUse | None, now: datetime
    ) -> dict[str, object] | None:
        if factor is None or factor.verified.user_id != user_id:
            return None
        credential = self.credential_rows.get(factor.verified.id)
        return factor.updates(credential, now) if credential is not None else None

    async def _record_factor(
        self, user_id: UUID, factor: SecondFactorUse, updates: dict[str, object], now: datetime
    ) -> None:
        if factor.verified.kind == "recovery_code":
            await self.use_credential_once(user_id, factor.verified.id, now)
        else:
            await self.update_credential(factor.verified.id, updates)

    # One-time links
    async def create_one_time(
        self,
        token_id: UUID,
        user_id: UUID,
        purpose: OneTimePurpose,
        token_hash: bytes,
        created_at: datetime,
        expires_at: datetime,
    ) -> None:
        if expires_at <= created_at or token_hash in self.one_time:
            raise ValueError("Invalid one-time token")
        self.one_time[token_hash] = (user_id, purpose, expires_at, None)

    async def consume_one_time(
        self, purpose: OneTimePurpose, token_hash: bytes, now: datetime
    ) -> UUID | None:
        entry = self.one_time.get(token_hash)
        if entry is None:
            return None
        user_id, stored_purpose, expires_at, used_at = entry
        if stored_purpose != purpose or used_at is not None or expires_at <= now:
            return None
        self.one_time[token_hash] = (user_id, stored_purpose, expires_at, now)
        return user_id

    # Slider challenges
    async def create_challenge(self, challenge: ChallengeRecord) -> None:
        if challenge.id in self.challenges:
            raise ValueError("Challenge id already exists")
        self.challenges[challenge.id] = (challenge, None)

    def _unused_challenge(
        self, challenge_id: UUID, binding_hash: bytes, now: datetime
    ) -> ChallengeRecord | None:
        entry = self.challenges.get(challenge_id)
        if entry is None:
            return None
        challenge, attempted = entry
        if (
            attempted
            or not compare_digest(challenge.binding_hash, binding_hash)
            or challenge.expires_at <= now
        ):
            return None
        return challenge

    async def take_challenge(
        self,
        challenge_id: UUID,
        binding_hash: bytes,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> ChallengeRecord | None:
        challenge = self._unused_challenge(challenge_id, binding_hash, now)
        if challenge is not None:
            self.challenges[challenge_id] = (challenge, now)
        return challenge

    async def finish_challenge(
        self, challenge_id: UUID, passed: bool, verdict: str, *, work: UnitOfWork | None = None
    ) -> None:
        if challenge_id in self.challenges:
            self.challenge_verdicts[challenge_id] = passed, verdict

    async def replace_with_email_challenge(
        self,
        challenge_id: UUID,
        replacement: ChallengeRecord,
        *,
        quota_key: str,
        quota_window: datetime,
        quota_limit: int,
    ) -> EmailChallengeResult:
        if replacement.gap_x != 0:
            raise ValueError("Email challenges require an empty slider position")
        challenge = self._unused_challenge(
            challenge_id, replacement.binding_hash, replacement.created_at
        )
        if challenge is None or challenge.gap_x == 0:
            return "unavailable"
        bucket = quota_key, quota_window
        hits = self.buckets.get(bucket, 0)
        if hits >= quota_limit:
            return "rate_limited"
        if replacement.id in self.challenges:
            raise ValueError("Challenge id already exists")
        self.buckets[bucket] = hits + 1
        self.challenges[challenge_id] = challenge, replacement.created_at
        self.challenge_verdicts[challenge_id] = False, "email_fallback"
        self.challenges[replacement.id] = replacement, None
        return "replaced"

    # Throttling
    async def hit(self, key: str, window_start: datetime) -> int:
        count = self.buckets.get((key, window_start), 0) + 1
        self.buckets[(key, window_start)] = count
        return count

    async def purge_expired(self, now: datetime) -> None:
        for challenge_id, (challenge, _) in list(self.challenges.items()):
            if challenge.expires_at < now:
                del self.challenges[challenge_id]
                self.challenge_verdicts.pop(challenge_id, None)
        self.passkey_challenges = {
            key: row for key, row in self.passkey_challenges.items() if row.expires_at > now
        }
        for key in [key for key in self.buckets if key[1] < now - timedelta(days=1)]:
            del self.buckets[key]


class InMemoryRegistrationStore:
    def __init__(
        self, users: InMemoryAuthStore, admin: InMemoryInstanceAdmin, events: InMemoryEventLog
    ) -> None:
        self._users = users
        self._admin = admin
        self._events = events

    async def register(
        self, draft: RegistrationDraft, *, work: UnitOfWork | None = None
    ) -> UserRecord:
        if work is not None and work.tenant is not None:
            raise InvalidUnitOfWork("Registration requires an unscoped unit of work")
        async with self._events._unit_of_work(None) as audit:
            policy = await self._admin.registration_policy()
            is_admin = not policy.has_admin
            invitation_hash = (
                draft.invitation_hash if policy.registration_mode == "invite" else None
            )
            if not is_admin:
                if policy.registration_mode == "closed":
                    raise RegistrationForbidden
                if policy.registration_mode == "invite" and (
                    invitation_hash is None
                    or self._admin._available_invite(invitation_hash) is None
                ):
                    raise RegistrationForbidden

            user = draft.account(is_admin=is_admin, mode=policy.registration_mode)
            verification_hash = (
                draft.verification_hash if user.status == "pending_verification" else None
            )
            self._users._check_new_user(user)
            if verification_hash in self._users.one_time:
                raise ValueError("Invalid one-time token")
            self._events._append_account_event(audit, user.id, "user.registered")
            if is_admin:
                await self._admin.claim_first_admin(user.id)
            elif invitation_hash is not None and not await self._admin.consume_invite(
                invitation_hash, user.id
            ):
                raise RegistrationForbidden
            await self._users.create_user(user)
            if verification_hash is not None:
                await self._users.create_one_time(
                    user.id,
                    user.id,
                    "verify_email",
                    verification_hash,
                    draft.now,
                    draft.verification_expires_at,
                )
            return user

    async def verify_registration_email(self, token_hash: bytes, now: datetime) -> bool:
        token = self._users.one_time.get(token_hash)
        if token is None:
            return False
        user_id, purpose, expires_at, used_at = token
        if purpose != "verify_email" or used_at is not None or expires_at <= now:
            return False
        async with self._events._unit_of_work(None) as audit:
            user = await self._users.user_by_id(user_id)
            if (
                user is None
                or user.status != "pending_verification"
                or self._users.one_time.get(token_hash) != token
            ):
                return False
            self._events._append_account_event(audit, user_id, "user.verified")
            await self._users.consume_one_time("verify_email", token_hash, now)
            await self._users.update_user(user_id, {"status": "active", "email_verified_at": now})
            return True


class InMemoryLoginStore:
    def __init__(self, auth: InMemoryAuthStore, events: InMemoryEventLog) -> None:
        self._auth = auth
        self._events = events

    async def user_by_login(self, login: str) -> UserRecord | None:
        return await self._auth.user_by_login(login)

    def _count(self, window: LoginWindow, key: str) -> int:
        return self._auth.buckets.get((key, window.started_at), 0)

    async def login_failures(self, window: LoginWindow, now: datetime) -> LoginThrottle:
        locked_since = max(
            (
                start
                for key, start in self._auth.buckets
                if key == window.identifier_lock_key and start > now - LOGIN_WINDOW
            ),
            default=None,
        )
        return LoginThrottle(
            self._count(window, window.ip_key),
            self._count(window, window.identifier_key),
            locked_since + LOGIN_WINDOW if locked_since is not None else None,
        )

    def _current_account(self, expected: UserRecord | None) -> UserRecord | None:
        current = self._auth.users.get(expected.id) if expected is not None else None
        if expected is None or current is None:
            return None
        if not compare_digest(current.password_hash.encode(), expected.password_hash.encode()):
            return None
        return current

    async def fail_login(
        self,
        window: LoginWindow,
        user: UserRecord | None,
        now: datetime,
        *,
        ip: ClientAddress,
        user_agent: str | None,
    ) -> LoginFailure:
        async with self._events._unit_of_work(None) as work:
            account = self._current_account(user)
            throttle = await self.login_failures(window, now)
            if (locked_until := throttle.locked_until(account, now)) is not None:
                return LoginFailure(throttle.ip_failures, locked_until=locked_until)

            ip_count = await self._auth.hit(window.ip_key, window.started_at)
            identifier_count = await self._auth.hit(window.identifier_key, window.started_at)
            if (
                account is None or account.status != "active"
            ) and identifier_count >= LOGIN_LOCK_AFTER:
                await self._auth.hit(window.identifier_lock_key, now)
            if account is None or account.status == "deleted":
                return LoginFailure(ip_count)
            metadata = login_audit(ip, user_agent)
            self._events._append_account_event(work, account.id, "login.failed", metadata)
            if account.status != "active":
                return LoginFailure(ip_count)

            count = await self._auth.hit(window.account_key(account.id), window.started_at)
            newly_locked = count >= LOGIN_LOCK_AFTER
            until = now + LOGIN_WINDOW if newly_locked else account.locked_until
            if newly_locked:
                self._events._append_account_event(work, account.id, "account.locked", metadata)
            self._auth.users[account.id] = replace(account, failed_logins=count, locked_until=until)
            return LoginFailure(ip_count, newly_locked)

    async def finish_login(
        self,
        window: LoginWindow,
        user: UserRecord,
        session: SessionRecord,
        *,
        challenge_passed: bool,
        replacement_hash: str | None,
        previous_token_hash: bytes | None,
    ) -> LoginCommit:
        now = session.created_at
        async with self._events._unit_of_work(None) as work:
            account = self._current_account(user)
            if (
                account is None
                or account.status != "active"
                or account.mfa_enabled != user.mfa_enabled
                or session.user_id != account.id
            ):
                return LoginCommit("stale")
            if account.locked_until is not None and account.locked_until > now:
                return LoginCommit("locked", locked_until=account.locked_until)
            if self._count(window, window.ip_key) >= LOGIN_IP_LIMIT:
                return LoginCommit("rate_limited")
            account_key = window.account_key(account.id)
            if (
                not challenge_passed
                and max(
                    self._count(window, account_key), self._count(window, window.identifier_key)
                )
                >= LOGIN_SLIDER_AFTER
            ):
                return LoginCommit("slider_required")

            new_browser = await self._persist_login(work, session, previous_token_hash)
            self._auth.users[account.id] = replace(
                account,
                failed_logins=0,
                locked_until=None,
                password_hash=account.password_hash
                if replacement_hash is None
                else replacement_hash,
            )
            self._auth.buckets.pop((window.identifier_key, window.started_at), None)
            self._auth.buckets.pop((account_key, window.started_at), None)
            return LoginCommit("created", new_browser=new_browser)

    async def _persist_login(
        self, work: _MemoryUnitOfWork, session: SessionRecord, previous_token_hash: bytes | None
    ) -> bool:
        user_id = session.user_id
        known_browser = session.browser_binding_hash is not None and any(
            item.user_id == user_id and item.browser_binding_hash == session.browser_binding_hash
            for item in self._auth.sessions.values()
        )
        previous = (
            await self._auth.session_by_token_hash(previous_token_hash)
            if previous_token_hash is not None
            else None
        )
        if previous is not None and previous.user_id == user_id and previous.revoked_at is None:
            self._events._append_account_event(
                work, user_id, "session.revoked", {"session_id": str(previous.id)}
            )
            await self._auth.revoke_session(user_id, previous.id, session.created_at)
        metadata = login_audit(session.client_ip, session.user_agent)
        metadata["new_browser"] = not known_browser
        self._events._append_account_event(work, user_id, "login.succeeded", metadata)
        self._events._append_account_event(
            work, user_id, "session.created", {"session_id": str(session.id)}
        )
        await self._auth.create_session(session)
        return not known_browser

    def _identity(self, session: SessionRecord, now: datetime) -> SessionIdentity | None:
        user = self._auth.users.get(session.user_id)
        if user is None or user.status != "active" or not session.active_at(now):
            return None
        return SessionIdentity(session, user.is_admin, user.mfa_enabled)

    async def active_session(self, token_hash: bytes, now: datetime) -> SessionIdentity | None:
        session = await self._auth.session_by_token_hash(token_hash)
        return self._identity(session, now) if session is not None else None

    async def touch_session(self, session_id: UUID, now: datetime) -> None:
        session = self._auth.sessions.get(session_id)
        if (
            session is None
            or session.mfa_pending
            or now - session.last_seen_at <= SESSION_TOUCH_INTERVAL
            or self._identity(session, now) is None
        ):
            return
        self._auth.sessions[session_id] = replace(
            session,
            last_seen_at=now,
            idle_expires_at=min(session.absolute_expires_at, now + SESSION_IDLE),
        )


class InMemoryAccountStore:
    def __init__(
        self,
        auth: InMemoryAuthStore,
        events: InMemoryEventLog,
        *,
        time_zones: Collection[str] = ("UTC",),
    ) -> None:
        self._auth = auth
        self._events = events
        self._time_zones = frozenset(time_zones)

    async def profile(self, user_id: UUID) -> AccountProfile | None:
        user = self._auth.users.get(user_id)
        if user is None or user.status != "active":
            return None
        settings = self._auth.profile_settings.get(user_id, {})
        return AccountProfile(
            user.id,
            user.username,
            user.email,
            user.email_verified_at,
            user.is_admin,
            user.mfa_enabled,
            settings.get("locale"),
            settings.get("time_zone"),
            self._auth.closing.get(user_id),
        )

    async def update_profile(
        self, user_id: UUID, changes: ProfileChanges, now: datetime
    ) -> AccountProfile | None:
        zone = changes.get("time_zone")
        if zone is not None and zone not in self._time_zones:
            raise UnknownTimeZone("Unknown time zone")
        if await self.profile(user_id) is None:
            return None
        self._auth.profile_settings.setdefault(user_id, {}).update(changes)
        return await self.profile(user_id)

    async def list_sessions(self, user_id: UUID, now: datetime) -> list[SessionRecord]:
        return await self._auth.list_sessions(user_id, now)

    async def revoke_session(self, user_id: UUID, session_id: UUID, now: datetime) -> bool:
        async with self._events._unit_of_work(None) as work:
            session = self._auth.sessions.get(session_id)
            if session is None or session.user_id != user_id or not session.active_at(now):
                return False
            self._events._append_account_event(
                work, user_id, "session.revoked", {"session_id": str(session.id)}
            )
            await self._auth.revoke_session(user_id, session_id, now)
            return True

    async def revoke_all_sessions(
        self, user_id: UUID, now: datetime, *, keep: UUID | None = None
    ) -> int:
        async with self._events._unit_of_work(None) as work:
            return await self._revoke_live_sessions(work, user_id, now, keep=keep)

    async def _revoke_live_sessions(
        self, work: _MemoryUnitOfWork, user_id: UUID, now: datetime, *, keep: UUID | None
    ) -> int:
        sessions = await self._auth.list_sessions(user_id, now)
        revoked = [session for session in sessions if session.id != keep]
        for session in revoked:
            self._events._append_account_event(
                work, user_id, "session.revoked", {"session_id": str(session.id)}
            )
        for session in revoked:
            await self._auth.revoke_session(user_id, session.id, now)
        return len(revoked)


class InMemoryAccountClosure:
    def __init__(self, auth: InMemoryAuthStore, events: InMemoryEventLog) -> None:
        self._auth = auth
        self._events = events
        self.sole_group_owners: set[UUID] = set()
        self.files: dict[UUID, list[str]] = {}

    async def request(self, ctx: TenantContext, at: datetime, now: datetime) -> ClosureOutcome:
        users = self._auth.users
        user = users.get(ctx.user_id)
        if user is None or user.status != "active":
            return "unavailable"
        if user.is_admin and not any(
            other.is_admin and other.status == "active" and other.id not in self._auth.closing
            for other in users.values()
            if other.id != user.id
        ):
            return "last_admin"
        if user.id in self.sole_group_owners:
            return "group_owner"
        self._auth.closing[user.id] = at
        await self._events.append(ctx, account_event(user.id, "user.deletion_requested"))
        return "scheduled"

    async def cancel(self, ctx: TenantContext, now: datetime) -> bool:
        user = self._auth.users.get(ctx.user_id)
        if user is None or user.status != "active" or user.id not in self._auth.closing:
            return False
        del self._auth.closing[user.id]
        await self._events.append(ctx, account_event(user.id, "user.deletion_cancelled"))
        return True

    async def due(self, now: datetime) -> list[UUID]:
        closing = self._auth.closing
        return sorted((key for key, at in closing.items() if at <= now), key=closing.__getitem__)

    async def close(self, user_id: UUID, now: datetime) -> list[str]:
        self._auth.users[user_id] = replace(self._auth.users[user_id], status="deleted")
        for key in [k for k, s in self._auth.sessions.items() if s.user_id == user_id]:
            del self._auth.sessions[key]
        return self.files.get(user_id, [])

    async def purge(self, user_id: UUID, now: datetime) -> None:
        del self._auth.users[user_id]
        del self._auth.closing[user_id]


class InMemoryRecoveryStore:
    def __init__(self, auth: InMemoryAuthStore, events: InMemoryEventLog) -> None:
        self._auth = auth
        self._events = events
        self._sessions = InMemoryAccountStore(auth, events)

    def _step_up(self, user_id: UUID, session_id: UUID, now: datetime) -> RecoveryStatus:
        session = self._auth.sessions.get(session_id)
        if (
            session is None
            or session.user_id != user_id
            or session.mfa_pending
            or not session.active_at(now)
        ):
            return "unauthenticated"
        return "done" if recent_step_up(session.step_up_at, now) else "step_up_required"

    async def issue_reset(self, user: UserRecord, link: RecoveryLink) -> bool:
        async with self._events._unit_of_work(None):
            if not same_account_credentials(self._auth.users.get(user.id), user):
                return False
            if link.token_hash in self._auth.pending_emails:
                raise ValueError("Duplicate one-time token")
            await self._auth.create_one_time(
                link.id, user.id, "reset_password", link.token_hash, link.issued_at, link.expires_at
            )
            return True

    async def reset_account(self, token_hash: bytes, now: datetime) -> UserRecord | None:
        entry = self._auth.one_time.get(token_hash)
        if entry is None:
            return None
        user_id, purpose, expires_at, used_at = entry
        if purpose != "reset_password" or expires_at <= now or used_at is not None:
            return None
        account = self._auth.users.get(user_id)
        return account if account is not None and account.status == "active" else None

    async def reset_password(
        self,
        user: UserRecord,
        token_hash: bytes,
        password_hash: str,
        now: datetime,
        *,
        factor: SecondFactorUse | None,
    ) -> RecoveryStatus:
        async with self._events._unit_of_work(None) as work:
            account = await self.reset_account(token_hash, now)
            if account is None or not same_account_credentials(account, user):
                return "not_found"
            updates = None
            if account.mfa_enabled:
                updates = self._auth._factor_updates(user.id, factor, now)
                if updates is None:
                    return "mfa_required"
            await self._save_password(
                work, user.id, password_hash, now, keep=None, audit="password.reset"
            )
            if factor is not None and updates is not None:
                await self._auth._record_factor(user.id, factor, updates, now)
            return "done"

    async def change_password(
        self, user: UserRecord, session_id: UUID, password_hash: str, now: datetime
    ) -> RecoveryStatus:
        async with self._events._unit_of_work(None) as work:
            if not same_account_credentials(self._auth.users.get(user.id), user):
                return "unauthenticated"
            step = self._step_up(user.id, session_id, now)
            if step != "done":
                return step
            await self._save_password(
                work, user.id, password_hash, now, keep=session_id, audit="password.changed"
            )
            return "done"

    async def _save_password(
        self,
        work: _MemoryUnitOfWork,
        user_id: UUID,
        password_hash: str,
        now: datetime,
        *,
        keep: UUID | None,
        audit: AccountEventType,
    ) -> None:
        self._events._append_account_event(work, user_id, audit)
        await self._sessions._revoke_live_sessions(work, user_id, now, keep=keep)
        self._auth.users[user_id] = replace(
            self._auth.users[user_id],
            password_hash=password_hash,
            failed_logins=0,
            locked_until=None,
        )
        self._invalidate_links(user_id, now)

    def _invalidate_pending_emails(self, user_id: UUID, now: datetime) -> None:
        for digest, entry in self._auth.pending_emails.items():
            if entry.user_id == user_id and entry.used_at is None:
                self._auth.pending_emails[digest] = replace(entry, used_at=now)

    def _invalidate_links(self, user_id: UUID, now: datetime) -> None:
        self._invalidate_pending_emails(user_id, now)
        for digest, (owner, purpose, expires_at, used_at) in self._auth.one_time.items():
            if owner == user_id and purpose == "reset_password" and used_at is None:
                self._auth.one_time[digest] = owner, purpose, expires_at, now

    def _check_email_available(self, email: str) -> None:
        if any(user.email.casefold() == email.casefold() for user in self._auth.users.values()):
            raise DuplicateUser("email")

    async def begin_email_change(
        self, user_id: UUID, session_id: UUID, email: str, link: RecoveryLink
    ) -> RecoveryStatus:
        async with self._events._unit_of_work(None):
            current = self._auth.users.get(user_id)
            if current is None or current.status != "active":
                return "unauthenticated"
            step = self._step_up(user_id, session_id, link.issued_at)
            if step != "done":
                return step
            self._check_email_available(email)
            if (
                link.token_hash in self._auth.one_time
                or link.token_hash in self._auth.pending_emails
            ):
                raise ValueError("Duplicate one-time token")
            self._invalidate_pending_emails(user_id, link.issued_at)
            self._auth.pending_emails[link.token_hash] = _PendingEmail(user_id, email, link)
            return "done"

    async def confirm_email_change(self, token_hash: bytes, now: datetime) -> bool:
        async with self._events._unit_of_work(None) as work:
            pending = self._auth.pending_emails.get(token_hash)
            if pending is None or not pending.usable_at(now):
                return False
            account = self._auth.users.get(pending.user_id)
            if account is None or account.status != "active":
                return False
            self._check_email_available(pending.email)
            self._events._append_account_event(work, pending.user_id, "email.changed")
            self._auth.users[pending.user_id] = replace(
                account, email=pending.email, email_verified_at=now
            )
            self._invalidate_links(pending.user_id, now)
            return True


class InMemoryMfaStore:
    def __init__(
        self, auth: InMemoryAuthStore, admin: InMemoryInstanceAdmin, events: InMemoryEventLog
    ) -> None:
        self._auth = auth
        self._admin = admin
        self._events = events
        self._logins = InMemoryLoginStore(auth, events)

    def _session(
        self,
        user_id: UUID,
        session_id: UUID,
        now: datetime,
        *,
        pending: bool = False,
        recent: bool = False,
    ) -> tuple[UserRecord, SessionRecord] | MfaResult:
        account = self._auth.users.get(user_id)
        session = self._auth.sessions.get(session_id)
        if (
            account is None
            or account.status != "active"
            or session is None
            or session.user_id != user_id
            or session.mfa_pending != pending
            or not session.active_at(now)
        ):
            return "unauthenticated"
        if recent and not recent_step_up(session.step_up_at, now):
            return "step_up_required"
        return account, session

    async def begin_totp(
        self, session_id: UUID, pending: CredentialRecord, now: datetime
    ) -> MfaResult:
        async with self._events._unit_of_work(None):
            context = self._session(pending.user_id, session_id, now, recent=True)
            if isinstance(context, str):
                return context
            rows = await self._auth.credentials(pending.user_id, "totp")
            if any(row.confirmed_at is not None for row in rows):
                return "already_exists"
            await self._auth.delete_credentials(pending.user_id, "totp")
            await self._auth.add_credential(pending)
            return "done"

    async def pending_totp(
        self, user_id: UUID, session_id: UUID, now: datetime
    ) -> CredentialRecord | None:
        rows = await self._auth.credentials(user_id, "totp")
        return next((row for row in reversed(rows) if valid_totp_setup(row, session_id, now)), None)

    async def confirm_totp(
        self,
        previous_id: UUID,
        replacement: SessionRecord,
        pending: CredentialRecord,
        step: int,
        recovery_codes: tuple[CredentialRecord, ...],
    ) -> MfaResult:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._events._unit_of_work(None) as work:
            context = self._session(user_id, previous_id, now, recent=True)
            if isinstance(context, str):
                return context
            account, _ = context
            row = self._auth.credential_rows.get(pending.id)
            if (
                row is None
                or row.user_id != user_id
                or not same_totp_setup(row, pending, previous_id, now, step)
            ):
                return "not_found"
            self._events._append_account_event(
                work, user_id, "credential.added", {"credential_id": str(pending.id)}
            )
            await self._auth.update_credential(
                pending.id,
                {"confirmed_at": now, "last_used_at": now, "public_data": {"last_step": step}},
            )
            self._auth.users[user_id] = replace(account, mfa_enabled=True)
            await self._replace_codes(work, user_id, recovery_codes)
            await self._rotate(work, previous_id, replacement, all_sessions=True)
            return "done"

    async def _has_factor(
        self, user_id: UUID, kind: CredentialKind, *, exclude: UUID | None = None
    ) -> bool:
        return any(
            row.confirmed_at is not None and row.id != exclude
            for row in await self._auth.credentials(user_id, kind)
        )

    async def disable_totp(self, previous_id: UUID, replacement: SessionRecord) -> MfaResult:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._events._unit_of_work(None) as work:
            context = self._session(user_id, previous_id, now, recent=True)
            if isinstance(context, str):
                return context
            account, _ = context
            rows = await self._auth.credentials(user_id, "totp")
            confirmed = [row for row in rows if row.confirmed_at is not None]
            if not confirmed:
                return "not_found"
            has_passkey = await self._has_factor(user_id, "passkey")
            policy = await self._admin.registration_policy()
            if not has_passkey and requires_mfa(policy.mfa_required, is_admin=account.is_admin):
                return "required"
            for row in confirmed:
                self._events._append_account_event(
                    work, user_id, "credential.removed", {"credential_id": str(row.id)}
                )
            await self._auth.delete_credentials(user_id, "totp")
            if not has_passkey:
                await self._replace_codes(work, user_id, ())
            self._auth.users[user_id] = replace(account, mfa_enabled=has_passkey)
            await self._rotate(work, previous_id, replacement, all_sessions=True)
            return "done"

    async def _replace_codes(
        self, work: _MemoryUnitOfWork, user_id: UUID, codes: tuple[CredentialRecord, ...]
    ) -> None:
        if await self._auth.delete_credentials(user_id, "recovery_code"):
            self._events._append_account_event(work, user_id, "credential.removed")
        for credential in codes:
            await self._auth.add_credential(credential)
        if codes:
            self._events._append_account_event(work, user_id, "credential.added")

    async def regenerate_recovery_codes(
        self,
        user_id: UUID,
        session_id: UUID,
        recovery_codes: tuple[CredentialRecord, ...],
        now: datetime,
    ) -> MfaResult:
        async with self._events._unit_of_work(None) as work:
            context = self._session(user_id, session_id, now, recent=True)
            if isinstance(context, str):
                return context
            account, _ = context
            if not account.mfa_enabled or not (
                await self._has_factor(user_id, "totp")
                or await self._has_factor(user_id, "passkey")
            ):
                return "mfa_required"
            await self._replace_codes(work, user_id, recovery_codes)
            return "done"

    async def complete_mfa(
        self, previous_id: UUID, replacement: SessionRecord, factor: SecondFactorUse
    ) -> MfaResult:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._events._unit_of_work(None) as work:
            context = self._session(user_id, previous_id, now, pending=True)
            if isinstance(context, str):
                return context
            account, _ = context
            updates = self._auth._factor_updates(user_id, factor, now)
            if not account.mfa_enabled or updates is None:
                return "unauthenticated"
            await self._rotate(work, previous_id, replacement, all_sessions=False)
            await self._auth._record_factor(user_id, factor, updates, now)
            return "done"

    async def step_up(
        self, previous_id: UUID, replacement: SessionRecord, proof: StepUpProof
    ) -> bool:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._events._unit_of_work(None) as work:
            context = self._session(user_id, previous_id, now)
            if isinstance(context, str):
                return False
            account, _ = context
            if isinstance(proof, UserRecord):
                if not same_account_credentials(account, proof):
                    return False
                await self._rotate(work, previous_id, replacement, all_sessions=False)
                return True
            updates = self._auth._factor_updates(user_id, proof, now)
            if not account.mfa_enabled or updates is None:
                return False
            await self._rotate(work, previous_id, replacement, all_sessions=False)
            await self._auth._record_factor(user_id, proof, updates, now)
            return True

    async def issue_passkey_challenge(self, challenge: PasskeyChallenge, now: datetime) -> None:
        self._auth.passkey_challenges = {
            key: row for key, row in self._auth.passkey_challenges.items() if row.expires_at > now
        }
        self._auth.passkey_challenges[challenge.id] = challenge

    async def take_passkey_challenge(
        self, challenge_id: UUID, purpose: PasskeyPurpose, binding: bytes, now: datetime
    ) -> bytes | None:
        challenge = self._auth.passkey_challenges.get(challenge_id)
        if (
            challenge is None
            or challenge.purpose != purpose
            or challenge.expires_at <= now
            or not compare_digest(challenge.binding_hash, binding)
        ):
            return None
        del self._auth.passkey_challenges[challenge_id]
        return challenge.challenge_hash

    async def passkey_by_external_id(self, external_id: str) -> CredentialRecord | None:
        return next(
            (
                row
                for row in self._auth.credential_rows.values()
                if row.kind == "passkey"
                and row.confirmed_at is not None
                and row.public_data.get("credential_id") == external_id
            ),
            None,
        )

    async def add_passkey(
        self,
        previous_id: UUID,
        replacement: SessionRecord,
        credential: CredentialRecord,
        recovery_codes: tuple[CredentialRecord, ...],
    ) -> tuple[MfaResult, bool]:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._events._unit_of_work(None) as work:
            context = self._session(user_id, previous_id, now, recent=True)
            if isinstance(context, str):
                return context, False
            account, _ = context
            external_id = credential.public_data.get("credential_id")
            if (
                credential.user_id != user_id
                or credential.kind != "passkey"
                or credential.confirmed_at is None
                or not isinstance(external_id, str)
            ):
                return "unauthenticated", False
            if await self.passkey_by_external_id(external_id) is not None:
                return "already_exists", False
            self._events._append_account_event(
                work, user_id, "credential.added", {"credential_id": str(credential.id)}
            )
            await self._auth.add_credential(credential)
            first_factor = not account.mfa_enabled
            if first_factor:
                self._auth.users[user_id] = replace(account, mfa_enabled=True)
                await self._replace_codes(work, user_id, recovery_codes)
            await self._rotate(work, previous_id, replacement, all_sessions=True)
            return "done", first_factor

    async def remove_passkey(
        self, previous_id: UUID, replacement: SessionRecord, credential_id: UUID
    ) -> MfaResult:
        user_id, now = replacement.user_id, replacement.created_at
        async with self._events._unit_of_work(None) as work:
            context = self._session(user_id, previous_id, now, recent=True)
            if isinstance(context, str):
                return context
            account, _ = context
            credential = self._auth.credential_rows.get(credential_id)
            if (
                credential is None
                or credential.user_id != user_id
                or credential.kind != "passkey"
                or credential.confirmed_at is None
            ):
                return "not_found"
            has_factor = await self._has_factor(
                user_id, "passkey", exclude=credential_id
            ) or await self._has_factor(user_id, "totp")
            if not has_factor:
                policy = await self._admin.registration_policy()
                if requires_mfa(policy.mfa_required, is_admin=account.is_admin):
                    return "required"
            self._events._append_account_event(
                work, user_id, "credential.removed", {"credential_id": str(credential_id)}
            )
            if not has_factor:
                await self._replace_codes(work, user_id, ())
                self._auth.users[user_id] = replace(account, mfa_enabled=False)
            del self._auth.credential_rows[credential_id]
            await self._rotate(work, previous_id, replacement, all_sessions=True)
            return "done"

    async def finish_passkey_login(
        self, assertion: PasskeyAssertion, session: SessionRecord, previous_token_hash: bytes | None
    ) -> PasskeyLoginCommit:
        user_id, now = session.user_id, session.created_at
        async with self._events._unit_of_work(None) as work:
            account = self._auth.users.get(user_id)
            current = self._auth.credential_rows.get(assertion.credential.id)
            if (
                account is None
                or account.status != "active"
                or not account.mfa_enabled
                or (account.locked_until is not None and account.locked_until > now)
                or current is None
                or current.user_id != user_id
            ):
                return PasskeyLoginCommit("rejected")
            previous = assertion.previous_counter(current)
            if previous is None:
                return PasskeyLoginCommit("rejected")
            if assertion.counter_rejected(previous):
                self._events._append_account_event(
                    work, user_id, "credential.counter_rejected", {"credential_id": str(current.id)}
                )
                return PasskeyLoginCommit("counter_rejected", account.email)
            new_browser = await self._logins._persist_login(work, session, previous_token_hash)
            await self._auth.update_credential(
                current.id,
                {
                    "public_data": {**current.public_data, "sign_count": assertion.sign_count},
                    "last_used_at": now,
                },
            )
            return PasskeyLoginCommit("created", account.email if new_browser else None)

    async def _rotate(
        self,
        work: _MemoryUnitOfWork,
        previous_id: UUID,
        replacement: SessionRecord,
        *,
        all_sessions: bool,
    ) -> None:
        user_id, now = replacement.user_id, replacement.created_at
        sessions = await self._auth.list_sessions(user_id, now)
        targets = [session.id for session in sessions if all_sessions or session.id == previous_id]
        for session_id in targets:
            self._events._append_account_event(
                work, user_id, "session.revoked", {"session_id": str(session_id)}
            )
        self._events._append_account_event(
            work, user_id, "session.created", {"session_id": str(replacement.id)}
        )
        for session_id in targets:
            await self._auth.revoke_session(user_id, session_id, now)
        await self._auth.create_session(replacement)


class InMemoryTokenStore:
    def __init__(
        self,
        auth: InMemoryAuthStore,
        admin: InMemoryInstanceAdmin,
        events: InMemoryEventLog,
        *,
        writable_scope_ids: Collection[str] = (),
    ) -> None:
        self._auth = auth
        self._admin = admin
        self._events = events
        self._mfa = InMemoryMfaStore(auth, admin, events)
        self._scopes = frozenset(writable_scope_ids)
        self._rows: dict[UUID, tuple[UUID, TokenDraft]] = {}
        self._denied: set[tuple[UUID, str, datetime]] = set()

    @asynccontextmanager
    async def _write(
        self, tenant: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is None:
            async with self._events.unit_of_work(tenant) as owned:
                yield owned
        else:
            yield self._events._check_unit(tenant, work)

    async def resolve_token_prefix(self, prefix: str) -> TokenLookup | None:
        for owner, draft in self._rows.values():
            if draft.info.prefix == prefix:
                return TokenLookup(
                    draft.info.id,
                    owner,
                    draft.secret_hash,
                    draft.key_id,
                    draft.info.expires_at,
                    draft.info.revoked_at,
                    "personal",
                )
        return None

    def _owned(self, tenant: TenantContext, token_id: UUID) -> TokenDraft | None:
        row = self._rows.get(token_id)
        return row[1] if row is not None and row[0] == tenant.user_id else None

    async def authorize_token(
        self, tenant: TenantContext, token_id: UUID, now: datetime
    ) -> TokenAuthorization | None:
        token = self._owned(tenant, token_id)
        account = self._auth.users.get(tenant.user_id)
        if (
            token is None
            or token.info.revoked_at is not None
            or token.info.expires_at <= now
            or account is None
            or account.status != "active"
        ):
            return None
        policy = await self._admin.registration_policy()
        if not account.mfa_enabled and requires_mfa(policy.mfa_required, is_admin=account.is_admin):
            return None
        return TokenAuthorization(
            tuple(grant for _, grant in token.grants), token.info.last_used_at
        )

    async def list_tokens(
        self, tenant: TenantContext, *, before: UUID | None, limit: int
    ) -> list[TokenListing]:
        validate_scope_limit(limit)
        tokens = [
            draft
            for owner, draft in self._rows.values()
            if owner == tenant.user_id and (before is None or draft.info.id < before)
        ]
        tokens.sort(key=lambda row: row.info.id, reverse=True)
        return [
            TokenListing(item.info, tuple(g for _, g in item.grants)) for item in tokens[:limit]
        ]

    async def create_token(
        self, tenant: TenantContext, draft: TokenDraft, *, work: UnitOfWork | None = None
    ) -> TokenWriteResult:
        owner, info = tenant.user_id, draft.info
        async with self._write(tenant, work) as unit:
            browser = self._mfa._session(owner, draft.session_id, info.created_at, recent=True)
            if isinstance(browser, str):
                return "step_up_required" if browser == "step_up_required" else "unauthenticated"
            scopes = draft.writable_scopes(tenant)
            if scopes is None or not scopes.issubset(self._scopes):
                return "scope_forbidden"
            if await self.resolve_token_prefix(info.prefix) is not None:
                return "prefix_conflict"
            await self._events.append(
                tenant, account_event(owner, "token.created", {"token_id": str(info.id)}), uow=unit
            )
            self._rows[info.id] = (owner, draft)
            unit.undo.append(lambda: self._rows.__delitem__(info.id))
            return "done"

    async def revoke_token(
        self,
        tenant: TenantContext,
        token_id: UUID,
        session_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> TokenWriteResult:
        owner = tenant.user_id
        async with self._write(tenant, work) as unit:
            if isinstance(self._mfa._session(owner, session_id, now), str):
                return "unauthenticated"
            draft = self._owned(tenant, token_id)
            if draft is None or draft.info.revoked_at is not None:
                return "not_found"
            await self._events.append(
                tenant, account_event(owner, "token.revoked", {"token_id": str(token_id)}), uow=unit
            )
            self._rows[token_id] = (owner, replace(draft, info=replace(draft.info, revoked_at=now)))
            unit.undo.append(lambda: self._rows.__setitem__(token_id, (owner, draft)))
            return "done"

    async def touch_token(self, tenant: TenantContext, token_id: UUID, now: datetime) -> None:
        draft = self._owned(tenant, token_id)
        if (
            draft is not None
            and draft.info.revoked_at is None
            and draft.info.expires_at > now
            and (
                draft.info.last_used_at is None
                or now - draft.info.last_used_at >= TOKEN_TOUCH_INTERVAL
            )
        ):
            self._rows[token_id] = (
                tenant.user_id,
                replace(draft, info=replace(draft.info, last_used_at=now)),
            )

    async def record_access_denied(
        self, tenant: TenantContext, token_id: UUID, event: EventDraft, now: datetime
    ) -> None:
        key = (token_id, str(event.payload["reason"]), now.replace(second=0, microsecond=0))
        async with self._write(tenant, None) as unit:
            if key in self._denied or self._owned(tenant, token_id) is None:
                return
            await self._events.append(tenant, event, uow=unit)
            self._denied.add(key)
            unit.undo.append(lambda: self._denied.remove(key))


class InMemoryManagementStore:
    def __init__(
        self,
        auth: InMemoryAuthStore,
        instance: InMemoryInstanceAdmin,
        events: InMemoryEventLog,
        tokens: InMemoryTokenStore,
    ) -> None:
        self._auth = auth
        self._instance = instance
        self._events = events
        self._tokens = tokens
        self._mfa = InMemoryMfaStore(auth, instance, events)
        self._deleted: dict[UUID, datetime] = {}

    @asynccontextmanager
    async def _write(
        self, actor: AdminSession, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        async with self._tokens._write(actor.tenant, work) as owned:
            await self._authorized(actor, recent=True)
            yield owned

    async def _authorized(self, actor: AdminSession, *, recent: bool = False) -> None:
        identity = self._mfa._session(
            actor.tenant.user_id, actor.session_id, actor.now, recent=recent
        )
        if isinstance(identity, str):
            raise ManagementDenied(
                "step_up_required" if identity == "step_up_required" else "unauthenticated"
            )
        user, _ = identity
        if not user.is_admin:
            raise ManagementDenied("forbidden")
        if not user.mfa_enabled and requires_mfa(
            (await self._instance.registration_policy()).mfa_required, is_admin=True
        ):
            raise ManagementDenied("mfa_required")

    async def _audit(
        self,
        unit: _MemoryUnitOfWork,
        actor: AdminSession,
        event: str,
        data: Mapping[str, JsonValue],
    ) -> None:
        await self._events.append(
            actor.tenant, management_event(actor.tenant.user_id, event, data), uow=unit
        )

    async def settings(self, actor: AdminSession) -> RegistrationPolicy:
        await self._authorized(actor)
        return await self._instance.registration_policy()

    async def update_settings(
        self,
        actor: AdminSession,
        version: int,
        changes: Mapping[str, str],
        *,
        work: UnitOfWork | None = None,
    ) -> RegistrationPolicy:
        async with self._write(actor, work) as unit:
            previous = self._instance._settings.copy()
            updated = await self._instance.update_settings(version, changes)
            if updated is None:
                raise ManagementDenied("version_conflict")

            def restore() -> None:
                self._instance._settings = previous
                self._instance._version = version

            unit.undo.append(restore)
            await self._audit(
                unit, actor, "instance.settings_changed", {"settings_version": updated}
            )
            return await self._instance.registration_policy()

    async def list_invites(
        self, actor: AdminSession, limit: int, before: UUID | None
    ) -> list[Invite]:
        await self._authorized(actor)
        validate_scope_limit(limit)
        matching = [
            invite
            for invite in self._instance._invites.values()
            if before is None or invite.id < before
        ]
        return sorted(matching, key=lambda row: row.id, reverse=True)[:limit]

    async def issue_invite(
        self,
        actor: AdminSession,
        invite_id: UUID,
        code_hash: bytes,
        expires_at: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Invite:
        async with self._write(actor, work) as unit:
            await self._instance.issue_invite(
                invite_id, code_hash, actor.tenant.user_id, expires_at
            )

            def restore() -> None:
                del self._instance._invites[invite_id]
                del self._instance._hashes[code_hash]

            unit.undo.append(restore)
            await self._audit(
                unit, actor, "registration.invite_issued", {"invitation_id": str(invite_id)}
            )
            return self._instance._invites[invite_id]

    async def revoke_invite(
        self, actor: AdminSession, invite_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._write(actor, work) as unit:
            original = self._instance._invites.get(invite_id)
            if original is None or not await self._instance.revoke_invite(invite_id):
                raise ManagementDenied("not_found")
            unit.undo.append(lambda: self._instance._invites.__setitem__(invite_id, original))
            await self._audit(
                unit, actor, "registration.invite_revoked", {"invitation_id": str(invite_id)}
            )

    async def list_users(
        self, actor: AdminSession, limit: int, before: UUID | None, status: UserStatus | None
    ) -> list[ManagedUser]:
        await self._authorized(actor)
        validate_scope_limit(limit)
        matching = [
            user
            for user in self._auth.users.values()
            if (before is None or user.id < before) and (status is None or user.status == status)
        ]
        rows = sorted(matching, key=lambda row: row.id, reverse=True)[:limit]
        seen: dict[UUID, datetime] = {}
        for session in self._auth.sessions.values():
            seen[session.user_id] = max(
                session.last_seen_at, seen.get(session.user_id, session.last_seen_at)
            )
        return [
            ManagedUser.from_account(user, self._deleted.get(user.id), seen.get(user.id))
            for user in rows
        ]

    async def create_user(
        self, actor: AdminSession, user: UserRecord, *, work: UnitOfWork | None = None
    ) -> ManagedUser:
        if user.is_admin or user.status != "active":
            raise ManagementDenied("forbidden")
        async with self._write(actor, work) as unit:
            await self._auth.create_user(user)
            unit.undo.append(lambda: self._auth.users.__delitem__(user.id))
            await self._audit(unit, actor, "user.registered", {"user_id": str(user.id)})
            return ManagedUser.from_account(user)

    def _retire_access(
        self, unit: _MemoryUnitOfWork, user_id: UUID, now: datetime, *, reset_mfa: bool
    ) -> None:
        sessions = {key: row for key, row in self._auth.sessions.items() if row.user_id == user_id}
        links = {key: row for key, row in self._auth.one_time.items() if row[0] == user_id}
        tokens = {key: row for key, row in self._tokens._rows.items() if row[0] == user_id}
        credentials = {
            key: row
            for key, row in self._auth.credential_rows.items()
            if reset_mfa and row.user_id == user_id
        }

        def restore() -> None:
            self._auth.sessions.update(sessions)
            self._auth.one_time.update(links)
            self._tokens._rows.update(tokens)
            self._auth.credential_rows.update(credentials)

        unit.undo.append(restore)
        for session_id, session in sessions.items():
            if session.revoked_at is None:
                self._auth.sessions[session_id] = replace(session, revoked_at=now)
        for link_hash, (owner, purpose, expires, used) in links.items():
            if used is None:
                self._auth.one_time[link_hash] = (owner, purpose, expires, now)
        for token_id, (owner, token) in tokens.items():
            if token.info.revoked_at is None:
                self._tokens._rows[token_id] = (
                    owner,
                    replace(token, info=replace(token.info, revoked_at=now)),
                )
        for credential_id in credentials:
            del self._auth.credential_rows[credential_id]

    async def change_user(
        self,
        actor: AdminSession,
        user_id: UUID,
        action: ManagementAction,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        async with self._write(actor, work) as unit:
            user = check_managed_user(self._auth.users.get(user_id), actor.tenant.user_id, action)
            change = account_change(user, action)
            if change.retire_access:
                self._retire_access(unit, user_id, actor.now, reset_mfa=action == "reset_mfa")
            self._auth.users[user_id] = replace(
                user,
                status=change.status,
                approved_at=actor.now if action == "approve" else user.approved_at,
                mfa_enabled=False if action == "reset_mfa" else user.mfa_enabled,
                is_admin=change.is_admin,
            )
            unit.undo.append(lambda: self._auth.users.__setitem__(user_id, user))
            if action == "delete":
                self._deleted[user_id] = actor.now
                unit.undo.append(lambda: self._deleted.__delitem__(user_id))
            await self._audit(unit, actor, change.event, {"user_id": str(user_id)})

    async def issue_reset(
        self,
        actor: AdminSession,
        user_id: UUID,
        link: RecoveryLink,
        *,
        work: UnitOfWork | None = None,
    ) -> str:
        async with self._write(actor, work) as unit:
            user = check_managed_user(self._auth.users.get(user_id))
            if user.status != "active":
                raise ManagementDenied("state_conflict")
            previous = {
                key: row
                for key, row in self._auth.one_time.items()
                if row[0] == user_id and row[1] == "reset_password" and row[3] is None
            }
            await self._auth.create_one_time(
                link.id, user_id, "reset_password", link.token_hash, link.issued_at, link.expires_at
            )
            for key, (owner, purpose, expires, _) in previous.items():
                self._auth.one_time[key] = (owner, purpose, expires, actor.now)

            def restore() -> None:
                del self._auth.one_time[link.token_hash]
                self._auth.one_time.update(previous)

            unit.undo.append(restore)
            await self._audit(unit, actor, "password.reset_link_issued", {"user_id": str(user_id)})
            return user.email
