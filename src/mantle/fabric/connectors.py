"""Manage the owner's connector catalog and its explicit tool reviews."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import SecretStr

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.connectors_protocol import (
    Connector,
    ConnectorConflict,
    ConnectorCredentialUnavailable,
    ConnectorDraft,
    ConnectorNotFound,
    ConnectorPatch,
    ConnectorStore,
    ConnectorTool,
    ConnectorToolChange,
    DeviceStdio,
    InvalidConnector,
    ToolPolicy,
    validate_connector_configuration,
)
from mantle.substrate.workspaces_protocol import Workspace

from .connector_catalog import InvalidToolReview, confirm_tool_policy
from .connector_discovery import (
    _BEARER_TOKEN,
    ConnectorDiscoveryError,
    ConnectorDiscoveryTransport,
    _valid_endpoint,
    discover_connector_tools,
)
from .connector_stdio import DeviceConnectors


@dataclass(frozen=True, slots=True)
class ToolReview:
    name: str
    input_schema_hash: str
    policy: ToolPolicy


type CheckStatus = Literal["ok", "auth_required", "unreachable"]


@dataclass(frozen=True, slots=True)
class ConnectorCheck:
    status: CheckStatus
    checked_at: datetime
    tool_count: int


class ConnectorCheckFailed(Exception):
    def __init__(self, status: CheckStatus) -> None:
        super().__init__(status)
        self.status = status


def _validate_secret(secret: SecretStr) -> None:
    value = secret.get_secret_value()
    if len(value) > 8192 or not _BEARER_TOKEN.fullmatch(value):
        raise InvalidConnector("Invalid connector credential")


class ConnectorService:
    def __init__(
        self,
        store: ConnectorStore,
        transport: ConnectorDiscoveryTransport,
        clock: Clock,
        *,
        list_workspaces: Callable[[TenantContext], Awaitable[list[Workspace]]],
        devices: DeviceConnectors | None = None,
    ) -> None:
        self._store = store
        self._transport = transport
        self._clock = clock
        self._list_workspaces = list_workspaces
        self._devices = devices

    async def _inspect(
        self, ctx: TenantContext, url: str, secret: SecretStr | None, stdio: DeviceStdio | None
    ) -> tuple[CheckStatus, tuple[ConnectorTool, ...] | None]:
        try:
            if stdio is not None:
                if self._devices is None:
                    raise ConnectorNotFound
                return "ok", await self._devices.discover(ctx, stdio)
            tools = await discover_connector_tools(self._transport, SecretStr(url), bearer=secret)
        except ConnectorDiscoveryError as error:
            if error.reason == "invalid_credentials":
                raise InvalidConnector("Invalid connector credential") from None
            if error.reason == "auth_required":
                return "auth_required", None
            return "unreachable", None
        return "ok", tools

    async def list_connectors(self, ctx: TenantContext) -> list[Connector]:
        return [item for item in await self._store.list(ctx) if _owned(item, ctx)]

    async def get(
        self, ctx: TenantContext, connector_id: UUID, *, if_version: int | None = None
    ) -> Connector:
        item = await self._store.get(ctx, connector_id)
        if item is None or not _owned(item, ctx):
            raise ConnectorNotFound
        if if_version is not None and item.version != if_version:
            raise ConnectorConflict(item.version)
        return item

    async def _stored_secret(self, ctx: TenantContext, item: Connector) -> SecretStr | None:
        secret = await self._store.credential(ctx, item.id, if_version=item.version)
        if (secret is None) != (item.auth_kind == "none"):
            raise ConnectorCredentialUnavailable
        return secret

    async def create(self, ctx: TenantContext, draft: ConnectorDraft) -> Connector:
        validate_connector_configuration(draft)
        if draft.stdio is None and not _valid_endpoint(draft.url):
            raise InvalidConnector("Invalid connector endpoint")
        if draft.workspaces:
            owned = {workspace.id for workspace in await self._list_workspaces(ctx)}
            if not owned.issuperset(draft.workspaces):
                raise ConnectorNotFound
        status, tools = await self._inspect(ctx, draft.url, draft.secret, draft.stdio)
        if tools is None:
            raise ConnectorCheckFailed(status)
        return await self._store.create(ctx, replace(draft, tools=tools), self._clock.now())

    async def update(
        self,
        ctx: TenantContext,
        connector_id: UUID,
        patch: ConnectorPatch,
        reviews: tuple[ToolReview, ...],
        *,
        if_version: int,
    ) -> Connector:
        item = await self.get(ctx, connector_id, if_version=if_version)
        auth_kind = patch.auth_kind if patch.auth_kind is not None else item.auth_kind
        if patch.secret is not None:
            _validate_secret(patch.secret)
        if (auth_kind == "none" and patch.secret is not None) or (
            auth_kind == "bearer" and item.auth_kind == "none" and patch.secret is None
        ):
            raise InvalidConnector("Connector credential and authentication disagree")
        if patch.tool_policy is not None:
            raise InvalidConnector("Connector tool policies require explicit tool reviews")
        policies: dict[str, ToolPolicy] = {}
        for review in reviews:
            if review.name in policies:
                raise InvalidConnector("Duplicate connector tool review")
            if review.policy.enabled and (
                not patch.acknowledge_changes
                or item.status != "ok"
                or item.auth_kind != auth_kind
                or patch.secret is not None
            ):
                raise InvalidConnector(
                    "Enabling connector tools requires a current acknowledged catalog"
                )
            try:
                policies[review.name] = confirm_tool_policy(
                    item.tools,
                    review.name,
                    review.input_schema_hash,
                    enabled=review.policy.enabled,
                    action_class=review.policy.action_class,
                    decision=review.policy.decision,
                )
            except InvalidToolReview:
                raise InvalidConnector("Invalid or stale connector tool review") from None
        return await self._store.update(
            ctx,
            connector_id,
            replace(patch, tool_policy=policies or None),
            self._clock.now(),
            if_version=if_version,
        )

    async def refresh(
        self, ctx: TenantContext, connector_id: UUID, *, if_version: int
    ) -> Connector:
        item = await self.get(ctx, connector_id, if_version=if_version)
        secret = await self._stored_secret(ctx, item)
        status, tools = await self._inspect(ctx, item.url, secret, item.stdio)
        return await self._store.refresh(
            ctx, connector_id, tools, status, self._clock.now(), if_version=if_version
        )

    async def test(
        self, ctx: TenantContext, connector_id: UUID, *, if_version: int
    ) -> ConnectorCheck:
        item = await self.get(ctx, connector_id, if_version=if_version)
        secret = await self._stored_secret(ctx, item)
        status, tools = await self._inspect(ctx, item.url, secret, item.stdio)
        await self.get(ctx, connector_id, if_version=if_version)
        return ConnectorCheck(status, self._clock.now(), len(tools or ()))

    async def changes(self, ctx: TenantContext, connector_id: UUID) -> list[ConnectorToolChange]:
        await self.get(ctx, connector_id)
        return list(await self._store.changes(ctx, connector_id))

    async def delete(self, ctx: TenantContext, connector_id: UUID, *, if_version: int) -> None:
        await self.get(ctx, connector_id, if_version=if_version)
        await self._store.delete(ctx, connector_id, if_version=if_version)


def _owned(item: Connector, ctx: TenantContext) -> bool:
    return item.owner.kind == "user" and item.owner.id == ctx.user_id
