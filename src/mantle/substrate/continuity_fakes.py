"""Contract fake with explicit fixtures for the resources visible to each owner."""

from copy import deepcopy
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .continuity_protocol import Draft, Handoff, Instance, Missing, Stale, Template
from .layouts_fakes import InMemoryLayoutStore
from .layouts_protocol import LayoutUnavailable
from .protocol import InvalidUnitOfWork, UnitOfWork


def _check(work: UnitOfWork | None) -> None:
    if work is not None:
        raise InvalidUnitOfWork


class InMemoryContinuityStore:
    def __init__(self) -> None:
        self.builtins: dict[UUID, Template] = {}
        self.layouts = InMemoryLayoutStore()
        self.refs: set[tuple[UUID, str, UUID]] = set()
        self.rows: dict[tuple[UUID, UUID], Template] = {}
        self.copies: dict[tuple[UUID, UUID], Instance] = {}
        self.packets: dict[tuple[UUID, UUID], Handoff] = {}

    async def templates(self, ctx: TenantContext, after: UUID | None, limit: int) -> list[Template]:
        items = [
            *self.builtins.values(),
            *(x for (u, k), x in self.rows.items() if u == ctx.user_id),
        ]
        return deepcopy(
            sorted((t for t in items if after is None or t.id > after), key=lambda t: t.id)[
                : max(1, min(limit, 51))
            ]
        )

    async def get(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> Template:
        _check(work)
        row = self.rows.get((ctx.user_id, key)) or self.builtins.get(key)
        if row is None:
            raise Missing
        return deepcopy(row)

    def _editable(self, user: UUID, key: UUID, expected: int) -> Template:
        row = self.rows.get((user, key))
        if row is None or row.source != "user":
            raise Missing
        if row.version != expected:
            raise Stale
        return row

    async def save(
        self,
        ctx: TenantContext,
        key: UUID,
        draft: Draft,
        expected: int | None,
        *,
        work: UnitOfWork | None = None,
    ) -> Template:
        _check(work)
        if expected is not None and self._editable(ctx.user_id, key, expected).kind != draft.kind:
            raise Stale
        row = Template(
            id=key,
            version=(expected or 0) + 1,
            source="user",
            name=draft.name,
            kind=draft.kind,
            body=draft.body,
        )
        self.rows[ctx.user_id, key] = deepcopy(row)
        return row

    async def delete(
        self, ctx: TenantContext, key: UUID, expected: int, *, work: UnitOfWork | None = None
    ) -> None:
        _check(work)
        self._editable(ctx.user_id, key, expected)
        del self.rows[ctx.user_id, key]

    async def instances(
        self, ctx: TenantContext, before: UUID | None, limit: int
    ) -> list[Instance]:
        rows = []
        for (user, key), i in self.copies.items():
            if user == ctx.user_id and (before is None or key < before):
                source = self.rows.get((user, i.template_id)) or self.builtins.get(i.template_id)
                rows.append(
                    i.model_copy(deep=True, update={"latest": source.version if source else None})
                )
        return sorted(rows, key=lambda i: i.id, reverse=True)[: max(1, min(limit, 51))]

    async def remember(
        self, ctx: TenantContext, instance: Instance, *, work: UnitOfWork | None = None
    ) -> None:
        _check(work)
        row = self.rows.get((ctx.user_id, instance.template_id)) or self.builtins.get(
            instance.template_id
        )
        if not row or (row.version, row.kind, row.body) != (
            instance.version,
            instance.kind,
            instance.body,
        ):
            raise Stale
        self.copies[ctx.user_id, instance.id] = deepcopy(instance)

    async def forget(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        _check(work)
        if not self.copies.pop((ctx.user_id, key), None):
            raise Missing

    async def _validate(self, ctx: TenantContext, h: Handoff) -> None:
        p = h.packet
        if p.to_device and (ctx.user_id, p.to_device) not in self.layouts.devices:
            raise Missing
        if any(r.id and (ctx.user_id, r.kind, r.id) not in self.refs for r in p.refs):
            raise Missing
        if p.layout:
            # Test the same scope and targets without creating a saved layout.
            try:
                self.layouts.check_targets(ctx.user_id, p.layout.draft("Snapshot"))
            except LayoutUnavailable:
                raise Missing from None

    async def transfer(
        self, ctx: TenantContext, handoff: Handoff, *, work: UnitOfWork | None = None
    ) -> None:
        _check(work)
        await self._validate(ctx, handoff)
        if handoff.packet.to_device:
            self.packets[ctx.user_id, handoff.id] = deepcopy(handoff)

    async def handoff(self, ctx: TenantContext, key: UUID) -> Handoff:
        h = self.packets.get((ctx.user_id, key))
        if h is None:
            raise Missing
        await self._validate(ctx, h)
        return deepcopy(h)

    async def withdraw(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        _check(work)
        if not self.packets.pop((ctx.user_id, key), None):
            raise Missing
