"""The gateway binds every offline result to a dispatched device step."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type Decision = Literal["applied", "duplicate", "fenced", "rejected"]


@dataclass(frozen=True, slots=True)
class Dispatch:
    id: UUID
    run_id: UUID
    device: UUID
    epoch: int
    step: int


@dataclass(frozen=True, slots=True)
class Report:
    seq: int
    dispatch_id: UUID
    run_id: UUID
    epoch: int
    kind: Literal["run.progress", "run.result"]
    payload: JsonObject


@dataclass(frozen=True, slots=True)
class LateResult:
    dispatch: Dispatch
    payload: JsonObject
    received_at: datetime
    adopted_at: datetime | None = None


class DeviceSync(Protocol):
    async def arm(self, ctx: TenantContext, item: Dispatch, now: datetime) -> bool:
        raise NotImplementedError

    async def receive(
        self, ctx: TenantContext, device: UUID, batch: list[Report], now: datetime
    ) -> list[Decision]:
        raise NotImplementedError

    async def outcome(self, ctx: TenantContext, item: Dispatch, now: datetime) -> JsonObject | None:
        raise NotImplementedError

    async def late(self, ctx: TenantContext, run: UUID) -> list[LateResult]:
        raise NotImplementedError

    async def adopt(self, ctx: TenantContext, run: UUID, key: UUID, now: datetime) -> bool:
        raise NotImplementedError
