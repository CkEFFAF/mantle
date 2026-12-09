"""Attach current group memberships to authenticated principals.

Memberships are cached per user for a short time. A change made through this process
drops the entry at once; other processes see it when their entry expires.
"""

from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.principal import Principal
from mantle.core.protocol import Clock
from mantle.substrate.groups_protocol import Membership

from .principal import with_memberships

MEMBERSHIP_TTL = timedelta(seconds=10)
type MembershipLookup = Callable[[UUID], Awaitable[tuple[Membership, ...]]]


class MembershipResolver:
    def __init__(
        self, clock: Clock, *, ttl: timedelta = MEMBERSHIP_TTL, max_entries: int = 10_000
    ) -> None:
        if ttl <= timedelta(0) or max_entries < 1:
            raise ValueError("Membership cache needs a positive lifetime and size")
        self._clock = clock
        self._ttl = ttl
        self._max_entries = max_entries
        self._entries: OrderedDict[UUID, tuple[datetime, tuple[Membership, ...]]] = OrderedDict()

    async def attach(self, principal: Principal, lookup: MembershipLookup) -> Principal:
        now = self._clock.now()
        cached = self._entries.get(principal.user_id)
        if cached is not None and cached[0] > now:
            self._entries.move_to_end(principal.user_id)
            memberships = cached[1]
        else:
            memberships = await lookup(principal.user_id)
            self._entries[principal.user_id] = (now + self._ttl, memberships)
            self._entries.move_to_end(principal.user_id)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return with_memberships(principal, memberships)

    def invalidate(self, *users: UUID) -> None:
        for user in users:
            self._entries.pop(user, None)
