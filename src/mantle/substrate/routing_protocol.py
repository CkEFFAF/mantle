"""Personal routing profiles: profile name to an ordered list of bindings (m27 §4.3)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext


class ProfileNotFound(LookupError):
    pass


class ProfileConflict(ValueError):
    def __init__(self, current: int | None) -> None:
        super().__init__("Routing profile version conflict")
        self.current = current


@dataclass(frozen=True, slots=True)
class RoutingProfile:
    profile: str
    bindings: list[JsonObject]
    version: int
    updated_at: datetime


class RoutingStore(Protocol):
    async def profiles(self, ctx: TenantContext) -> list[RoutingProfile]: ...

    async def put(
        self,
        ctx: TenantContext,
        profile: str,
        bindings: list[JsonObject],
        expected_version: int | None,
        now: datetime,
    ) -> RoutingProfile:
        """Create the profile (``expected_version`` None) or replace that version of it."""
        ...

    async def delete(self, ctx: TenantContext, profile: str) -> None: ...
