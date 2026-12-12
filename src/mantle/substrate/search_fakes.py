"""In-memory projection of the active names the workspace can search."""

from dataclasses import replace
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .search_protocol import Match, Source, simple_lower, term


class FakeDirectory:
    def __init__(self) -> None:
        self.entries: dict[tuple[UUID, Source], list[Match]] = {}

    async def lookup(self, ctx: TenantContext, kind: Source, query: str, limit: int) -> list[Match]:
        value = term(query)
        rows = self.entries.get((ctx.user_id, kind), [])
        if kind == "user":
            visible = {f"group:{gid}" for gid in ctx.group_ids}
            peers: dict[UUID, Match] = {}
            for row in rows:
                if row.id == ctx.user_id or row.scope_id not in visible:
                    continue
                existing = peers.get(row.id)
                if (
                    not existing
                    or row.updated_at > existing.updated_at
                    or (row.updated_at == existing.updated_at and row.scope_id < existing.scope_id)
                ):
                    peers[row.id] = row
            rows = list(peers.values())
        matches = [
            row
            for row in rows
            if value in simple_lower(row.title) or value in simple_lower(row.snippet)
        ]

        def order(row: Match) -> tuple[bool, bool, bool, float, int]:
            title = simple_lower(row.title)
            return (
                title != value,
                not title.startswith(value),
                value not in title,
                -row.updated_at.timestamp(),
                row.id.int,
            )

        result = sorted(matches, key=order)[: max(1, min(limit, 50))]
        if kind == "task":
            return [replace(row, snippet=row.snippet[:200]) for row in result]
        return result
