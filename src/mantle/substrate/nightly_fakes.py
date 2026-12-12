"""In-memory mirror for nightly policy tests and restart scenarios."""

from asyncio import Lock
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .episodes_fakes import InMemoryEpisodeStore
from .jobs_fakes import InMemoryJobQueue
from .memory_fakes import InMemoryMemoryStore, _cosine_distance
from .memory_protocol import MemoryItem
from .nightly_protocol import PAGE, Decide, Night, Phase, Signals, archive_episode, transition
from .protocol import Owner


@dataclass
class Progress:
    day: date
    cutoff: datetime
    phase: Phase = "items"
    after: UUID | None = None
    totals: Counter[str] = field(default_factory=Counter)


class InMemoryNightStore:
    def __init__(
        self, memory: InMemoryMemoryStore, episodes: InMemoryEpisodeStore, queue: InMemoryJobQueue
    ):
        self.memory = memory
        self.episodes = episodes
        self.queue = queue
        self.signals: dict[UUID, Signals] = {}
        self.questions: dict[tuple[UUID, UUID], datetime] = {}
        self.progress: dict[UUID, Progress] = {}
        self.lineage: list[tuple[str, MemoryItem, MemoryItem]] = []
        self._lock = Lock()

    async def expire_questions(self, ctx: TenantContext, night: Night, now: datetime) -> int:
        night.check(ctx)
        due = [
            key
            for key, created in self.questions.items()
            if key[0] == ctx.user_id and created <= now - timedelta(days=14)
        ]
        for key in due:
            del self.questions[key]
        return len(due)

    def _successor(self, item: MemoryItem, model: str | None) -> UUID | None:
        if not model or item.feedback < 0 or "import_job_id" in item.provenance:
            return None
        source = self.memory._embeddings.get((item.id, model))
        if source is None or any(m.superseded_by == item.id for m in self.memory._items.values()):
            return None
        matches = []
        for other in self.memory._items.values():
            if (
                other.id >= item.id
                or other.owner != item.owner
                or other.status != "active"
                or other.scope_id != item.scope_id
                or other.trust != item.trust
                or other.kind != item.kind
                or other.tier != item.tier
                or other.feedback < 0
                or other.authority_bot_id != item.authority_bot_id
                or other.valid_until != item.valid_until
                or "import_job_id" in other.provenance
                or self.signals.get(other.id, Signals()).pending_question
            ):
                continue
            vector = self.memory._embeddings.get((other.id, model))
            if vector and len(source.vector) == len(vector.vector):
                distance = _cosine_distance(source.vector, vector.vector)
                if distance < 0.08:
                    matches.append((distance, other.id))
        return min(matches)[1] if matches else None

    async def step(
        self, ctx: TenantContext, night: Night, now: datetime, decide: Decide, model: str | None
    ) -> bool:
        night.check(ctx)
        owner = Owner.user(ctx.user_id)
        async with self._lock:
            state = self.progress.get(ctx.user_id)
            if state is None or state.day < night.day:
                state = self.progress[ctx.user_id] = Progress(night.day, now)
            if state.day > night.day or state.phase == "done":
                return True
            if state.phase == "items":
                ids = sorted(
                    k
                    for k, m in self.memory._items.items()
                    if m.owner == owner and (not state.after or k > state.after)
                )[:PAGE]
                changed: set[UUID] = set()
                for key in ids:
                    item = self.memory._items[key]
                    peer = self._successor(item, model)
                    signals = replace(
                        self.signals.get(key, Signals()),
                        successor=None if peer in changed else peer,
                    )
                    action = decide(item, signals, state.cutoff)
                    if action:
                        state.totals[action] += 1
                        if action == "purge":
                            del self.memory._items[key]
                            for embedding_key in list(self.memory._embeddings):
                                if embedding_key[0] == key:
                                    del self.memory._embeddings[embedding_key]
                            self.lineage = [entry for entry in self.lineage if entry[1].id != key]
                            for ident, past in list(self.memory._items.items()):
                                if past.owner == owner and past.superseded_by == key:
                                    self.memory._items[ident] = replace(past, superseded_by=None)
                            continue
                        new = transition(item, action, signals, now)
                        self.lineage.append((action, item, new))
                        item = self.memory._items[key] = new
                        changed.add(key)
                        if action == "demote":
                            self.signals[key] = replace(signals, demoted=True)
                    if (
                        model
                        and (key, model) not in self.memory._embeddings
                        and item.status in ("active", "archived")
                    ):
                        await self.queue.enqueue(night.embed(key, False, now), now)
                        state.totals["reembed"] += 1
                if len(ids) < PAGE:
                    state.phase = "episodes"
            else:
                ids = sorted(
                    k
                    for k, e in self.episodes._episodes.items()
                    if e.owner == owner and (not state.after or k > state.after)
                )[:PAGE]
                for key in ids:
                    ep = self.episodes._episodes[key]
                    if ep.status == "active" and archive_episode(
                        ep.created_at, ep.last_used_at, state.cutoff
                    ):
                        self.episodes._episodes[key] = replace(
                            ep, status="archived", updated_at=now
                        )
                        state.totals["archive_episodes"] += 1
                    if model and (key, model) not in self.episodes._embeddings:
                        await self.queue.enqueue(night.embed(key, True, now), now)
                        state.totals["reembed"] += 1
                if len(ids) < PAGE:
                    state.phase = "done"
            state.after = ids[-1] if len(ids) == PAGE else None
            return state.phase == "done"
