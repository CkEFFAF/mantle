"""In-memory research objects and the links between them."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_protocol import Link, ResearchNotFound, check_scope
from .research_refs_protocol import (
    MAX_FOUND,
    MAX_REFS,
    MAX_RELATIONS,
    Excerpt,
    Ref,
    RefCard,
    RefEntry,
    RefKind,
    Relation,
    Resolved,
    refs_in,
)

_OLD = datetime.min.replace(tzinfo=UTC)


@dataclass
class InMemoryResearchRefs:
    cards: dict[tuple[UUID, str], list[RefCard]] = field(default_factory=dict)
    links: dict[UUID, list[Link]] = field(default_factory=dict)
    excerpts: dict[tuple[UUID, UUID, str], Excerpt] = field(default_factory=dict)

    def _entries(self, ctx: TenantContext, scope: str) -> list[RefEntry]:
        check_scope(ctx, scope)
        return [card.entry for card in self.cards.get((ctx.user_id, scope), [])]

    async def search(
        self, ctx: TenantContext, scope: str, query: str, kinds: Sequence[RefKind] = ()
    ) -> list[RefEntry]:
        text = query.strip().lower()

        def rank(e: RefEntry) -> int:
            ref = e.ref.lower()
            return (
                0
                if ref == text
                else 1
                if ref.startswith(text)
                else 2
                if text in e.title.lower()
                else 3
            )

        rows = [
            e
            for e in self._entries(ctx, scope)
            if (not kinds or e.kind in kinds)
            and text in " ".join((e.ref, e.title, e.summary)).lower()
        ]
        rows.sort(key=lambda e: (rank(e), -(e.updated_at or _OLD).timestamp(), e.id))
        return rows[:MAX_FOUND]

    async def resolve(self, ctx: TenantContext, scope: str, refs: Sequence[Ref]) -> list[Resolved]:
        entries = self._entries(ctx, scope)
        return [
            Resolved(
                ref.raw,
                next(
                    (
                        e
                        for e in entries
                        if e.kind == ref.kind
                        and (e.ref == ref.raw if ref.id is None else e.id == ref.id)
                    ),
                    None,
                ),
                None if ref.id is None else self.excerpts.get((ctx.user_id, ref.id, ref.anchor)),
            )
            for ref in refs[:MAX_REFS]
        ]

    async def card(self, ctx: TenantContext, scope: str, kind: RefKind, key: UUID) -> RefCard:
        entries = self._entries(ctx, scope)
        found = next(
            (
                card
                for card in self.cards.get((ctx.user_id, scope), [])
                if (card.entry.kind, card.entry.id) == (kind, key)
            ),
            None,
        )
        if found is None:
            raise ResearchNotFound
        out: set[Relation] = set()
        into: set[Relation] = set()
        by_id: dict[tuple[str, UUID], RefEntry] = {(e.kind, e.id): e for e in entries}
        edges = [
            (
                by_id.get((k.src_kind, k.src_id)),
                by_id.get((k.dst_kind, k.dst_id or k.id)),
                k.rel,
                "",
            )
            for k in self.links.get(ctx.user_id, [])
            if k.dst_id is not None and k.origin != "mention"
        ]
        for card in self.cards.get((ctx.user_id, scope), []):
            refs = refs_in(card.body)
            for ref, hit in zip(refs, await self.resolve(ctx, scope, refs), strict=True):
                edges.append((card.entry, hit.entry, "mentions", ref.anchor))
        for source, target, rel, anchor in edges:
            if source is None or target is None or source == target:
                continue
            if source == found.entry:
                out.add(Relation(target, rel, anchor))
            if target == found.entry:
                into.add(Relation(source, rel, anchor))

        def order(rows: set[Relation]) -> tuple[Relation, ...]:
            keyed = sorted(rows, key=lambda r: (r.entry.kind, r.entry.ref, r.rel, r.anchor))
            return tuple(keyed[:MAX_RELATIONS])

        return replace(found, out=order(out), into=order(into))
