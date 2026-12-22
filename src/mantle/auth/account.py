"""Self-service account preferences and browser session management."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from hmac import compare_digest
from uuid import UUID

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.principal import Principal
from mantle.core.protocol import Clock
from mantle.substrate.auth_protocol import (
    AccountClosureStore,
    AccountProfile,
    AccountStore,
    ProfileChanges,
    UnknownTimeZone,
    client_network,
)

from .sessions import authentication_required, browser_session_id, stepped_session

DELETION_WAIT = timedelta(days=7)


@dataclass(frozen=True, slots=True)
class AccountSession:
    id: UUID
    current: bool
    created_at: datetime
    last_seen_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime
    mfa_pending: bool
    user_agent: str | None
    client_ip_prefix: str | None


class AccountService:
    def __init__(self, store: AccountStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    async def profile(self, principal: Principal) -> AccountProfile:
        profile = await self._store.profile(principal.user_id)
        if profile is None:
            raise authentication_required()
        return profile

    async def update_profile(self, principal: Principal, changes: ProfileChanges) -> AccountProfile:
        browser_session_id(principal)
        try:
            profile = await self._store.update_profile(
                principal.user_id, changes, self._clock.now()
            )
        except UnknownTimeZone:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "Unknown time zone",
                status_code=422,
                details={"field": "time_zone"},
            ) from None
        if profile is None:
            raise authentication_required()
        return profile

    async def sessions(self, principal: Principal) -> list[AccountSession]:
        current = browser_session_id(principal)
        sessions = await self._store.list_sessions(principal.user_id, self._clock.now())
        return [
            AccountSession(
                session.id,
                session.id == current,
                session.created_at,
                session.last_seen_at,
                session.idle_expires_at,
                session.absolute_expires_at,
                session.mfa_pending,
                session.user_agent,
                client_network(session.client_ip) if session.client_ip is not None else None,
            )
            for session in sessions
        ]

    async def revoke(self, principal: Principal, target: UUID) -> bool:
        current = browser_session_id(principal)
        if not await self._store.revoke_session(principal.user_id, target, self._clock.now()):
            raise MantleError(ErrorCode.NOT_FOUND, "Session was not found", status_code=404)
        return current == target

    async def revoke_all(self, principal: Principal, *, keep_current: bool) -> None:
        current = browser_session_id(principal)
        await self._store.revoke_all_sessions(
            principal.user_id, self._clock.now(), keep=current if keep_current else None
        )

    async def logout(self, principal: Principal) -> None:
        await self._store.revoke_session(
            principal.user_id, browser_session_id(principal), self._clock.now()
        )


class AccountClosure:
    """Ask for deletion, change one's mind for a week, then it happens (m16 §5)."""

    def __init__(self, store: AccountClosureStore, accounts: AccountStore, clock: Clock) -> None:
        self._store = store
        self._accounts = accounts
        self._clock = clock

    async def request(self, principal: Principal, username: str) -> datetime:
        now = self._clock.now()
        stepped_session(principal, now)
        profile = await self._accounts.profile(principal.user_id)
        if profile is None:
            raise authentication_required()
        if not compare_digest(
            profile.username.casefold().encode(), username.strip().casefold().encode()
        ):
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "The username does not match this account",
                status_code=422,
                details={"field": "username"},
            )
        if profile.delete_after is not None:
            return profile.delete_after
        at = now + DELETION_WAIT
        match await self._store.request(principal.tenant(), at, now):
            case "scheduled":
                return at
            case "unavailable":
                raise authentication_required()
            case reason:
                raise MantleError(
                    ErrorCode.STATE_CONFLICT,
                    "Hand over this role before deleting the account",
                    status_code=409,
                    details={"reason": reason},
                )

    async def cancel(self, principal: Principal) -> None:
        browser_session_id(principal)
        await self._store.cancel(principal.tenant(), self._clock.now())
