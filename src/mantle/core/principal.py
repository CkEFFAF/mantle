"""Identity and authority resolved by Mantle authentication."""

from dataclasses import InitVar, dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from .tenancy import TenantContext

_PRINCIPAL_ISSUER = object()
type GrantConfirmation = Literal["never", "first", "always"]


class PrincipalKind(StrEnum):
    SESSION = "session"
    PAT = "pat"
    DEVICE = "device"
    AGENT = "agent"


@dataclass(frozen=True, slots=True)
class Grant:
    scope_pattern: str
    ops: tuple[str, ...]
    confirm: GrantConfirmation = "never"


@dataclass(frozen=True, slots=True, kw_only=True)
class Principal:
    _issuer: InitVar[object]
    kind: PrincipalKind
    user_id: UUID
    group_ids: tuple[UUID, ...] = ()
    group_write_ids: tuple[UUID, ...] = ()
    session_id: UUID | None = None
    token_id: UUID | None = None
    device_id: UUID | None = None
    grants: tuple[Grant, ...] = ()
    step_up_at: datetime | None = None
    is_admin: bool = False

    def __post_init__(self, _issuer: object) -> None:
        if _issuer is not _PRINCIPAL_ISSUER:
            raise TypeError("Only Mantle authentication can issue a principal")
        if not set(self.group_write_ids).issubset(self.group_ids):
            raise ValueError("Writable groups must be readable by the principal")

    def tenant(self) -> TenantContext:
        return TenantContext(
            user_id=self.user_id, group_ids=self.group_ids, group_write_ids=self.group_write_ids
        )
