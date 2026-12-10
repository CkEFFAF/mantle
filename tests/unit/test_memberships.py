"""Group memberships widen a principal only to the groups the user belongs to now."""

import asyncio
from datetime import timedelta
from uuid import UUID

import pytest

from mantle.auth.memberships import MembershipResolver
from mantle.auth.principal import _issue_principal, with_memberships
from mantle.core.fakes import FakeClock
from mantle.core.grants import GrantOperation
from mantle.core.principal import Grant, PrincipalKind
from mantle.substrate.groups_protocol import Membership

USER = UUID(int=1)
OWNED, EDITED, VIEWED = UUID(int=11), UUID(int=12), UUID(int=13)
MEMBERSHIPS = (
    Membership(OWNED, "owner"),
    Membership(EDITED, "editor"),
    Membership(VIEWED, "viewer"),
)


def test_roles_decide_which_groups_are_writable() -> None:
    grant = Grant(f"user:{USER}", (GrantOperation.GROUPS_READ.value,))
    principal = _issue_principal(kind=PrincipalKind.PAT, user_id=USER, grants=(grant,))
    widened = with_memberships(principal, MEMBERSHIPS + (Membership(OWNED, "viewer"),))
    assert widened.group_ids == (OWNED, EDITED, VIEWED)
    assert widened.group_write_ids == (OWNED, EDITED)
    assert widened.grants == (grant,) and widened.kind is PrincipalKind.PAT
    tenant = widened.tenant()
    assert tenant.group_ids == widened.group_ids and tenant.group_write_ids == (OWNED, EDITED)
    assert with_memberships(widened, ()).group_ids == ()


async def test_resolver_caches_briefly_and_forgets_on_change() -> None:
    clock = FakeClock()
    resolver = MembershipResolver(clock, ttl=timedelta(seconds=10), max_entries=2)
    calls: list[UUID] = []
    current = MEMBERSHIPS

    async def lookup(user: UUID) -> tuple[Membership, ...]:
        calls.append(user)
        return current

    principal = _issue_principal(kind=PrincipalKind.SESSION, user_id=USER)
    assert (await resolver.attach(principal, lookup)).group_ids == (OWNED, EDITED, VIEWED)
    current = ()
    assert (await resolver.attach(principal, lookup)).group_ids == (OWNED, EDITED, VIEWED)
    assert calls == [USER]
    resolver.invalidate(USER)
    assert (await resolver.attach(principal, lookup)).group_ids == ()
    current = MEMBERSHIPS
    clock.advance(timedelta(seconds=10))
    assert (await resolver.attach(principal, lookup)).group_ids == (OWNED, EDITED, VIEWED)
    assert calls == [USER, USER, USER]

    for number in (2, 3):
        other = _issue_principal(kind=PrincipalKind.SESSION, user_id=UUID(int=number))
        await resolver.attach(other, lookup)
    await resolver.attach(principal, lookup)
    assert calls[-1] == USER and len(calls) == 6


async def test_concurrent_refresh_uses_one_lookup_and_retries_after_invalidation() -> None:
    resolver = MembershipResolver(FakeClock())
    principal = _issue_principal(kind=PrincipalKind.SESSION, user_id=USER)
    loaded = asyncio.Event()
    revoked = asyncio.Event()
    lookups = 0

    async def lookup(user: UUID) -> tuple[Membership, ...]:
        nonlocal lookups
        assert user == USER
        lookups += 1
        if lookups == 1:
            loaded.set()
            await revoked.wait()
            return MEMBERSHIPS
        return ()

    async with asyncio.TaskGroup() as group:
        requests = [group.create_task(resolver.attach(principal, lookup)) for _ in range(5)]
        await loaded.wait()
        await asyncio.sleep(0)
        assert lookups == 1
        resolver.invalidate(USER)
        revoked.set()
    assert lookups == 2
    assert all(not request.result().group_ids for request in requests)


def test_resolver_rejects_an_unbounded_cache() -> None:
    with pytest.raises(ValueError):
        MembershipResolver(FakeClock(), ttl=timedelta(0))
