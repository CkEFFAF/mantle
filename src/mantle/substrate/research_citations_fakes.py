"""In-memory checked quotes."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_citations_protocol import MAX_COPIES, MAX_MARKS, Citation, Material
from .research_protocol import check_scope
from .research_refs_protocol import MAX_FOUND, Ref, RefKind


@dataclass
class InMemoryCitationStore:
    materials: dict[tuple[UUID, str], list[Material]] = field(default_factory=dict)
    rows: dict[UUID, list[Citation]] = field(default_factory=dict)
    files: dict[tuple[UUID, str], str] = field(default_factory=dict)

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

    async def listed(self, ctx: TenantContext, scope: str, kinds: Sequence[RefKind]) -> list[str]:
        check_scope(ctx, scope)
        known = self.materials.get((ctx.user_id, scope), [])
        return [m.entry.ref for m in known if m.entry.kind in kinds][:MAX_FOUND]

    async def keep(
        self,
        ctx: TenantContext,
        draft: Citation,
        work: UnitOfWork | None = None,
        *,
        text: str | None = None,
    ) -> Citation:
        check_scope(ctx, draft.scope_id)
        rows = self.rows.setdefault(ctx.user_id, [])

        used = sum(len(t.encode()) for (owner, _), t in self.files.items() if owner == ctx.user_id)
        if text is not None and draft.sha256 and "\x00" not in text:
            if used + len(text.encode()) <= MAX_COPIES:
                self.files.setdefault((ctx.user_id, draft.sha256), text)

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
                if had.sha256 and all(c.sha256 != had.sha256 for c in rows):
                    self.files.pop((ctx.user_id, had.sha256), None)
                return self._seen(ctx, rows[i])
        last = max((c.number for c in rows if c.scope_id == draft.scope_id), default=0)
        rows.append(replace(draft, number=last + 1))
        return self._seen(ctx, rows[-1])

    def _seen(self, ctx: TenantContext, row: Citation) -> Citation:
        return replace(row, kept=(ctx.user_id, row.sha256) in self.files)

    async def copy(self, ctx: TenantContext, scope: str, number: int) -> tuple[Citation, str]:
        for row in await self.numbered(ctx, scope, [number]):
            if row.kept:
                return row, self.files[ctx.user_id, str(row.sha256)]
        raise LookupError("copy")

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
            self._seen(ctx, c)
            for c in self.rows.get(ctx.user_id, [])
            if c.scope_id == scope and c.number in wanted
        ]
        return sorted(rows, key=lambda c: c.number)
