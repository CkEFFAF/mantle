"""In-memory run extension store with explicit experiment and variant ownership."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_runs_protocol import RunInfo, RunNotFound, check_run_change


class InMemoryRunInfoStore:
    def __init__(self) -> None:
        self._rows: dict[tuple[UUID, UUID], RunInfo] = {}
        self.variants: set[tuple[UUID, UUID]] = set()
        self.experiments: set[tuple[UUID, UUID]] = set()
        """(owner, experiment id) pairs that exist; tests add to it."""

    async def get(self, ctx: TenantContext, experiment_id: UUID) -> RunInfo:
        try:
            return self._rows[(ctx.user_id, experiment_id)]
        except KeyError:
            raise RunNotFound from None

    async def open_runs(self, ctx: TenantContext) -> list[RunInfo]:
        rows = [r for (o, _), r in self._rows.items() if o == ctx.user_id and r.end_reason is None]
        return sorted(rows, key=lambda r: (r.updated_at or datetime.min, str(r.experiment_id)))[
            :500
        ]

    async def for_variant(self, ctx: TenantContext, variant_id: UUID) -> list[RunInfo]:
        rows = [
            r for (o, _), r in self._rows.items() if o == ctx.user_id and r.variant_id == variant_id
        ]
        return sorted(rows, key=lambda r: r.updated_at or datetime.min, reverse=True)

    async def for_variants(
        self, ctx: TenantContext, variant_ids: list[UUID], each: int
    ) -> list[RunInfo]:
        return [
            r for v in dict.fromkeys(variant_ids) for r in (await self.for_variant(ctx, v))[:each]
        ]

    async def save(self, ctx: TenantContext, info: RunInfo, now: datetime) -> RunInfo:
        if (ctx.user_id, info.experiment_id) not in self.experiments:
            raise RunNotFound
        if info.variant_id is not None and (ctx.user_id, info.variant_id) not in self.variants:
            raise RunNotFound
        check_run_change(self._rows.get((ctx.user_id, info.experiment_id)), info)
        saved = replace(info, updated_at=now)
        self._rows[(ctx.user_id, info.experiment_id)] = saved
        return saved
