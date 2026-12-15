from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext


class RuntimePort(Protocol):
    """Boundary for the runtime package."""


@dataclass(frozen=True, slots=True)
class DeviceView:
    id: UUID
    name: str
    online: bool
    features: frozenset[str]


@dataclass(frozen=True, slots=True)
class InvokeOutcome:
    ok: bool
    data: JsonValue = None
    error_code: str | None = None
    error: str | None = None
    measured: Callable[[int], None] | None = None


type ProgressSink = Callable[[float], Awaitable[None]]
type LogSink = Callable[[str, str], Awaitable[None]]


class DeviceBridge(Protocol):
    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        raise NotImplementedError

    async def invoke(
        self,
        ctx: TenantContext,
        device_id: UUID,
        op: str,
        args: dict[str, JsonValue],
        *,
        run_id: UUID,
        timeout_s: float,
        on_log: LogSink | None = None,
        on_progress: ProgressSink | None = None,
        lease_epoch: int | None = None,
    ) -> InvokeOutcome:
        """Raises ``DeviceOffline`` when the device cannot be reached."""
        raise NotImplementedError


class DeviceOffline(Exception):
    pass
