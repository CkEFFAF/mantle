"""In-memory memory store with the PostgreSQL visibility, write and recall rules."""

import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .memory_protocol import (
    CANDIDATES,
    Embedding,
    InvalidMemory,
    MemoryBrowse,
    MemoryChanges,
    MemoryConflict,
    MemoryDraft,
    MemoryForbidden,
    MemoryItem,
    MemoryKind,
    MemoryNotFound,
    MemoryStatus,
    MemoryTier,
    Readers,
    RecallQuery,
    ScoredMemory,
    Signal,
    apply_signal,
    in_scopes,
    memory_event,
    score,
    tokens,
    tombstone,
    validate_draft,
)
from .protocol import Owner, UnitOfWork
from .scopes_fakes import InMemoryScopeStore, readable
from .scopes_protocol import can_write


def _cosine_distance(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return 1.0 if norm == 0 else 1 - dot / norm


class InMemoryMemoryStore:
    def __init__(self, events: InMemoryEventLog, scopes: InMemoryScopeStore) -> None:
        self._events = events
        self._scopes = scopes
        self.bots: set[tuple[UUID, UUID]] = set()
        self._items: dict[UUID, MemoryItem] = {}
        self._embeddings: dict[tuple[UUID, str], Embedding] = {}

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    def _visible(
        self, ctx: TenantContext, memory_id: UUID, *, include_deleted: bool = False
    ) -> MemoryItem:
        item = self._items.get(memory_id)
        if (
            item is None
            or (item.status == "deleted" and not include_deleted)
            or not readable(ctx, item.owner)
        ):
            raise MemoryNotFound
        return item

    def _validate_readers(self, ctx: TenantContext, owner: Owner, readers: Readers | None) -> None:
        if (
            readers
            and readers.bot_ids
            and (
                owner != Owner.user(ctx.user_id)
                or any((owner.id, bot) not in self.bots for bot in readers.bot_ids)
            )
        ):
            raise MemoryNotFound

    @staticmethod
    def _allowed(item: MemoryItem, bot_id: UUID | None) -> bool:
        return bot_id is None or (
            item.kind != "knowledge"
            and item.sensitivity != "sensitive"
            and (item.readers is None or item.readers.allows(bot_id))
        )

    def _writable(self, ctx: TenantContext, memory_id: UUID) -> MemoryItem:
        item = self._visible(ctx, memory_id)
        if not can_write(ctx, item.owner):
            raise MemoryForbidden
        return item

    def _replace(
        self, unit: _MemoryUnitOfWork, current: MemoryItem, changed: MemoryItem, now: datetime
    ) -> MemoryItem:
        item = replace(changed, version=current.version + 1, updated_at=now)
        dropped = {}
        if item.content != current.content or item.status == "deleted":
            dropped = {k: v for k, v in self._embeddings.items() if k[0] == item.id}
            for key in dropped:
                del self._embeddings[key]
        self._items[item.id] = item

        def undo() -> None:
            self._items[item.id] = current
            self._embeddings.update(dropped)

        unit.undo.append(undo)
        return item

    async def remember(
        self,
        ctx: TenantContext,
        draft: MemoryDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemoryItem:
        validate_draft(draft)
        async with self._work(ctx, work) as unit:
            scope = await self._scopes.get(ctx, draft.scope_id)
            if scope is None:
                raise MemoryNotFound
            if not can_write(ctx, scope.owner):
                raise MemoryForbidden
            if scope.status != "active":
                raise InvalidMemory
            self._validate_readers(ctx, scope.owner, draft.readers)
            item = MemoryItem(
                draft.id,
                scope.owner,
                draft.scope_id,
                draft.kind,
                draft.content,
                draft.summary,
                draft.importance,
                draft.confidence,
                draft.trust,
                dict(draft.provenance),
                "active",
                None,
                draft.authority_bot_id,
                draft.valid_until,
                None,
                0,
                0,
                1,
                now,
                now,
                tier=draft.tier_for(ctx.user_id),
                episode_id=draft.episode_id,
                statement_at=draft.statement_at or now,
                sensitivity=draft.classification(),
                readers=draft.readers,
            )
            self._events._append(unit, memory_event(ctx, item, "memory.created"))
            self._items[item.id] = item

            def undo() -> None:
                self._items.pop(item.id, None)

            unit.undo.append(undo)
            return item

    async def get(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        *,
        include_deleted: bool = False,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> MemoryItem | None:
        try:
            item = self._visible(ctx, memory_id, include_deleted=include_deleted)
            return item if self._allowed(item, bot_id) else None
        except MemoryNotFound:
            return None

    async def waiting_embeddings(self, ctx: TenantContext, model: str, at: datetime) -> int:
        return sum(
            item.owner == Owner.user(ctx.user_id)
            and item.status == "active"
            and item.kind != "knowledge"
            and (item.valid_until is None or item.valid_until > at)
            and (item.id, model) not in self._embeddings
            for item in self._items.values()
        )

    async def active_count(self, ctx: TenantContext, scope_id: str, at: datetime) -> int:
        scope = await self._scopes.get(ctx, scope_id)
        if scope is None or scope.owner != Owner.user(ctx.user_id):
            raise MemoryNotFound
        return sum(
            1
            for item in self._items.values()
            if item.owner == scope.owner
            and item.scope_id == scope_id
            and item.status == "active"
            and (item.valid_until is None or item.valid_until > at)
        )

    async def browse(
        self, ctx: TenantContext, filters: MemoryBrowse, *, bot_id: UUID | None = None
    ) -> list[MemoryItem]:
        if filters.scope is not None:
            scope = await self._scopes.get(ctx, filters.scope)
            if scope is None or scope.owner != Owner.user(ctx.user_id):
                raise MemoryNotFound
        text = filters.text.lower()
        found = [
            item
            for item in self._items.values()
            if item.owner == Owner.user(ctx.user_id)
            and self._allowed(item, bot_id)
            and (
                "expired"
                if item.status == "active"
                and item.valid_until is not None
                and filters.at is not None
                and item.valid_until <= filters.at
                else item.status
            )
            == filters.status
            and (filters.kind is None or item.kind == filters.kind)
            and (filters.tier is None or item.visible_tier(ctx.user_id) == filters.tier)
            and (filters.scope is None or item.scope_id == filters.scope)
            and (filters.roots is None or in_scopes(item.scope_id, filters.roots, True) is not None)
            and (filters.since is None or item.created_at >= filters.since)
            and (filters.before is None or (item.updated_at, item.id) < filters.before)
            and (text in item.content.lower() or text in (item.summary or "").lower())
        ]
        found.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        return found[: filters.limit]

    async def list_items(
        self,
        ctx: TenantContext,
        scope_id: str,
        *,
        kinds: tuple[MemoryKind, ...] = (),
        status: MemoryStatus = "active",
        tier: MemoryTier | None = None,
        text: str = "",
        before: tuple[datetime, UUID] | None = None,
        limit: int = 50,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> list[MemoryItem]:
        if not 1 <= limit <= 201 or status == "deleted" or len(text) > 200 or "\x00" in text:
            raise InvalidMemory
        if await self._scopes.get(ctx, scope_id) is None:
            raise MemoryNotFound
        found = [
            item
            for item in self._items.values()
            if item.scope_id == scope_id
            and self._allowed(item, bot_id)
            and item.status == status
            and readable(ctx, item.owner)
            and (tier is None or item.visible_tier(ctx.user_id) == tier)
            and (
                text.lower() in item.content.lower() or text.lower() in (item.summary or "").lower()
            )
            and (not kinds or item.kind in kinds)
            and (before is None or (item.updated_at, item.id) < before)
        ]
        found.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        return found[:limit]

    async def update(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        changes: MemoryChanges,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemoryItem:
        async with self._work(ctx, work) as unit:
            current = self._writable(ctx, memory_id)
            if current.version != expected_version:
                raise MemoryConflict(current.version)
            changed = changes.apply(current, ctx.user_id, now)
            self._validate_readers(ctx, current.owner, changes.readers)
            item = self._replace(unit, current, changed, now)
            self._events._append(unit, memory_event(ctx, item, "memory.updated"))
            return item

    async def retract(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        expected_version: int | None = None,
    ) -> MemoryItem:
        async with self._work(ctx, work) as unit:
            current = self._writable(ctx, memory_id)
            if expected_version is not None and current.version != expected_version:
                raise MemoryConflict(current.version)
            item = self._replace(unit, current, tombstone(current), now)
            self._events._append(unit, memory_event(ctx, item, "memory.retracted"))
            return item

    async def feedback(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        signal: Signal,
        now: datetime,
        *,
        expected_version: int | None = None,
    ) -> MemoryItem:
        async with self._work(ctx, None) as unit:
            current = self._writable(ctx, memory_id)
            if expected_version is not None and current.version != expected_version:
                raise MemoryConflict(current.version)
            changed = apply_signal(current, signal, now)
            item = self._replace(unit, current, changed, now)
            self._events._append(unit, memory_event(ctx, item, "memory.feedback", signal=signal))
            return item

    async def store_embedding(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        embedding: Embedding,
        now: datetime,
        *,
        expected_content: str | None = None,
    ) -> None:
        current = self._writable(ctx, memory_id)
        if expected_content is not None and (
            current.status not in ("active", "archived") or current.content != expected_content
        ):
            return
        self._embeddings[(memory_id, embedding.model)] = embedding

    async def recall(
        self, ctx: TenantContext, query: RecallQuery, now: datetime
    ) -> list[ScoredMemory]:
        wanted = tokens(query.text)
        eligible = [
            item
            for item in self._items.values()
            if item.status == "active"
            and readable(ctx, item.owner)
            and self._allowed(item, query.bot_id)
            and (item.valid_until is None or item.valid_until > now)
            and (not query.kinds or item.kind in query.kinds)
            and in_scopes(item.scope_id, query.scopes, query.descendants) is not None
        ]
        text_hits = []
        for item in eligible:
            overlap = len(wanted & tokens(f"{item.summary or ''} {item.content}"))
            if overlap:
                text_hits.append((-overlap, item.id))
        text_ranks = {
            memory_id: rank
            for rank, (_, memory_id) in enumerate(sorted(text_hits)[:CANDIDATES], start=1)
        }
        vector_ranks: dict[UUID, int] = {}
        if query.embedding is not None:
            target = query.embedding
            distances = sorted(
                (_cosine_distance(stored.vector, target.vector), item.id)
                for item in eligible
                if (stored := self._embeddings.get((item.id, target.model))) is not None
                and len(stored.vector) == len(target.vector)
            )
            vector_ranks = {
                memory_id: rank
                for rank, (_, memory_id) in enumerate(distances[:CANDIDATES], start=1)
            }
        chosen = [item for item in eligible if item.id in text_ranks or item.id in vector_ranks]
        results = score(chosen, text_ranks, vector_ranks, query, now)
        if query.touch:
            for entry in results:
                if can_write(ctx, entry.item.owner):
                    self._items[entry.item.id] = replace(
                        entry.item, last_used_at=now, use_count=entry.item.use_count + 1
                    )
        return results

    async def search(
        self,
        ctx: TenantContext,
        text: str,
        *,
        limit: int = 20,
        at: datetime | None = None,
        bot_id: UUID | None = None,
    ) -> list[MemoryItem]:
        if not text.strip() or len(text) > 500 or not 1 <= limit <= 100:
            raise InvalidMemory
        wanted = tokens(text)
        found = [
            item
            for item in self._items.values()
            if item.status == "active"
            and readable(ctx, item.owner)
            and self._allowed(item, bot_id)
            and (at is None or item.valid_until is None or item.valid_until > at)
            and wanted
            and wanted <= tokens(f"{item.summary or ''} {item.content}")
        ]
        found.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        return found[:limit]
