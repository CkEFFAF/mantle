"""What ran on a device, read from the records each kind of work already keeps."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

type WorkKind = Literal["task", "experiment", "transfer"]
type WorkState = Literal["running", "waiting", "paused", "done", "failed", "cancelled"]


@dataclass(frozen=True, slots=True)
class DeviceWork:
    id: UUID
    device_id: UUID
    kind: WorkKind
    title: str
    state: WorkState
    started_at: datetime
    ended_at: datetime | None = None
    error_code: str | None = None

    @property
    def active(self) -> bool:
        return self.state == "running"


@dataclass(frozen=True, slots=True)
class LinkChange:
    at: datetime
    online: bool


class DeviceActivityStore(Protocol):
    async def recent(
        self, ctx: TenantContext, device_id: UUID, limit: int = 50
    ) -> Sequence[DeviceWork]:
        """The newest work of one device, latest start first."""
        ...

    async def link_changes(
        self, ctx: TenantContext, device_id: UUID, limit: int = 20
    ) -> Sequence[LinkChange]:
        """The latest times the device came or went."""
        ...

    async def running(self, ctx: TenantContext) -> Mapping[UUID, DeviceWork]:
        """The latest started job still running on each device that has one."""
        ...
