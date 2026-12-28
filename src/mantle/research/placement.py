"""Where a queued item can run (m32 §4.5; R-05, R-06, Q-02).

The rule for ``auto``, the default: a card to itself when one is empty; otherwise part of a card, when
its GPU memory fits beside what is there. An item whose need nobody stated waits for an empty card.
``exclusive`` never shares, ``cpu`` takes no card. A device may keep cards spare for other people:
the queue never takes more than the rest, however many are empty. A card another person works on
comes last, and is shared only when their program keeps room to grow. Any of them may state CPU threads and memory. Placement compares these with what the device has left:
what it measured, and what items that have only just started have been promised but not used yet.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from itertools import groupby
from typing import Literal
from uuid import UUID

from mantle.substrate.research_queue_protocol import (
    GpuStatus,
    Queue,
    QueueItem,
    alone,
    card_need,
    homes,
    mode_of,
    needs,
    per_card,
)

IDLE_SAMPLES = 2
HEAVY_MB = 1024
"""A process with at least this much GPU memory counts as one that uses the card."""
OTHERS_MB = 256
"""From here on a process of another person says that they work on the card."""
OTHERS_GROW_GB = 4.0
"""Left free beside another person's programs, or half of what they use now when that is more."""
GPU_MARGIN_GB = 1.0
RAM_MARGIN_GB = 2.0
SETTLE = timedelta(minutes=5)
"""A new process reaches its usual memory within this time. Until then its stated need counts too."""

type Waiting = Literal[
    "held", "offline", "unplaceable", "behind", "no_card", "spare", "no_memory", "no_host", "soon"
]
type Repos = dict[str, set[UUID]]


@dataclass(frozen=True, slots=True)
class Host:
    """CPU threads and memory of a device. ``None`` is unknown, and nothing is refused for it."""

    threads: int | None = None
    ram_gb: float | None = None
    free_gb: float | None = None
    """Measured just now."""


@dataclass(frozen=True, slots=True)
class Seat:
    """One card, seen by an item that shares."""

    index: int
    total_gb: float
    free_gb: float
    sharers: int = 0
    limit: int | None = None
    """The smallest limit among the items on it."""
    closed: bool = False
    """An item has it to itself."""
    ours: bool = False
    """The queue has something on it."""
    others: int = 0
    """Processes of other people."""

    def open(self, limit: int) -> bool:
        most = limit if self.limit is None else min(limit, self.limit)
        return not self.closed and self.sharers < most


@dataclass(frozen=True, slots=True)
class Room:
    """What a device has left."""

    seats: tuple[Seat, ...]
    host: Host = Host()
    cpus: float | None = None
    ram_gb: float | None = None
    spare: int = 0
    """How many cards stay free for people outside the queue."""

    def within(self, cards: Iterable[int]) -> list[int]:
        """Those of ``cards``, in order, that can be used with the spare ones left alone.

        Cards the queue is on already come out of its share first. When it is on too many, because
        the rule is new, those other people are on, then those with the fewest runs, are left to empty.
        """
        if not self.spare:
            return list(cards)
        most = max(0, len(self.seats) - self.spare)
        ours = sorted(
            (s for s in self.seats if s.ours), key=lambda s: (s.others > 0, -s.sharers, s.index)
        )
        mine = {s.index for s in ours[:most]}
        more, usable = most - len(mine), []
        for card in cards:
            if card not in mine:
                if more <= 0:
                    continue
                more -= 1
            usable.append(card)
        return usable

    def carries(self, item: QueueItem) -> bool:
        """Whether CPU and memory suffice."""
        return (self.cpus is None or needs(item, "cpus") <= self.cpus) and (
            self.ram_gb is None or needs(item, "ram_gb") <= self.ram_gb
        )


def code_repo(item: QueueItem) -> str | None:
    """The repository name an item runs from (m32 §4.18), when it pins a commit."""
    code = item.resources.get("code")
    return str(code.get("repo")) if isinstance(code, dict) and code.get("repo") else None


def assigned(item: QueueItem) -> list[int]:
    cards = item.resources.get("assigned")
    return [g for g in cards if isinstance(g, int)] if isinstance(cards, list) else []


def _heavy(card: GpuStatus) -> int:
    sizes = (p.get("mem_mb", 0) for p in card.processes)
    return sum(isinstance(m, int | float) and m >= HEAVY_MB for m in sizes)


def _others(card: GpuStatus) -> list[float]:
    """GB of each process that belongs to another person on the machine."""
    sizes = []
    for process in card.processes:
        memory = process.get("mem_mb")
        theirs = process.get("other") is True or process.get("os_user") == "other"
        if theirs and isinstance(memory, int | float) and memory >= OTHERS_MB:
            sizes.append(memory / 1024)
    return sizes


def room(
    cards: Iterable[GpuStatus],
    active: Iterable[QueueItem],
    host: Host | None,
    now: datetime,
    spare: int = 0,
) -> Room:
    """``active`` are the items dispatched to or running on this device, of any project."""
    active, host = list(active), host or Host()
    young = {i.id for i in active if i.started_at is None or now - i.started_at < SETTLE}
    seats = []
    for card in cards:
        here = [i for i in active if card.gpu_index in assigned(i)]
        promised = sum(card_need(i) for i in here)
        rising = sum(card_need(i) for i in here if i.id in young)
        total, others = card.mem_total_mb / 1024, _others(card)
        grow = max(OTHERS_GROW_GB, sum(others) / 2) if others else 0.0
        limits = [per_card(i) for i in here if not alone(i)]
        seats.append(
            Seat(
                card.gpu_index,
                total,
                total
                - max(card.mem_used_mb / 1024 + rising, promised + sum(others))
                - GPU_MARGIN_GB
                - grow,
                # A process Mantle did not start takes a place too.
                max(len(here), _heavy(card)),
                min(limits, default=None),
                any(alone(i) for i in here),
                bool(here),
                len(others),
            )
        )
    cpus = ram = None
    if host.threads is not None:
        cpus = host.threads - sum(needs(i, "cpus") for i in active)
    if host.ram_gb is not None:
        ram = host.ram_gb - sum(needs(i, "ram_gb") for i in active) - RAM_MARGIN_GB
    if host.free_gb is not None:
        rising = sum(needs(i, "ram_gb") for i in active if i.id in young)
        measured = host.free_gb - rising - RAM_MARGIN_GB
        ram = measured if ram is None else min(ram, measured)
    return Room(tuple(seats), host, cpus, ram, spare)


def whole(cards: Iterable[GpuStatus], host: Host | None = None, spare: int = 0) -> Room:
    """The same device with nothing on it."""
    empty = (replace(c, mem_used_mb=0, processes=()) for c in cards)
    host = replace(host or Host(), free_gb=None)
    return room(empty, (), host, datetime.min, spare)


def fits(
    item: QueueItem,
    device_id: UUID,
    free: list[GpuStatus],
    repos: Repos | None = None,
    left: Room | None = None,
    kept: frozenset[int] = frozenset(),
) -> tuple[int, ...] | None:
    """GPU indexes for the item on this device, or None.

    ``free`` are the idle cards, for items that want them to themselves. ``left`` is what remains for
    the others (default: only the idle cards, empty). A sharing item stays off the cards in ``kept``.
    An item pinned to a commit of a repository runs only on devices where that repository is
    registered, when it is registered on any device at all.
    """
    allowed = homes(item)
    if allowed is not None and str(device_id) not in allowed:
        return None
    name = code_repo(item)
    if name and repos and repos.get(name) and device_id not in repos[name]:
        return None
    left = left or whole(free)
    if not left.carries(item):
        return None
    count, least = item.resources.get("gpus", 1), max(needs(item, "min_mem_gb"), card_need(item))
    if not isinstance(count, int):
        return None
    busy = {s.index for s in left.seats if s.others}
    usable = left.within(
        g.gpu_index
        for g in free
        if g.mem_total_mb >= least * 1024
        and g.gpu_index not in busy
        and (alone(item) or g.gpu_index not in kept)
    )
    if len(usable) < count and mode_of(item) == "auto" and not alone(item):
        seats = [
            s
            for s in left.seats
            if s.index not in kept
            and s.open(per_card(item))
            and s.total_gb >= least
            and s.free_gb >= card_need(item)
        ]
        seats.sort(key=lambda s: (s.others > 0, s.sharers, -s.free_gb, s.index))
        usable = left.within(s.index for s in seats)
    if len(usable) < count:
        return None
    return tuple(sorted(usable[:count]))


def placeable(
    item: QueueItem,
    device_id: UUID,
    cards: list[GpuStatus],
    repos: Repos | None = None,
    host: Host | None = None,
    spare: int = 0,
) -> bool:
    """Whether the item could run on this device with nothing else on it."""
    return fits(item, device_id, cards, repos, whole(cards, host, spare)) is not None


def _keep(item: QueueItem, left: Room, kept: frozenset[int]) -> frozenset[int]:
    """The cards an item that wants them to itself will get first; no one else sits down on them.

    Without this, sharing items would follow one another on every card and it would never start.
    """
    count = item.resources.get("gpus", 1)
    if not alone(item) or not isinstance(count, int):
        return kept
    seats = [
        s for s in left.seats if s.total_gb >= needs(item, "min_mem_gb") and s.index not in kept
    ]
    seats.sort(key=lambda s: (1 if s.closed else 2 if s.sharers else 0, s.sharers, s.index))
    return kept | set(left.within(s.index for s in seats)[:count])


def choose(
    queued: list[QueueItem],
    device_id: UUID,
    free: list[GpuStatus],
    backfill: bool,
    repos: Repos | None = None,
    cards: list[GpuStatus] | None = None,
    left: Room | None = None,
    better: Callable[[QueueItem], bool] = lambda _: False,
) -> tuple[QueueItem, tuple[int, ...]] | None:
    """The first item by rank that this device can start now.

    Without backfill an item that could run here but has to wait keeps its turn. One that can never
    run here (another device, a missing repository, too few or too small cards) holds nothing up.
    One that would share a card here is left to a device where it is ``better`` off.
    """
    cards, left = free if cards is None else cards, left or whole(free)
    kept: frozenset[int] = frozenset()
    for item in sorted(queued, key=lambda i: i.rank):
        picked = fits(item, device_id, free, repos, left, kept)
        if picked is not None:
            if not {g.gpu_index for g in free}.issuperset(picked) and better(item):
                continue
            return item, picked
        if placeable(item, device_id, cards, repos, left.host, left.spare):
            if not backfill:
                return None
            kept = _keep(item, left, kept)
    return None


def waiting(
    item: QueueItem,
    queued: list[QueueItem],
    queue: Queue,
    cards: dict[UUID, list[GpuStatus]],
    free: dict[UUID, list[GpuStatus]],
    repos: Repos | None = None,
    left: dict[UUID, Room] | None = None,
) -> Waiting:
    """Why a queued item has not started. ``cards`` and ``free`` hold online devices only."""
    before = [o for o in queued if o.rank < item.rank]
    return waiting_all([*before, item], queue, cards, free, repos, left)[item.id]


def waiting_all(
    queued: list[QueueItem],
    queue: Queue,
    cards: dict[UUID, list[GpuStatus]],
    free: dict[UUID, list[GpuStatus]],
    repos: Repos | None = None,
    left: dict[UUID, Room] | None = None,
) -> dict[UUID, Waiting]:
    """Walk the queue once per device, keeping the reservations of earlier ranks."""
    if queue.held:
        return {item.id: "held" for item in queued}
    ordered = sorted(queued, key=lambda i: i.rank)
    reasons: dict[UUID, set[Waiting]] = {i.id: set() for i in ordered}
    for d, rows in cards.items():
        available = (left or {}).get(d) or whole(free[d])
        empty = whole(rows, available.host, available.spare)
        without_spare = replace(available, spare=0)
        kept: frozenset[int] = frozenset()
        blocked = False
        for _, items in groupby(ordered, key=lambda i: i.rank):
            earlier, behind = kept, blocked
            for item in items:
                if fits(item, d, rows, repos, empty) is None:
                    continue  # An item that can never run here holds nothing up.
                if behind:
                    reasons[item.id].add("behind")
                    continue
                blocked = not queue.backfill
                if fits(item, d, free[d], repos, available, earlier) is not None:
                    reasons[item.id].add("soon")
                    continue
                if queue.backfill and alone(item):
                    kept = _keep(item, available, kept)
                if not available.carries(item):
                    reasons[item.id].add("no_host")
                elif fits(item, d, free[d], repos, without_spare, earlier) is not None:
                    reasons[item.id].add("spare")
                elif not alone(item) and available.within(
                    s.index
                    for s in available.seats
                    if s.open(per_card(item)) and s.index not in earlier
                ):
                    reasons[item.id].add("no_memory")
                else:
                    reasons[item.id].add("no_card")
    order: tuple[Waiting, ...] = ("soon", "spare", "no_card", "no_memory", "no_host", "behind")
    online = {str(d) for d in cards}
    result: dict[UUID, Waiting] = {}
    for item in queued:
        allowed = homes(item)
        if not online or (allowed is not None and allowed.isdisjoint(online)):
            result[item.id] = "offline"
        else:
            result[item.id] = next((r for r in order if r in reasons[item.id]), "unplaceable")
    return result
