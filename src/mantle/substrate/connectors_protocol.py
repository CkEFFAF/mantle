"""Personal connector storage and discovery contracts."""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol, Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from mantle.core import context
from mantle.core.permissions import ActionClass, Verdict
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_protocol import EventActor, EventDraft
from .protocol import Owner

MAX_TOOLS = 200
MAX_SNAPSHOT_BYTES = 64 * 1024
MAX_DESCRIPTION_CHARS = 200
TOOL_NAME = r"^[A-Za-z0-9_.-]{1,128}$"
MAX_WORKSPACES = 11
_BEARER = re.compile(r"[A-Za-z0-9._~+/-]+=*")

type ConnectorAuth = Literal["none", "bearer"]
type ConnectorStatus = Literal["ok", "auth_required", "unreachable", "disabled"]


class InvalidCatalog(ValueError):
    """Discovery failed with a fixed explanation."""


class InvalidConnector(ValueError):
    """Connector settings or a tool policy failed validation."""


class ConnectorNotFound(LookupError):
    """A connector or workspace is absent or outside the current tenant."""


class ConnectorConflict(ValueError):
    def __init__(self, current: int | None = None) -> None:
        super().__init__("Connector name or version conflict")
        self.current = current


class ConnectorCredentialUnavailable(RuntimeError):
    """A stored credential could not be authenticated."""


class ConnectorTool(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)

    name: str = Field(pattern=TOOL_NAME)
    description: str = Field(max_length=MAX_DESCRIPTION_CHARS)
    input_schema_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class ToolPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)

    enabled: bool = False
    action_class: ActionClass | None = None
    decision: Verdict | None = None

    @model_validator(mode="after")
    def require_mapping(self) -> Self:
        if self.action_class is None and (self.enabled or self.decision is not None):
            raise ValueError("A connector tool policy requires an action class")
        return self


@dataclass(frozen=True, slots=True)
class CatalogRefresh:
    tools: tuple[ConnectorTool, ...]
    policies: dict[str, ToolPolicy]
    added: tuple[str, ...]
    removed: tuple[str, ...]
    changed: tuple[str, ...]

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.changed)


def tools_by_name(tools: Sequence[ConnectorTool]) -> dict[str, ConnectorTool]:
    by_name = {tool.name: tool for tool in tools}
    if len(by_name) != len(tools):
        raise InvalidCatalog("Invalid or duplicate connector tool name")
    return by_name


def refresh_catalog(
    previous: Sequence[ConnectorTool],
    discovered: Sequence[ConnectorTool],
    policies: Mapping[str, ToolPolicy],
) -> CatalogRefresh:
    """Keep only reviews of tools whose input schema still matches."""
    old, new = tools_by_name(previous), tools_by_name(discovered)
    common = old.keys() & new.keys()
    unchanged = {
        name for name in common if old[name].input_schema_hash == new[name].input_schema_hash
    }
    disabled = ToolPolicy()
    names = sorted(new)
    return CatalogRefresh(
        tools=tuple(new[name] for name in names),
        policies={
            name: policies.get(name, disabled) if name in unchanged else disabled for name in names
        },
        added=tuple(sorted(new.keys() - old.keys())),
        removed=tuple(sorted(old.keys() - new.keys())),
        changed=tuple(sorted(common - unchanged)),
    )


@dataclass(frozen=True, slots=True)
class DeviceStdio:
    device_id: UUID
    command_ref: str

    def __post_init__(self) -> None:
        if not isinstance(self.device_id, UUID) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", self.command_ref
        ):
            raise InvalidConnector("Invalid device connector")


@dataclass(frozen=True, slots=True)
class Connector:
    id: UUID
    owner: Owner
    name: str
    url: str = field(repr=False)
    auth_kind: ConnectorAuth
    tools: tuple[ConnectorTool, ...]
    tool_policy: dict[str, ToolPolicy]
    workspaces: tuple[UUID, ...]
    status: ConnectorStatus
    checked_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    stdio: DeviceStdio | None = None

    @property
    def transport(self) -> Literal["http", "device_stdio"]:
        return "device_stdio" if self.stdio else "http"


@dataclass(frozen=True, slots=True)
class ConnectorDraft:
    id: UUID
    name: str
    url: str = field(repr=False)
    auth_kind: ConnectorAuth = "none"
    secret: SecretStr | None = field(default=None, repr=False)
    workspaces: tuple[UUID, ...] = ()
    tools: tuple[ConnectorTool, ...] = ()
    stdio: DeviceStdio | None = None


@dataclass(frozen=True, slots=True)
class ConnectorPatch:
    name: str | None = None
    workspaces: tuple[UUID, ...] | None = None
    auth_kind: ConnectorAuth | None = None
    secret: SecretStr | None = field(default=None, repr=False)
    tool_policy: Mapping[str, ToolPolicy] | None = None
    acknowledge_changes: bool = False


@dataclass(frozen=True, slots=True)
class ConnectorToolChange:
    id: UUID
    connector_id: UUID
    at: datetime
    added: tuple[str, ...]
    removed: tuple[str, ...]
    changed: tuple[str, ...]
    acknowledged: bool = False


class ConnectorStore(Protocol):
    async def list(self, ctx: TenantContext) -> list[Connector]: ...

    async def assigned(self, ctx: TenantContext, workspace_id: UUID) -> tuple[UUID, ...]: ...

    async def get(self, ctx: TenantContext, connector_id: UUID) -> Connector | None: ...

    async def create(
        self, ctx: TenantContext, draft: ConnectorDraft, now: datetime
    ) -> Connector: ...

    async def update(
        self,
        ctx: TenantContext,
        connector_id: UUID,
        patch: ConnectorPatch,
        now: datetime,
        *,
        if_version: int,
    ) -> Connector: ...

    async def refresh(
        self,
        ctx: TenantContext,
        connector_id: UUID,
        tools: tuple[ConnectorTool, ...] | None,
        status: ConnectorStatus,
        now: datetime,
        *,
        if_version: int,
    ) -> Connector: ...

    async def changes(
        self, ctx: TenantContext, connector_id: UUID
    ) -> Sequence[ConnectorToolChange]: ...

    async def delete(self, ctx: TenantContext, connector_id: UUID, *, if_version: int) -> None: ...

    async def credential(
        self, ctx: TenantContext, connector_id: UUID, if_version: int
    ) -> SecretStr | None: ...


class McpClient(Protocol):
    async def list_tools(
        self, endpoint: str, secret: SecretStr | None
    ) -> tuple[ConnectorTool, ...]: ...

    async def call_tool(
        self, endpoint: str, secret: SecretStr | None, tool: str, arguments: JsonObject
    ) -> JsonObject: ...


def _validate_name(name: str) -> None:
    if not 1 <= len(name) <= 40 or name != name.strip() or not name.isprintable():
        raise InvalidConnector("Invalid connector name")


def _validate_endpoint(url: str) -> None:
    try:
        parts = urlsplit(url)
        valid = parts.scheme == "https" and parts.hostname and parts.port in (None, 443)
    except ValueError:
        valid = False
    if (
        not valid
        or not url.startswith("https://")
        or len(url) > 3072
        or any(c in url for c in ("@", "?", "#", "\\"))
        or not url.isascii()
        or any(not 33 <= ord(c) <= 126 for c in url)
    ):
        raise InvalidConnector("Invalid connector endpoint")


def _validate_secret(auth: ConnectorAuth, secret: SecretStr | None, *, keep: bool = False) -> None:
    value = secret.get_secret_value() if secret is not None else None
    if auth == "none" and value is None:
        return
    if auth == "bearer" and (
        (value is None and keep)
        or (value is not None and len(value) <= 8192 and _BEARER.fullmatch(value))
    ):
        return
    raise InvalidConnector("Invalid connector authentication")


def _workspaces(workspaces: tuple[UUID, ...]) -> tuple[UUID, ...]:
    if len(workspaces) > MAX_WORKSPACES or len(set(workspaces)) != len(workspaces):
        raise InvalidConnector("Invalid connector workspaces")
    return tuple(sorted(workspaces))


def validate_catalog(tools: tuple[ConnectorTool, ...]) -> None:
    if len(tools) > MAX_TOOLS:
        raise InvalidConnector("Invalid connector catalog size")
    try:
        size = len(
            json.dumps([tool.model_dump() for tool in tools], ensure_ascii=False).encode("utf-8")
        )
        tools_by_name(tools)
    except ValueError:
        raise InvalidConnector("Invalid connector catalog") from None
    if size > MAX_SNAPSHOT_BYTES:
        raise InvalidConnector("Invalid connector catalog size")


def validate_connector_configuration(draft: ConnectorDraft) -> None:
    _validate_name(draft.name)
    if draft.stdio is None:
        _validate_endpoint(draft.url)
    elif draft.url != "" or draft.auth_kind != "none":
        raise InvalidConnector("Device connectors cannot use HTTP credentials or endpoints")
    _validate_secret(draft.auth_kind, draft.secret)
    _workspaces(draft.workspaces)


def new_connector(ctx: TenantContext, draft: ConnectorDraft, at: datetime) -> Connector:
    validate_connector_configuration(draft)
    validate_catalog(draft.tools)
    catalog = refresh_catalog((), draft.tools, {})
    return Connector(
        draft.id,
        Owner.user(ctx.user_id),
        draft.name,
        draft.url,
        draft.auth_kind,
        catalog.tools,
        catalog.policies,
        _workspaces(draft.workspaces),
        "ok",
        at,
        1,
        at,
        at,
        draft.stdio,
    )


def update_connector(current: Connector, patch: ConnectorPatch, at: datetime) -> Connector:
    name = current.name if patch.name is None else patch.name
    _validate_name(name)
    auth = current.auth_kind if patch.auth_kind is None else patch.auth_kind
    if current.stdio and auth != "none":
        raise InvalidConnector("Device connectors cannot use HTTP credentials")
    _validate_secret(auth, patch.secret, keep=current.auth_kind == "bearer")
    credential_changed = auth != current.auth_kind or patch.secret is not None
    workspaces = current.workspaces if patch.workspaces is None else _workspaces(patch.workspaces)
    policies = dict(current.tool_policy)
    if patch.tool_policy is not None:
        if not patch.tool_policy.keys() <= policies.keys():
            raise InvalidConnector("Unknown connector tool")
        if (credential_changed or current.status != "ok") and any(
            policy.enabled for policy in patch.tool_policy.values()
        ):
            raise InvalidConnector("Refresh the connector before enabling tools")
        policies.update(patch.tool_policy)
    return replace(
        current,
        name=name,
        auth_kind=auth,
        workspaces=workspaces,
        # An unchanged schema can describe a different account after credential rotation.
        tool_policy={name: ToolPolicy() for name in policies} if credential_changed else policies,
        status="disabled" if credential_changed else current.status,
        checked_at=None if credential_changed else current.checked_at,
        version=current.version + 1,
        updated_at=at,
    )


def refresh_connector(
    current: Connector,
    tools: tuple[ConnectorTool, ...] | None,
    status: ConnectorStatus,
    at: datetime,
) -> tuple[Connector, CatalogRefresh | None]:
    if status not in ("ok", "auth_required", "unreachable", "disabled") or (status == "ok") != (
        tools is not None
    ):
        raise InvalidConnector("Connector status must match the discovery result")
    updated = replace(
        current, status=status, checked_at=at, version=current.version + 1, updated_at=at
    )
    if tools is None:
        return updated, None
    validate_catalog(tools)
    catalog = refresh_catalog(current.tools, tools, current.tool_policy)
    return replace(updated, tools=catalog.tools, tool_policy=catalog.policies), catalog


def connector_event(
    row: Connector,
    operation: Literal["created", "updated", "refreshed", "deleted", "tools_changed"],
    change: ConnectorToolChange | None = None,
) -> EventDraft:
    user = row.owner.id
    data: JsonObject = {"connector_id": str(row.id), "operation": operation, "version": row.version}
    if change is not None:
        data.update(
            change_id=str(change.id),
            added=len(change.added),
            removed=len(change.removed),
            changed=len(change.changed),
        )
    request = context.request_id.get()
    return EventDraft(
        row.owner,
        EventActor("user", user, "session"),
        "connector.tools_changed" if change is not None else "connector.changed",
        data,
        request_id=UUID(request) if request else None,
    )
