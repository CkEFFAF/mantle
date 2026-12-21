"""Tenant-scoped PostgreSQL storage for personal MCP connectors."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

import asyncpg
from pydantic import SecretStr

from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext

from .connectors_protocol import (
    Connector,
    ConnectorConflict,
    ConnectorCredentialUnavailable,
    ConnectorDraft,
    ConnectorNotFound,
    ConnectorPatch,
    ConnectorStatus,
    ConnectorTool,
    ConnectorToolChange,
    DeviceStdio,
    ToolPolicy,
    connector_event,
    new_connector,
    refresh_connector,
    update_connector,
)
from .database import Connection, Database
from .events import PostgresEventLog
from .inbox_delivery import schedule_notice
from .protocol import Owner, require_tenant
from .registry import tenant_query

_COLUMNS = """
    c.id, c.owner_id, c.name, c.url, c.auth_kind, c.tools, c.tool_policy, c.status, c.checked_at,
    c.version, c.created_at, c.updated_at, c.device_id, c.command_ref, ARRAY(
        SELECT w.workspace_id FROM public.connector_workspaces AS w
        WHERE w.owner_id=c.owner_id AND w.owner_kind=c.owner_kind AND w.connector_id=c.id
        ORDER BY w.workspace_id
    ) AS workspaces
"""
_FROM = " FROM public.connectors AS c WHERE c.owner_id=$1 AND c.owner_kind='user'"
_LIST = "SELECT " + _COLUMNS + _FROM + ' ORDER BY c.name COLLATE "C", c.id'
_GET = "SELECT " + _COLUMNS + _FROM + " AND c.id=$2"
_EXISTS = "SELECT 1" + _FROM + " AND c.id=$2"
_LOCK = _GET + " FOR UPDATE OF c"
_CREDENTIAL = "SELECT c.url, c.version, c.secret, c.secret_kid" + _FROM + " AND c.id=$2"
_INSERT = """
    INSERT INTO public.connectors (
        owner_kind,owner_id,id,name,url,auth_kind,secret,secret_kid,tools,tool_policy,
        status,checked_at,created_at,updated_at,transport,device_id,command_ref
    ) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$12,$13,$14,$15)
"""
_UPDATE = """
    UPDATE public.connectors SET name=$3, auth_kind=$4,
      secret=CASE WHEN $5 THEN $6 ELSE secret END,
      secret_kid=CASE WHEN $5 THEN $7 ELSE secret_kid END,
      tools=$8, tool_policy=$9, status=$10, checked_at=$11, version=$12, updated_at=$13
    WHERE owner_id=$1 AND owner_kind='user' AND id=$2
"""
_DELETE = "DELETE FROM public.connectors WHERE owner_id=$1 AND owner_kind='user' AND id=$2"
_CLEAR_WORKSPACES = """
    DELETE FROM public.connector_workspaces
    WHERE owner_id=$1 AND owner_kind='user' AND connector_id=$2
"""
_ASSIGNED = """
    SELECT connector_id FROM public.connector_workspaces
    WHERE owner_id=$1 AND owner_kind='user' AND workspace_id=$2
    ORDER BY connector_id
"""
_LINK_WORKSPACES = """
    INSERT INTO public.connector_workspaces (owner_kind,owner_id,connector_id,workspace_id)
    SELECT 'user',$1,$2,workspace_id FROM pg_catalog.unnest($3::uuid[]) AS workspace_id
"""
_CHANGES = """
    SELECT id, connector_id, at, added, removed, changed, acknowledged
    FROM public.connector_tool_changes
    WHERE owner_id=$1 AND owner_kind='user' AND connector_id=$2
    ORDER BY at DESC,id DESC
"""
_CHANGE = """
    INSERT INTO public.connector_tool_changes (
        owner_kind,owner_id,connector_id,id,at,added,removed,changed
    ) VALUES ('user',$1,$2,$3,$4,$5,$6,$7)
"""
_ACKNOWLEDGE = """
    UPDATE public.connector_tool_changes SET acknowledged=true
    WHERE owner_id=$1 AND owner_kind='user' AND connector_id=$2 AND NOT acknowledged
"""


class _Sealed(Protocol):
    @property
    def key_id(self) -> str: ...

    @property
    def ciphertext(self) -> bytes: ...


class ConnectorCipher(Protocol):
    def encrypt(self, credential_id: UUID, data: bytes, *, context: bytes = b"") -> _Sealed: ...

    def decrypt(
        self, credential_id: UUID, ciphertext: bytes, key_id: str, *, context: bytes = b""
    ) -> bytes: ...


def _binding(owner: UUID, url: str) -> bytes:
    return b"mantle.connector.http\x00" + owner.bytes + url.encode("ascii")


def _connector(row: asyncpg.Record) -> Connector:
    return Connector(
        row["id"],
        Owner.user(row["owner_id"]),
        row["name"],
        row["url"] or "",
        row["auth_kind"],
        tuple(ConnectorTool.model_validate(tool) for tool in row["tools"]),
        {name: ToolPolicy.model_validate(policy) for name, policy in row["tool_policy"].items()},
        tuple(row["workspaces"]),
        row["status"],
        row["checked_at"],
        row["version"],
        row["created_at"],
        row["updated_at"],
        DeviceStdio(row["device_id"], row["command_ref"]) if row["device_id"] else None,
    )


def _change(row: asyncpg.Record) -> ConnectorToolChange:
    return ConnectorToolChange(
        row["id"],
        row["connector_id"],
        row["at"],
        tuple(row["added"]),
        tuple(row["removed"]),
        tuple(row["changed"]),
        row["acknowledged"],
    )


def _tools(row: Connector) -> list[dict[str, object]]:
    return [tool.model_dump(mode="json") for tool in row.tools]


def _policies(row: Connector) -> dict[str, dict[str, object]]:
    return {name: policy.model_dump(mode="json") for name, policy in row.tool_policy.items()}


async def _locked(
    conn: Connection, ctx: TenantContext, connector_id: UUID, expected: int
) -> Connector:
    row = await conn.fetchrow(_LOCK, ctx.user_id, connector_id)
    if row is None:
        raise ConnectorNotFound
    if row["version"] != expected:
        raise ConnectorConflict(row["version"])
    return _connector(row)


async def _replace_workspaces(conn: Connection, row: Connector) -> None:
    await conn.execute(_CLEAR_WORKSPACES, row.owner.id, row.id)
    try:
        await conn.execute(_LINK_WORKSPACES, row.owner.id, row.id, row.workspaces)
    except asyncpg.ForeignKeyViolationError:
        raise ConnectorNotFound from None


async def _save(
    conn: Connection, row: Connector, *, update_secret: bool = False, sealed: _Sealed | None = None
) -> None:
    try:
        await conn.execute(
            _UPDATE,
            row.owner.id,
            row.id,
            row.name,
            row.auth_kind,
            update_secret,
            sealed.ciphertext if sealed else None,
            sealed.key_id if sealed else None,
            _tools(row),
            _policies(row),
            row.status,
            row.checked_at,
            row.version,
            row.updated_at,
        )
    except asyncpg.UniqueViolationError:
        raise ConnectorConflict from None


class PostgresConnectorStore:
    def __init__(
        self, database: Database, events: PostgresEventLog, cipher: ConnectorCipher, ids: IdSource
    ) -> None:
        self._database = database
        self._events = events
        self._cipher = cipher
        self._ids = ids

    def _seal(self, row: Connector, secret: SecretStr | None) -> _Sealed | None:
        if secret is None:
            return None
        return self._cipher.encrypt(
            row.id,
            secret.get_secret_value().encode("ascii"),
            context=_binding(row.owner.id, row.url),
        )

    @tenant_query
    async def list(self, ctx: TenantContext) -> list[Connector]:
        async with self._database.tenant_transaction(ctx) as conn:
            return [_connector(row) for row in await conn.fetch(_LIST, ctx.user_id)]

    @tenant_query
    async def assigned(self, ctx: TenantContext, workspace_id: UUID) -> tuple[UUID, ...]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_ASSIGNED, ctx.user_id, workspace_id)
        return tuple(row["connector_id"] for row in rows)

    @tenant_query
    async def get(self, ctx: TenantContext, connector_id: UUID) -> Connector | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, connector_id)
            return _connector(row) if row is not None else None

    @tenant_query
    async def create(self, ctx: TenantContext, draft: ConnectorDraft, now: datetime) -> Connector:
        ctx = require_tenant(ctx)
        row = new_connector(ctx, draft, now)
        sealed = self._seal(row, draft.secret)
        async with self._database.unit_of_work(ctx) as work:
            conn = work.connection_for(self._database, ctx)
            try:
                await conn.execute(
                    _INSERT,
                    ctx.user_id,
                    row.id,
                    row.name,
                    row.url or None,
                    row.auth_kind,
                    sealed.ciphertext if sealed else None,
                    sealed.key_id if sealed else None,
                    _tools(row),
                    _policies(row),
                    row.status,
                    row.checked_at,
                    now,
                    row.transport,
                    row.stdio.device_id if row.stdio else None,
                    row.stdio.command_ref if row.stdio else None,
                )
            except asyncpg.ForeignKeyViolationError:
                raise ConnectorNotFound from None
            except asyncpg.UniqueViolationError:
                raise ConnectorConflict from None
            await _replace_workspaces(conn, row)
            await self._events.append(ctx, connector_event(row, "created"), uow=work)
        return row

    @tenant_query
    async def update(
        self,
        ctx: TenantContext,
        connector_id: UUID,
        patch: ConnectorPatch,
        now: datetime,
        *,
        if_version: int,
    ) -> Connector:
        async with self._database.unit_of_work(ctx) as work:
            conn = work.connection_for(self._database, ctx)
            current = await _locked(conn, ctx, connector_id, if_version)
            row = update_connector(current, patch, now)
            await _save(
                conn,
                row,
                update_secret=row.auth_kind == "none" or patch.secret is not None,
                sealed=self._seal(row, patch.secret),
            )
            if patch.workspaces is not None:
                await _replace_workspaces(conn, row)
            if patch.acknowledge_changes:
                await conn.execute(_ACKNOWLEDGE, ctx.user_id, row.id)
            await self._events.append(ctx, connector_event(row, "updated"), uow=work)
        return row

    @tenant_query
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
        async with self._database.unit_of_work(ctx) as work:
            conn = work.connection_for(self._database, ctx)
            row, catalog = refresh_connector(
                await _locked(conn, ctx, connector_id, if_version), tools, status, now
            )
            await _save(conn, row)
            await self._events.append(ctx, connector_event(row, "refreshed"), uow=work)
            if catalog is not None and catalog.has_changes:
                change = ConnectorToolChange(
                    self._ids(), row.id, now, catalog.added, catalog.removed, catalog.changed
                )
                await conn.execute(
                    _CHANGE,
                    ctx.user_id,
                    row.id,
                    change.id,
                    change.at,
                    change.added,
                    change.removed,
                    change.changed,
                )
                await self._events.append(
                    ctx, connector_event(row, "tools_changed", change), uow=work
                )
                await schedule_notice(self._database, work, now, "connector", change.id)
        return row

    @tenant_query
    async def changes(
        self, ctx: TenantContext, connector_id: UUID
    ) -> Sequence[ConnectorToolChange]:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_EXISTS, ctx.user_id, connector_id) is None:
                raise ConnectorNotFound
            return [_change(row) for row in await conn.fetch(_CHANGES, ctx.user_id, connector_id)]

    @tenant_query
    async def delete(self, ctx: TenantContext, connector_id: UUID, *, if_version: int) -> None:
        async with self._database.unit_of_work(ctx) as work:
            conn = work.connection_for(self._database, ctx)
            row = await _locked(conn, ctx, connector_id, if_version)
            await conn.execute(_DELETE, ctx.user_id, connector_id)
            await self._events.append(ctx, connector_event(row, "deleted"), uow=work)

    @tenant_query
    async def credential(
        self, ctx: TenantContext, connector_id: UUID, if_version: int
    ) -> SecretStr | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_CREDENTIAL, ctx.user_id, connector_id)
        if row is None:
            raise ConnectorNotFound
        if row["version"] != if_version:
            raise ConnectorConflict(row["version"])
        if row["secret"] is None:
            return None
        try:
            return SecretStr(
                self._cipher.decrypt(
                    connector_id,
                    row["secret"],
                    row["secret_kid"],
                    context=_binding(ctx.user_id, row["url"]),
                ).decode("ascii")
            )
        except ValueError:
            raise ConnectorCredentialUnavailable from None
