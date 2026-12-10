"""Attach current group memberships to authenticated principals.

Memberships are cached per user for a short time. A change made through this process
drops the entry at once; other processes see it when their entry expires.
"""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID
from weakref import WeakValueDictionary

from mantle.core.principal import Principal
from mantle.core.protocol import Clock
from mantle.substrate.groups_protocol import Membership

from .principal import with_memberships

MEMBERSHIP_TTL = timedelta(seconds=10)
type MembershipLookup = Callable[[UUID], Awaitable[tuple[Membership, ...]]]


@dataclass(slots=True, weakref_slot=True)
class _Refresh:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    invalidated: bool = False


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
        self._refreshes: WeakValueDictionary[UUID, _Refresh] = WeakValueDictionary()

    async def attach(self, principal: Principal, lookup: MembershipLookup) -> Principal:
        user = principal.user_id
        refresh = self._refreshes.get(user)
        if refresh is None:
            refresh = self._refreshes[user] = _Refresh()
        async with refresh.lock:
            cached = self._entries.get(user)
            if cached is not None and cached[0] > self._clock.now():
                self._entries.move_to_end(user)
                return with_memberships(principal, cached[1])
            while True:
                refresh.invalidated = False
                memberships = await lookup(user)
                if not refresh.invalidated:
                    break
            self._entries[user] = (self._clock.now() + self._ttl, memberships)
            self._entries.move_to_end(user)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return with_memberships(principal, memberships)

    def invalidate(self, *users: UUID) -> None:
        for user in users:
            self._entries.pop(user, None)
            refresh = self._refreshes.get(user)
            if refresh is not None:
                refresh.invalidated = True
