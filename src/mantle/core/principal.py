"""Identity and authority resolved by Mantle authentication."""

from dataclasses import InitVar, dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from .tenancy import TenantContext
from .trust import ContentSource, origin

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

    def content_source(self) -> ContentSource:
        if self.kind is PrincipalKind.SESSION:
            return "trusted", origin("user", f"user:{self.user_id}")
        if self.kind is PrincipalKind.DEVICE:
            return "untrusted", origin("device", f"device:{self.device_id or self.user_id}")
        ref = f"token:{self.token_id}" if self.token_id else f"user:{self.user_id}"
        return "untrusted", origin("agent", ref)
