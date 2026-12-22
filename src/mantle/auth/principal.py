"""Build principals from verified authentication and membership facts."""

from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.principal import _PRINCIPAL_ISSUER, Grant, Principal, PrincipalKind
from mantle.core.tenancy import TenantContext
from mantle.substrate.groups_protocol import WRITE_ROLES, Membership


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


def background_principal(owner_id: UUID) -> Principal:
    """Derive an owner-only principal from a committed background work record."""
    return _issue_principal(kind=PrincipalKind.AGENT, user_id=owner_id)


def background_tenant(owner_id: UUID) -> TenantContext:
    """The owner's own rows, for background work on them."""
    return background_principal(owner_id).tenant()


def with_memberships(principal: Principal, memberships: Iterable[Membership]) -> Principal:
    """Reissue a principal with the groups its user belongs to right now."""
    readable: list[UUID] = []
    writable: list[UUID] = []
    for membership in memberships:
        if membership.group_id in readable:
            continue
        readable.append(membership.group_id)
        if membership.role in WRITE_ROLES:
            writable.append(membership.group_id)
    return replace(
        principal,
        _issuer=_PRINCIPAL_ISSUER,
        group_ids=tuple(readable),
        group_write_ids=tuple(writable),
    )
