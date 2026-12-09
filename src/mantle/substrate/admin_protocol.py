"""Instance administration contract: registration policy, first admin and invite codes."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from .protocol import UnitOfWork

type RegistrationMode = Literal["open", "invite", "closed"]
type MfaRequirement = Literal["none", "admins", "all"]


def requires_mfa(policy: MfaRequirement, *, is_admin: bool) -> bool:
    return policy == "all" or (policy == "admins" and is_admin)


REGISTRATION_MODES: tuple[RegistrationMode, ...] = ("open", "invite", "closed")
MFA_REQUIREMENTS: tuple[MfaRequirement, ...] = ("none", "admins", "all")
SETTING_KEYS = frozenset({"registration_mode", "mfa_required"})


class InvalidSetting(ValueError):
    """An instance setting key or value is not allowed."""


@dataclass(frozen=True, slots=True)
class RegistrationPolicy:
    registration_mode: RegistrationMode
    mfa_required: MfaRequirement
    has_admin: bool
    settings_version: int


@dataclass(frozen=True, slots=True)
class Invite:
    id: UUID
    created_by: UUID
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None
    used_by: UUID | None
    revoked_at: datetime | None


def validate_settings_patch(patch: Mapping[str, str]) -> None:
    for key, value in patch.items():
        if key not in SETTING_KEYS:
            raise InvalidSetting(f"Unknown instance setting {key}")
        allowed: tuple[str, ...] = (
            REGISTRATION_MODES if key == "registration_mode" else MFA_REQUIREMENTS
        )
        if value not in allowed:
            raise InvalidSetting(f"Invalid value for {key}")


class InstanceAdmin(Protocol):
    """Instance administration, with a shared transaction for registration."""

    async def registration_policy(
        self, *, work: UnitOfWork | None = None
    ) -> RegistrationPolicy: ...

    async def claim_first_admin(self, user_id: UUID, *, work: UnitOfWork | None = None) -> bool:
        """Record ``user_id`` as the first administrator; false if one already exists."""

    async def update_settings(
        self, expected_version: int, patch: Mapping[str, str], *, work: UnitOfWork | None = None
    ) -> int | None:
        """Apply ``patch`` if the settings are still at ``expected_version``.

        Returns the new version, or ``None`` when another change got there first.
        """

    async def issue_invite(
        self, invite_id: UUID, code_hash: bytes, created_by: UUID, expires_at: datetime
    ) -> None: ...

    async def consume_invite(
        self, code_hash: bytes, user_id: UUID, *, work: UnitOfWork | None = None
    ) -> bool:
        """Use a valid invite once; false when unknown, used, revoked or expired."""

    async def revoke_invite(self, invite_id: UUID) -> bool: ...

    async def list_invites(self, limit: int = 50) -> list[Invite]: ...
