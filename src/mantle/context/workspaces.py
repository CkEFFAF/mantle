"""Validate workspace overrides against the current user's resources (m35 §4.2)."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictBool, ValidationError

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.channels_protocol import ChannelStore
from mantle.substrate.connectors_protocol import ConnectorStore
from mantle.substrate.inbox_protocol import InboxStore, QuietHours
from mantle.substrate.routing_protocol import RoutingStore
from mantle.substrate.scopes_protocol import ScopeStore, can_read, can_write, user_root
from mantle.substrate.workspaces_protocol import InvalidSetting, NotFound, Workspace

type ScopePath = Annotated[str, Field(min_length=1, max_length=768)]
type Profile = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]


type Pin = Annotated[str, Field(pattern=r"^(bot|chat):[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]


class _Panel(BaseModel):
    """A panel the user made for this workspace. The body is plain text: Markdown for a note, one
    ``- [ ] item`` a line for a list, one ``title | address`` a line for links."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id: Annotated[str, Field(pattern=r"^[a-z0-9]{4,12}$")]
    kind: Literal["note", "list", "links"]
    title: Annotated[str, Field(min_length=1, max_length=20, pattern=r"^[^\x00-\x1f]+$")]
    body: Annotated[str, Field(max_length=8000, pattern=r"^[^\x00]*$")] = ""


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
    pins: list[Pin] | None = Field(None, alias="ui.pins", max_length=20)
    """Bots and chats kept at the top of the sidebar. Only the client reads them."""
    panels: list[_Panel] | None = Field(None, alias="ui.panels", max_length=12)


class ResolvedSetting(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    value: JsonValue
    source: Literal["instance", "user", "workspace"] = "instance"
    available: bool = True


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
        if any(
            len(v) != len(set(v))
            for v in (channels, item.read or (), item.pins or (), [p.id for p in item.panels or ()])
        ):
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

    async def effective(
        self,
        ctx: TenantContext,
        inbox: InboxStore,
        workspace: Workspace | None = None,
        *,
        connectors: ConnectorStore | None = None,
    ) -> dict[str, ResolvedSetting]:
        """Return safe display values. A missing reference never widens an explicit selection."""
        root = user_root(ctx.user_id)
        if workspace and workspace.scope_id != f"{root}/domain:{workspace.key}":
            raise NotFound
        prefs = await inbox.preferences(ctx)
        profiles = {p.profile for p in await self._routing.profiles(ctx)}
        channels = await self._channels.list_channels(ctx)
        enabled: list[JsonValue] = [
            str(c.id) for c in channels if c.enabled and c.verified_at is not None
        ]
        quiet = prefs.quiet_hours
        result = {
            "routing.profile": ResolvedSetting(
                value="chat", source="user" if "chat" in profiles else "instance"
            ),
            "notify.channels": ResolvedSetting(
                value=enabled, source="user" if channels else "instance"
            ),
            "notify.quiet_hours": ResolvedSetting(
                value={"start": quiet.start, "end": quiet.end, "tz": quiet.time_zone}
                if quiet.enabled
                else None,
                source="user" if prefs.version else "instance",
            ),
            "memory.write_scope": ResolvedSetting(value=None),
            "memory.read_scopes": ResolvedSetting(value=[root]),
            "automation.paused": ResolvedSetting(value=False),
            "connectors.enabled": ResolvedSetting(value=[]),
            "budget.daily_cents": ResolvedSetting(value=None),
        }
        if workspace is None:
            return result
        if connectors is not None:
            assigned = await connectors.assigned(ctx, workspace.id)
            if assigned:
                result["connectors.enabled"] = ResolvedSetting(
                    value=[str(key) for key in assigned], source="workspace"
                )
        for key, value in workspace.settings.items():
            if key not in result or key == "connectors.enabled":
                continue
            available = True
            if key == "notify.channels" and isinstance(value, list):
                selected: list[JsonValue] = [v for v in value if v in enabled]
                available = len(selected) == len(value)
                value = selected
            elif key == "routing.profile" and isinstance(value, str):
                available = value in self._profiles or value in profiles
                if not available:
                    value = None
            elif key == "memory.read_scopes" and isinstance(value, list):
                paths: list[JsonValue] = [root]
                for path in value:
                    if path == root:
                        continue
                    scope = await self._scopes.get(ctx, path) if isinstance(path, str) else None
                    if scope and scope.status == "active" and can_read(ctx, scope.owner):
                        paths.append(scope.id)
                    else:
                        available = False
                value = paths
            elif key == "memory.write_scope" and isinstance(value, str):
                scope = await self._scopes.get(ctx, value)
                if not scope or scope.status != "active" or not can_write(ctx, scope.owner):
                    available = False
                    value = None
            result[key] = ResolvedSetting(value=value, source="workspace", available=available)
        return result
