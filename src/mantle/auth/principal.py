"""Build principals from verified authentication and membership facts."""

from datetime import datetime
from uuid import UUID

from mantle.core.principal import _PRINCIPAL_ISSUER, Grant, Principal, PrincipalKind


def _issue_principal(
    *,
    kind: PrincipalKind,
    user_id: UUID,
    group_ids: tuple[UUID, ...] = (),
    group_write_ids: tuple[UUID, ...] = (),
    session_id: UUID | None = None,
    token_id: UUID | None = None,
    device_id: UUID | None = None,
    grants: tuple[Grant, ...] = (),
    step_up_at: datetime | None = None,
    is_admin: bool = False,
) -> Principal:
    return Principal(
        _issuer=_PRINCIPAL_ISSUER,
        kind=kind,
        user_id=user_id,
        group_ids=group_ids,
        group_write_ids=group_write_ids,
        session_id=session_id,
        token_id=token_id,
        device_id=device_id,
        grants=grants,
        step_up_at=step_up_at,
        is_admin=is_admin,
    )
