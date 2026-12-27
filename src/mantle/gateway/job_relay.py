"""Files on their way between a side job and whoever started it (m32 §4.5, Q-03).

Parts are held in memory only until the other end has them: nothing is stored. A sender that is
too fast waits, a reader that is too early waits, and what nobody collects is dropped.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

type Way = Literal["to-device", "from-device"]
type Key = tuple[UUID, UUID, Way]

AHEAD = 4
"""Parts one transfer may have waiting."""
TOTAL_BYTES = 64 * 2**20
IDLE_S = 180.0


@dataclass(slots=True)
class Part:
    data: str
    last: bool


@dataclass(slots=True)
class _Lane:
    parts: dict[int, Part] = field(default_factory=dict)
    taken: int = 0
    """Every part before this one has arrived."""
    used_at: float = 0.0


class JobRelay:
    def __init__(self, *, wait_s: float = 8.0) -> None:
        self._lanes: dict[Key, _Lane] = {}
        self._news = asyncio.Condition()
        self._wait_s = wait_s

    def _lane(self, key: Key) -> _Lane:
        now = asyncio.get_running_loop().time()
        for old in [k for k, lane in self._lanes.items() if now - lane.used_at > IDLE_S]:
            del self._lanes[old]
        lane = self._lanes.setdefault(key, _Lane(used_at=now))
        lane.used_at = now
        return lane

    def _held(self) -> int:
        return sum(len(p.data) for lane in self._lanes.values() for p in lane.parts.values())

    async def put(self, key: Key, seq: int, part: Part) -> bool:
        """False: no room yet, send it again. A part that was sent twice counts once."""

        def settled() -> bool:
            lane = self._lane(key)
            return (
                seq < lane.taken
                or seq in lane.parts
                or (len(lane.parts) < AHEAD and self._held() + len(part.data) <= TOTAL_BYTES)
            )

        async with self._news:
            if not await self._until(settled):
                return False
            lane = self._lane(key)
            if seq >= lane.taken:
                lane.parts[seq] = part
                self._news.notify_all()
            return True

    async def get(self, key: Key, seq: int) -> Part | None:
        """None: not there yet, ask again. Asking for a part says the ones before it arrived."""
        async with self._news:
            lane = self._lane(key)
            lane.taken = max(lane.taken, seq)
            for old in [n for n in lane.parts if n < seq]:
                del lane.parts[old]
            self._news.notify_all()
            await self._until(lambda: seq in self._lane(key).parts)
            return self._lane(key).parts.get(seq)

    async def _until(self, met: Callable[[], bool]) -> bool:
        try:
            async with asyncio.timeout(self._wait_s):
                await self._news.wait_for(met)
        except TimeoutError:
            return False
        return True
