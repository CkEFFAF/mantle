"""Bring registered relay links back after a relay or the gateway restarts.

Only links whose target is already enrolled are reopened. The relay still decides: it refuses
any alias and target its own owner did not allow locally.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import batched
from typing import Literal
from uuid import UUID

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.substrate.paths_protocol import PathLink, PathStore

type Blocked = Literal["refused", "unreachable"]

_LOG = logging.getLogger(__name__)
_WAITS = tuple(timedelta(seconds=s) for s in (30, 60, 120, 300))
_IDLE = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class _Attempt:
    connection: UUID
    count: int
    due: datetime
    refused: bool = False


class RelayKeeper:
    def __init__(
        self, links: DeviceLinks, clock: Clock, ids: IdSource, locks: list[asyncio.Lock]
    ) -> None:
        self._links = links
        self._clock = clock
        self._ids = ids
        self._locks = locks
        self._attempts: dict[UUID, _Attempt] = {}
        self._idle: dict[UUID, tuple[frozenset[UUID], datetime]] = {}

    def blocked(self, link: UUID) -> Blocked | None:
        """Why a link stays down: the relay said no, or the target never came through."""
        last = self._attempts.get(link)
        if last is None:
            return None
        return "refused" if last.refused else "unreachable" if last.count > 1 else None

    async def tick(self, store: PathStore) -> None:
        owners: dict[UUID, dict[UUID, UUID]] = {}
        for owner, device, connection in self._links.relays():
            owners.setdefault(owner, {})[device] = connection
        self._idle = {owner: seen for owner, seen in self._idle.items() if owner in owners}
        live = {c for relays in owners.values() for c in relays.values()}
        self._attempts = {k: a for k, a in self._attempts.items() if a.connection in live}
        for batch in batched(owners.items(), 8):
            await asyncio.gather(*(self._owner(store, o, relays) for o, relays in batch))

    async def _owner(self, store: PathStore, owner: UUID, relays: dict[UUID, UUID]) -> None:
        now = self._clock.now()
        connections = frozenset(relays.values())
        seen = self._idle.get(owner)
        if seen is not None and seen[0] == connections and now < seen[1]:
            return
        try:
            rows = await store.links(background_principal(owner).tenant())
            down = [r for r in rows if r.from_device in relays and self._down(owner, r)]
            if not down:
                self._idle[owner] = (connections, now + _IDLE)
                return
            self._idle.pop(owner, None)
            for row in down:
                await self._reopen(owner, row, relays[row.from_device])
        except Exception as error:  # noqa: BLE001 - one owner must not stop the others.
            _LOG.warning("Relay reopening failed (%s)", type(error).__name__)

    def _down(self, owner: UUID, row: PathLink) -> bool:
        if row.kind != "ssh" or row.to_device is None:
            return False
        if self._links.online(owner, row.to_device) is None:
            return True
        self._attempts.pop(row.id, None)
        return False

    async def _reopen(self, owner: UUID, row: PathLink, connection: UUID) -> None:
        now = self._clock.now()
        last = self._attempts.get(row.id)
        if last is not None and last.connection != connection:
            last = None
        if last is not None and now < last.due:
            return
        lock = self._locks[row.id.int % len(self._locks)]
        if lock.locked():
            return  # The owner is working on this link right now.
        count = last.count if last else 0
        refused = False
        outcome = "unavailable"
        async with lock:
            try:
                reply = await self._links.invoke(
                    owner,
                    row.from_device,
                    "relay.open",
                    {"link": str(row.id), "alias": row.alias, "target": str(row.to_device)},
                    run_id=self._ids(),
                    timeout_s=15,
                )
                code = reply.error.code.value if reply.error else "failed"
                refused = not reply.ok and code == "forbidden"
                outcome = "opened" if reply.ok else code
            except (TimeoutError, DeviceUnavailable):
                pass
        _LOG.info("Relay link %s reopening: %s", row.id, outcome)
        # Only the relay's owner can change a refusal, so there is no hurry to ask again.
        wait = _WAITS[-1 if refused else min(count, len(_WAITS) - 1)]
        due = self._clock.now() + wait
        self._attempts[row.id] = _Attempt(connection, count + 1, due, refused)
