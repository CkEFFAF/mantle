from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .sync_protocol import Decision, Dispatch, LateResult, Report


class InMemoryDeviceSync:
    def __init__(
        self,
        owns: Callable[[TenantContext, UUID], bool],
        live: Callable[[TenantContext, Dispatch, datetime], bool],
    ) -> None:
        self.owns = owns
        self.live = live
        self.steps: dict[tuple[UUID, UUID], Dispatch] = {}
        self.reports: dict[tuple[UUID, UUID, int], Report] = {}
        self.results: dict[tuple[UUID, UUID], JsonObject] = {}
        self.late_results: dict[tuple[UUID, UUID], LateResult] = {}

    async def arm(self, ctx: TenantContext, item: Dispatch, now: datetime) -> bool:
        if not self.owns(ctx, item.device) or not self.live(ctx, item, now):
            return False
        if any(
            owner == ctx.user_id
            and (
                d.id == item.id
                or (d.run_id, d.epoch, d.step) == (item.run_id, item.epoch, item.step)
            )
            for (owner, _), d in self.steps.items()
        ):
            return False
        self.steps[ctx.user_id, item.id] = item
        return True

    async def receive(
        self, ctx: TenantContext, device: UUID, batch: list[Report], now: datetime
    ) -> list[Decision]:
        out: list[Decision] = []
        for r in batch:
            key = (ctx.user_id, r.dispatch_id)
            item = self.steps.get(key)
            seq = ctx.user_id, device, r.seq
            if (
                not self.owns(ctx, device)
                or not item
                or (item.device, item.epoch, item.run_id) != (device, r.epoch, r.run_id)
            ):
                out.append("rejected")
            elif seq in self.reports:
                out.append("duplicate" if self.reports[seq] == r else "rejected")
            elif (
                key in self.results
                or key in self.late_results
                or any(
                    owner == ctx.user_id
                    and previous.dispatch_id == r.dispatch_id
                    and (
                        previous.seq >= r.seq
                        or (
                            previous.kind == "run.progress"
                            and r.kind == "run.progress"
                            and int(str(previous.payload["percent"]))
                            >= int(str(r.payload["percent"]))
                        )
                    )
                    for (owner, _, _), previous in self.reports.items()
                )
            ):
                out.append("rejected")
            else:
                self.reports[seq] = r
                active = self.live(ctx, item, now)
                out.append("applied" if active else "fenced")
                if r.kind == "run.result":
                    if active:
                        self.results[key] = r.payload
                    else:
                        self.late_results[key] = LateResult(item, r.payload, now)
        return out

    async def outcome(self, ctx: TenantContext, item: Dispatch, now: datetime) -> JsonObject | None:
        if (
            self.steps.get((ctx.user_id, item.id)) != item
            or not self.owns(ctx, item.device)
            or not self.live(ctx, item, now)
        ):
            return None
        return self.results.get((ctx.user_id, item.id))

    async def late(self, ctx: TenantContext, run: UUID) -> list[LateResult]:
        return sorted(
            [
                r
                for (owner, _), r in self.late_results.items()
                if owner == ctx.user_id and r.dispatch.run_id == run
            ],
            key=lambda r: r.received_at,
            reverse=True,
        )[:100]

    async def adopt(self, ctx: TenantContext, run: UUID, key: UUID, now: datetime) -> bool:
        row = self.late_results.get((ctx.user_id, key))
        if row is None or row.dispatch.run_id != run or row.adopted_at is not None:
            return False
        self.late_results[ctx.user_id, key] = replace(row, adopted_at=now)
        return True
