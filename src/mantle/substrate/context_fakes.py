"""In-memory context retrieval from the current fake memory store.

This source exercises permission and matching contracts on memory items. It
does not synthesize any conversation episodes or learning memberships.
"""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust, external_sources

from .context_protocol import ContextPiece, ContextSearch
from .memory_fakes import InMemoryMemoryStore, _cosine_distance
from .memory_protocol import MEMORY_KINDS, MemoryItem, tokens
from .protocol import Owner


class InMemoryContextSource:
    def __init__(self, memory: InMemoryMemoryStore) -> None:
        self._memory = memory

    def _match(self, m: MemoryItem, search: ContextSearch) -> tuple[bool, float | None]:
        terms = tokens(search.text)
        matches = bool(terms and terms <= tokens(f"{m.content} {m.summary or ''}"))
        vector = search.embedding
        if vector and search.text.strip():
            stored = self._memory._embeddings.get((m.id, vector.model))
            if stored and len(stored.vector) == len(vector.vector):
                return matches, 1 - _cosine_distance(stored.vector, vector.vector)
        return matches, None

    async def _eligible(
        self, ctx: TenantContext, search: ContextSearch, *, withheld: bool = False
    ) -> list[MemoryItem]:
        personal = f"user:{ctx.user_id}"
        exact = search.exact_memory_scope
        if exact is not None and (
            search.bot_id is None or exact not in {f"group:{group}" for group in ctx.group_ids}
        ):
            return []
        eligible = []
        for m in self._memory._items.values():
            if exact is not None:
                if m.scope_id != exact or m.kind not in MEMORY_KINDS:
                    continue
            elif not (
                (search.include_personal and m.scope_id == personal)
                or any(
                    r != personal and (m.scope_id == r or m.scope_id.startswith(r + "/"))
                    for r in search.roots
                )
            ):
                continue
            if (
                (search.kinds and m.kind not in search.kinds)
                or (search.since and m.updated_at < search.since)
                or (search.until and m.updated_at >= search.until)
            ):
                continue
            if not self._active(m, search.now, search.include_archived and not withheld):
                continue
            scope = await self._memory._scopes.get(ctx, m.scope_id)
            if scope is None or scope.status != "active":
                continue
            if withheld:
                if (
                    m.sensitivity != "sensitive"
                    or m.owner != Owner.user(ctx.user_id)
                    or search.bot_id is None
                    or m.kind == "knowledge"
                    or (m.readers is not None and not m.readers.allows(search.bot_id))
                ):
                    continue
            elif (search.automatic and m.kind == "knowledge") or not self._memory._allowed(
                m, search.bot_id
            ):
                continue
            eligible.append(m)
        return sorted(eligible, key=lambda m: m.id)

    @staticmethod
    def _active(m: MemoryItem, now: datetime, archived: bool) -> bool:
        return (
            m.status == "active"
            and (m.valid_until is None or m.valid_until > now)
            or (archived and m.status == "archived")
        )

    @staticmethod
    def _piece(ctx: TenantContext, m: MemoryItem) -> ContextPiece:
        return ContextPiece(
            m.id,
            m.scope_id,
            m.kind,
            m.content,
            f"memory:{m.id}",
            content_trust(m.trust, m.provenance, reader=ctx.user_id),
            m.updated_at,
            tier=m.visible_tier(ctx.user_id),
            valid_until=m.valid_until,
            external_sources=external_sources(m.provenance),
        )

    async def sensitive(
        self,
        ctx: TenantContext,
        search: ContextSearch,
        pins: tuple[UUID, ...] = (),
        *,
        profiles: bool = False,
    ) -> tuple[tuple[UUID, str], ...]:
        ids = []
        for m in await self._eligible(ctx, search, withheld=True):
            matches, similarity = self._match(m, search)
            if (
                matches
                or (similarity is not None and similarity >= 0.35)
                or m.id in pins
                or (
                    profiles
                    and m.scope_id == f"user:{ctx.user_id}"
                    and m.kind in ("profile", "preference")
                    and m.tier == "confirmed"
                    and m.trust != "untrusted"
                )
            ):
                ids.append((m.id, m.scope_id))
        return tuple(ids[:32])

    async def candidates(
        self, ctx: TenantContext, search: ContextSearch
    ) -> tuple[ContextPiece, ...]:
        if not search.text.strip():
            return ()
        items = await self._eligible(ctx, search)
        text = []
        scores = {}
        for m in items:
            matched, similarity = self._match(m, search)
            if matched:
                text.append(m.id)
            if similarity is not None:
                scores[m.id] = similarity
        lexical = {key: i for i, key in enumerate(text[:40], 1)}
        vectors = sorted(scores, key=lambda key: -scores[key])
        semantic = {key: i for i, key in enumerate(vectors[:40], 1)}
        return tuple(
            replace(
                self._piece(ctx, m),
                text_rank=lexical.get(m.id),
                vector_rank=semantic.get(m.id),
                similarity=scores.get(m.id) if m.id in semantic else None,
            )
            for m in items
            if m.id in lexical or m.id in semantic
        )

    async def visible_pieces(
        self,
        ctx: TenantContext,
        memories: tuple[UUID, ...],
        episodes: tuple[UUID, ...],
        now: datetime,
        *,
        include_archived: bool,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
        exact_memory_scope: str | None = None,
    ) -> tuple[ContextPiece, ...]:
        if exact_memory_scope is not None and (
            bot_id is None
            or exact_memory_scope not in {f"group:{group}" for group in ctx.group_ids}
        ):
            return ()
        pieces = []
        for key in dict.fromkeys(memories):
            item = await self._memory.get(ctx, key, bot_id=bot_id, run_id=run_id)
            if (
                item
                and (exact_memory_scope is None or item.scope_id == exact_memory_scope)
                and self._active(item, now, include_archived)
            ):
                scope = await self._memory._scopes.get(ctx, item.scope_id)
                if scope and scope.status == "active":
                    pieces.append(self._piece(ctx, item))
        return tuple(pieces)

    async def earlier(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        before: datetime,
        *,
        task_id: UUID | None = None,
        also_tasks: tuple[UUID, ...] = (),
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> tuple[ContextPiece, ...]:
        return ()
