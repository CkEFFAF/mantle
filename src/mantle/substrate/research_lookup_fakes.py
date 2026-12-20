"""In-memory projection of the same owner-scoped archive used by the research tools."""

from dataclasses import replace
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_lookup_protocol import (
    LIMIT,
    LINK_KINDS,
    SEARCH_KINDS,
    ResearchEntry,
    compact,
    safe_text,
    validate_lookup,
)
from .research_protocol import Link, ResearchNotFound


class InMemoryResearchLookup:
    def __init__(self) -> None:
        self.active: set[tuple[UUID, str]] = set()
        self.entries: dict[tuple[UUID, str], list[ResearchEntry]] = {}
        self.links: dict[UUID, list[Link]] = {}

    async def lookup(
        self,
        ctx: TenantContext,
        scope: str,
        operation: str,
        *,
        key: UUID | None = None,
        query: str | None = None,
        work: UnitOfWork | None = None,
    ) -> list[ResearchEntry]:
        validate_lookup(ctx, scope, operation, key, query)
        project = (ctx.user_id, scope)
        if project not in self.active:
            raise ResearchNotFound
        items = {(e.kind, e.id): e for e in self.entries.get(project, []) if e.kind in LINK_KINDS}
        if operation == "research.ideas":
            rows = [item for item in items.values() if item.kind == "idea"]
        elif operation == "research.search":
            text = (query or "").strip().lower()
            rows = [
                e
                for e in items.values()
                if e.kind in SEARCH_KINDS
                and text
                in " ".join(safe_text(t) for t in (e.code, e.title, e.status, e.summary)).lower()
            ]
        elif operation == "research.backlinks":
            targets = [k for k in items if k[1] == key and (query is None or k[0] == query)]
            if len(targets) != 1:
                raise ResearchNotFound
            rows = list(
                {
                    replace(items[link.src_kind, link.src_id], rel=link.rel)
                    for link in self.links.get(ctx.user_id, [])
                    if (link.dst_kind, link.dst_id) == targets[0]
                    and (link.src_kind, link.src_id) in items
                }
            )
        else:
            kind = operation.removeprefix("research.")
            if key is None or (kind, key) not in items:
                raise ResearchNotFound
            rows = [items[kind, key]]
            if kind == "idea":
                rows.extend(e for e in items.values() if e.kind == "variant" and e.idea_id == key)
        rows.sort(key=lambda e: (e.kind, e.id, e.rel or ""))
        return [compact(row) for row in rows[:LIMIT]]
