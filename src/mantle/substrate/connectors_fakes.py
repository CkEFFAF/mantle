"""In-memory connector store with the same validation and optimistic concurrency."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from pydantic import SecretStr

from mantle.core.ids import UUID7Source
from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext

from .connectors_protocol import (
    Connector,
    ConnectorConflict,
    ConnectorDraft,
    ConnectorNotFound,
    ConnectorPatch,
    ConnectorStatus,
    ConnectorTool,
    ConnectorToolChange,
    connector_event,
    new_connector,
    refresh_connector,
    update_connector,
)
from .events_protocol import EventDraft

_IDS = UUID7Source()


def _copy(row: Connector) -> Connector:
    return replace(row, tool_policy=dict(row.tool_policy))


class InMemoryConnectorStore:
    def __init__(
        self,
        ids: IdSource = _IDS,
        *,
        workspaces: Mapping[UUID, Collection[UUID]] | None = None,
        devices: Mapping[UUID, Collection[UUID]] | None = None,
    ) -> None:
        self._ids = ids
        self._devices = devices or {}
        self._workspaces = {owner: set(owned) for owner, owned in (workspaces or {}).items()}
        self._rows: dict[tuple[UUID, UUID], Connector] = {}
        self._changes: dict[tuple[UUID, UUID], list[ConnectorToolChange]] = {}
        self._secrets: dict[tuple[UUID, UUID], SecretStr] = {}
        self.events: list[EventDraft] = []

    def _validate_refs(self, row: Connector) -> None:
        if row.stdio and row.stdio.device_id not in self._devices.get(row.owner.id, ()):
            raise ConnectorNotFound
        if not set(row.workspaces) <= self._workspaces.get(row.owner.id, set()):
            raise ConnectorNotFound

    def _check_name(self, row: Connector) -> None:
        if any(
            existing.owner == row.owner and existing.name == row.name and existing.id != row.id
            for existing in self._rows.values()
        ):
            raise ConnectorConflict

    def _require(self, ctx: TenantContext, connector_id: UUID, if_version: int) -> Connector:
        row = self._rows.get((ctx.user_id, connector_id))
        if row is None:
            raise ConnectorNotFound
        if row.version != if_version:
            raise ConnectorConflict(row.version)
        return row

    async def list(self, ctx: TenantContext) -> list[Connector]:
        return sorted(
            (_copy(row) for row in self._rows.values() if row.owner.id == ctx.user_id),
            key=lambda row: (row.name, row.id),
        )

    async def assigned(self, ctx: TenantContext, workspace_id: UUID) -> tuple[UUID, ...]:
        return tuple(
            sorted(
                row.id
                for row in self._rows.values()
                if row.owner.id == ctx.user_id and workspace_id in row.workspaces
            )
        )

    async def get(self, ctx: TenantContext, connector_id: UUID) -> Connector | None:
        row = self._rows.get((ctx.user_id, connector_id))
        return _copy(row) if row is not None else None

    async def create(self, ctx: TenantContext, draft: ConnectorDraft, now: datetime) -> Connector:
        row = new_connector(ctx, draft, now)
        key = (ctx.user_id, row.id)
        if key in self._rows:
            raise ConnectorConflict
        self._check_name(row)
        self._validate_refs(row)
        self._rows[key] = row
        if draft.secret is not None:
            self._secrets[key] = draft.secret
        self.events.append(connector_event(row, "created"))
        return _copy(row)

    async def update(
        self,
        ctx: TenantContext,
        connector_id: UUID,
        patch: ConnectorPatch,
        now: datetime,
        *,
        if_version: int,
    ) -> Connector:
        row = update_connector(self._require(ctx, connector_id, if_version), patch, now)
        self._check_name(row)
        self._validate_refs(row)
        key = (ctx.user_id, row.id)
        self._rows[key] = row
        if patch.secret is not None:
            self._secrets[key] = patch.secret
        elif row.auth_kind == "none":
            self._secrets.pop(key, None)
        if patch.acknowledge_changes:
            self._changes[key] = [
                replace(change, acknowledged=True) for change in self._changes.get(key, ())
            ]
        self.events.append(connector_event(row, "updated"))
        return _copy(row)

    async def refresh(
        self,
        ctx: TenantContext,
        connector_id: UUID,
        tools: tuple[ConnectorTool, ...] | None,
        status: ConnectorStatus,
        now: datetime,
        *,
        if_version: int,
    ) -> Connector:
        row, catalog = refresh_connector(
            self._require(ctx, connector_id, if_version), tools, status, now
        )
        key = (ctx.user_id, row.id)
        if catalog is not None and catalog.has_changes:
            change = ConnectorToolChange(
                self._ids(), row.id, now, catalog.added, catalog.removed, catalog.changed
            )
            self._changes.setdefault(key, []).append(change)
        else:
            change = None
        self._rows[key] = row
        self.events.append(connector_event(row, "refreshed"))
        if change is not None:
            self.events.append(connector_event(row, "tools_changed", change))
        return _copy(row)

    async def changes(
        self, ctx: TenantContext, connector_id: UUID
    ) -> Sequence[ConnectorToolChange]:
        key = (ctx.user_id, connector_id)
        if key not in self._rows:
            raise ConnectorNotFound
        return sorted(self._changes.get(key, ()), key=lambda row: (row.at, row.id), reverse=True)

    async def delete(self, ctx: TenantContext, connector_id: UUID, *, if_version: int) -> None:
        row = self._require(ctx, connector_id, if_version)
        key = (ctx.user_id, connector_id)
        del self._rows[key]
        self._changes.pop(key, None)
        self._secrets.pop(key, None)
        self.events.append(connector_event(row, "deleted"))

    async def credential(
        self, ctx: TenantContext, connector_id: UUID, if_version: int
    ) -> SecretStr | None:
        self._require(ctx, connector_id, if_version)
        return self._secrets.get((ctx.user_id, connector_id))
