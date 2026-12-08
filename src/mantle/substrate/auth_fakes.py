"""In-memory authentication store with the same rules as the PostgreSQL implementation."""

from dataclasses import replace
from datetime import datetime, timedelta
from hmac import compare_digest
from typing import Any, cast
from uuid import UUID

from .auth_protocol import (
    CREDENTIAL_UPDATABLE,
    SESSION_UPDATABLE,
    USER_UPDATABLE,
    ChallengeRecord,
    CredentialKind,
    CredentialRecord,
    DuplicateUser,
    OneTimePurpose,
    SessionRecord,
    UserRecord,
    check_fields,
)


class InMemoryAuthStore:
    def __init__(self) -> None:
        self.users: dict[UUID, UserRecord] = {}
        self.sessions: dict[UUID, SessionRecord] = {}
        self.credential_rows: dict[UUID, CredentialRecord] = {}
        self.one_time: dict[bytes, tuple[UUID, OneTimePurpose, datetime, datetime | None]] = {}
        self.challenges: dict[UUID, tuple[ChallengeRecord, datetime | None]] = {}
        self.challenge_verdicts: dict[UUID, tuple[bool, str]] = {}
        self.buckets: dict[tuple[str, datetime], int] = {}

    # Users
    async def create_user(self, user: UserRecord) -> None:
        for existing in self.users.values():
            if existing.username.casefold() == user.username.casefold():
                raise DuplicateUser("username")
            if existing.email.casefold() == user.email.casefold():
                raise DuplicateUser("email")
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

    async def take_challenge(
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
        self.challenges[challenge_id] = (challenge, now)
        return challenge

    async def finish_challenge(self, challenge_id: UUID, passed: bool, verdict: str) -> None:
        if challenge_id in self.challenges:
            self.challenge_verdicts[challenge_id] = passed, verdict

    async def replace_with_email_challenge(
        self, challenge_id: UUID, replacement: ChallengeRecord
    ) -> bool:
        if replacement.gap_x != 0:
            raise ValueError("Email challenges require an empty slider position")
        entry = self.challenges.get(challenge_id)
        if entry is None or entry[0].gap_x == 0:
            return False
        if replacement.id in self.challenges:
            raise ValueError("Challenge id already exists")
        consumed = await self.take_challenge(
            challenge_id, replacement.binding_hash, replacement.created_at
        )
        if consumed is None:
            return False
        self.challenge_verdicts[challenge_id] = False, "email_fallback"
        self.challenges[replacement.id] = replacement, None
        return True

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
        for key in [key for key in self.buckets if key[1] < now - timedelta(days=1)]:
            del self.buckets[key]
