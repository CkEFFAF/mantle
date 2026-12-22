"""In-memory copy state with the same revision checks as PostgreSQL."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .transfers_protocol import (
    ACTIVE,
    MAX_PER_DEVICE,
    Change,
    Transfer,
    TransferBusy,
    TransferConflict,
    TransferMissing,
    advance,
)


class InMemoryTransferStore:
    def __init__(
        self,
        owns: Callable[[TenantContext, UUID], bool],
        current: Callable[[TenantContext, UUID, UUID], bool] | None = None,
    ) -> None:
        self.owns = owns
        self.current = current
        self.rows: dict[tuple[UUID, UUID], Transfer] = {}
        self.chunks: dict[tuple[UUID, UUID], list[str]] = {}

    def _capacity(self, ctx: TenantContext, item: Transfer) -> None:
        if item.source_item is not None and (
            not self.current
            or not item.source_version
            or not self.current(ctx, item.source_item, item.source_version)
        ):
            raise TransferMissing
        for d in item.devices():
            if not self.owns(ctx, d):
                raise TransferMissing
            if (
                sum(
                    owner == ctx.user_id
                    and tr.status in ACTIVE
                    and d in (tr.source_device, tr.dest_device)
                    for (owner, _), tr in self.rows.items()
                )
                >= MAX_PER_DEVICE
            ):
                raise TransferBusy

    async def create(self, ctx: TenantContext, item: Transfer) -> None:
        key = ctx.user_id, item.id
        self._capacity(ctx, item)
        if key in self.rows:
            raise TransferConflict
        self.rows[key] = item
        self.chunks[key] = []

    async def get(self, ctx: TenantContext, key: UUID) -> Transfer | None:
        return self.rows.get((ctx.user_id, key))

    async def recent(self, ctx: TenantContext, *, devices_only: bool = False) -> list[Transfer]:
        return sorted(
            [
                item
                for (owner, _), item in self.rows.items()
                if owner == ctx.user_id and (not devices_only or item.source_device is not None)
            ],
            key=lambda t: (t.created_at, t.id),
            reverse=True,
        )[:100]

    async def change(
        self, ctx: TenantContext, item: Transfer, request: Change, now: datetime
    ) -> Transfer:
        key = ctx.user_id, item.id
        row = self.rows.get(key)
        if row is None:
            raise TransferMissing
        if row != item:
            raise TransferConflict
        next_item = advance(row, request, now, self.chunks[key])
        if next_item.status == "running" and row.status != "running":
            self._capacity(ctx, row)
        if request.reset:
            self.chunks[key].clear()
        self.chunks[key].extend(request.chunks)
        if request.chunk:
            self.chunks[key].append(request.chunk)
        self.rows[key] = next_item
        return next_item
