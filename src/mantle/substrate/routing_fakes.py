"""In-memory routing profiles."""

from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .routing_protocol import ProfileConflict, ProfileNotFound, RoutingProfile


class InMemoryRoutingStore:
    def __init__(self) -> None:
        self._profiles: dict[tuple[UUID, str], RoutingProfile] = {}

    async def profiles(self, ctx: TenantContext) -> list[RoutingProfile]:
        return sorted(
            (p for (owner, _), p in self._profiles.items() if owner == ctx.user_id),
            key=lambda p: p.profile,
        )

    async def put(
        self,
        ctx: TenantContext,
        profile: str,
        bindings: list[JsonObject],
        expected_version: int | None,
        now: datetime,
    ) -> RoutingProfile:
        key = (ctx.user_id, profile)
        current = self._profiles.get(key)
        if (current is None) != (expected_version is None) or (
            current is not None and current.version != expected_version
        ):
            raise ProfileConflict(None if current is None else current.version)
        stored = RoutingProfile(
            profile, list(bindings), 1 if current is None else current.version + 1, now
        )
        self._profiles[key] = stored
        return stored

    async def delete(self, ctx: TenantContext, profile: str) -> None:
        if self._profiles.pop((ctx.user_id, profile), None) is None:
            raise ProfileNotFound
