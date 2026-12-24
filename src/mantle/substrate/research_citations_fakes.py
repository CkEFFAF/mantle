"""In-memory checked quotes."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_citations_protocol import MAX_MARKS, Citation, Material
from .research_protocol import check_scope
from .research_refs_protocol import Ref


@dataclass
class InMemoryCitationStore:
    materials: dict[tuple[UUID, str], list[Material]] = field(default_factory=dict)
    rows: dict[UUID, list[Citation]] = field(default_factory=dict)

    async def material(
        self, ctx: TenantContext, scope: str, refs: Sequence[Ref]
    ) -> list[Material | None]:
        check_scope(ctx, scope)
        known = self.materials.get((ctx.user_id, scope), [])
        return [
            next(
                (
                    m
                    for m in known
                    if m.entry.kind == ref.kind
                    and (m.entry.ref == ref.raw if ref.id is None else m.entry.id == ref.id)
                ),
                None,
            )
            for ref in refs
        ]

    async def keep(
        self, ctx: TenantContext, draft: Citation, work: UnitOfWork | None = None
    ) -> Citation:
        check_scope(ctx, draft.scope_id)
        rows = self.rows.setdefault(ctx.user_id, [])

        def source(c: Citation) -> tuple[object, ...]:
            return (c.scope_id, c.ref, c.device_id, c.path, c.quote)

        for i, had in enumerate(rows):
            if source(had) == source(draft):
                rows[i] = replace(
                    had,
                    checked_at=draft.checked_at,
                    line=draft.line,
                    sha256=draft.sha256,
                    device_name=draft.device_name,
                )
                return rows[i]
        last = max((c.number for c in rows if c.scope_id == draft.scope_id), default=0)
        rows.append(replace(draft, number=last + 1))
        return rows[-1]

    async def numbered(
        self,
        ctx: TenantContext,
        scope: str,
        numbers: Sequence[int],
        work: UnitOfWork | None = None,
    ) -> list[Citation]:
        check_scope(ctx, scope)
        wanted = set(numbers[:MAX_MARKS])
        rows = [
            c for c in self.rows.get(ctx.user_id, []) if c.scope_id == scope and c.number in wanted
        ]
        return sorted(rows, key=lambda c: c.number)
