"""In-memory instance administration with the same rules as the PostgreSQL functions."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import cast
from uuid import UUID

from mantle.core.protocol import Clock

from .admin_protocol import (
    Invite,
    MfaRequirement,
    RegistrationMode,
    RegistrationPolicy,
    validate_settings_patch,
)
from .protocol import UnitOfWork


class InMemoryInstanceAdmin:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._settings: dict[str, str] = {}
        self._version = 1
        self._first_admin: UUID | None = None
        self._invites: dict[UUID, Invite] = {}
        self._hashes: dict[bytes, UUID] = {}

    async def registration_policy(self, *, work: UnitOfWork | None = None) -> RegistrationPolicy:
        mode = cast(RegistrationMode, self._settings.get("registration_mode", "invite"))
        mfa = cast(MfaRequirement, self._settings.get("mfa_required", "none"))
        return RegistrationPolicy(mode, mfa, self._first_admin is not None, self._version)

    async def claim_first_admin(self, user_id: UUID, *, work: UnitOfWork | None = None) -> bool:
        if self._first_admin is not None:
            return False
        self._first_admin = user_id
        self._version += 1
        return True

    async def update_settings(
        self, expected_version: int, patch: Mapping[str, str], *, work: UnitOfWork | None = None
    ) -> int | None:
        validate_settings_patch(patch)
        if expected_version != self._version:
            return None
        self._settings.update(patch)
        self._version += 1
        return self._version

    async def issue_invite(
        self, invite_id: UUID, code_hash: bytes, created_by: UUID, expires_at: datetime
    ) -> None:
        now = self._clock.now()
        if len(code_hash) != 32 or expires_at <= now:
            raise ValueError("Invalid invite")
        if invite_id in self._invites or code_hash in self._hashes:
            raise ValueError("Duplicate invite")
        self._invites[invite_id] = Invite(invite_id, created_by, now, expires_at, None, None, None)
        self._hashes[code_hash] = invite_id

    def _available_invite(self, code_hash: bytes, now: datetime | None = None) -> Invite | None:
        invite_id = self._hashes.get(code_hash)
        if invite_id is None:
            return None
        invite = self._invites[invite_id]
        if invite.used_at or invite.revoked_at or invite.expires_at <= (now or self._clock.now()):
            return None
        return invite

    async def consume_invite(
        self, code_hash: bytes, user_id: UUID, *, work: UnitOfWork | None = None
    ) -> bool:
        now = self._clock.now()
        invite = self._available_invite(code_hash, now)
        if invite is None:
            return False
        self._invites[invite.id] = replace(invite, used_at=now, used_by=user_id)
        return True

    async def revoke_invite(self, invite_id: UUID) -> bool:
        invite = self._invites.get(invite_id)
        if invite is None or invite.used_at or invite.revoked_at:
            return False
        self._invites[invite_id] = replace(invite, revoked_at=self._clock.now())
        return True

    async def list_invites(self, limit: int = 50) -> list[Invite]:
        if not 1 <= limit <= 200:
            raise ValueError("Invite list limit must be between 1 and 200")
        ordered = sorted(self._invites.values(), key=lambda i: (i.created_at, i.id), reverse=True)
        return ordered[:limit]
