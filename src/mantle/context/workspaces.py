"""Validate workspace overrides against the current user's resources (m35 §4.2)."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.channels_protocol import ChannelStore
from mantle.substrate.inbox_protocol import QuietHours
from mantle.substrate.routing_protocol import RoutingStore
from mantle.substrate.scopes_protocol import ScopeStore, can_read, can_write
from mantle.substrate.workspaces_protocol import InvalidSetting, NotFound

type ScopePath = Annotated[str, Field(min_length=1, max_length=768)]
type Profile = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]


class _Quiet(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    start: str
    end: str
    tz: str


class _Overrides(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    profile: Profile | None = Field(None, alias="routing.profile")
    channels: list[str] | None = Field(None, alias="notify.channels", max_length=64)
    quiet: _Quiet | None = Field(None, alias="notify.quiet_hours")
    write: ScopePath | None = Field(None, alias="memory.write_scope")
    read: list[ScopePath] | None = Field(None, alias="memory.read_scopes", max_length=32)
    paused: StrictBool | None = Field(None, alias="automation.paused")
    cents: int | None = Field(None, alias="budget.daily_cents", ge=0, le=2**31 - 1)


class WorkspaceSettings:
    def __init__(
        self,
        scopes: ScopeStore,
        routing: RoutingStore,
        channels: ChannelStore,
        profiles: tuple[str, ...],
    ) -> None:
        self._scopes, self._routing, self._channels = scopes, routing, channels
        self._profiles = profiles

    async def validate(self, ctx: TenantContext, patch: JsonObject) -> JsonObject:
        """Allow resetting a known key with null. Unknown and read-only keys always fail."""
        try:
            item = _Overrides.model_validate(patch)
            if item.quiet:
                QuietHours(
                    enabled=True,
                    start=item.quiet.start,
                    end=item.quiet.end,
                    time_zone=item.quiet.tz,
                )
            channels = [UUID(v) for v in item.channels or ()]
        except (ValidationError, ValueError):
            raise InvalidSetting from None
        if (
            item.profile
            and item.profile not in self._profiles
            and not any(row.profile == item.profile for row in await self._routing.profiles(ctx))
        ):
            raise InvalidSetting
        if len(channels) != len(set(channels)) or len(item.read or ()) != len(set(item.read or ())):
            raise InvalidSetting
        if channels:
            available = {c.id: c for c in await self._channels.list_channels(ctx)}
            for channel_id in channels:
                if channel_id not in available:
                    raise NotFound
                target = available[channel_id]
                if not target.enabled or target.verified_at is None:
                    raise InvalidSetting
        for path in dict.fromkeys([*(item.read or ()), *([item.write] if item.write else [])]):
            scope = await self._scopes.get(ctx, path)
            if not scope or not can_read(ctx, scope.owner):
                raise NotFound
            if (
                scope.status != "active"
                or scope.owner.kind == "global"
                or (path == item.write and not can_write(ctx, scope.owner))
            ):
                raise InvalidSetting
        values: JsonObject = item.model_dump(by_alias=True, exclude_unset=True, mode="json")
        if item.channels is not None:
            values["notify.channels"] = [str(v) for v in channels]
        return values
