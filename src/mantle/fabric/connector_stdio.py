"""Owner-only MCP discovery and one-shot dispatch over an authenticated device link."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from contextlib import suppress
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.connectors_protocol import ConnectorNotFound, ConnectorTool, DeviceStdio
from mantle.substrate.devices_protocol import DeviceRegistry

from .connector_catalog import _call_schema_accepts, _catalog_snapshot
from .connector_discovery import (
    CALL_TIMEOUT,
    DISCOVERY_TIMEOUT,
    ConnectorDiscoveryError,
    UntrustedConnectorText,
    _call_request,
    _call_text,
)
from .links import DeviceLinks, DeviceUnavailable


class DeviceConnectors:
    def __init__(self, links: DeviceLinks | None, devices: DeviceRegistry, ids: IdSource) -> None:
        self._links = links
        self._devices = devices
        self._ids = ids

    def connection(self, ctx: TenantContext, device_id: UUID) -> UUID | None:
        if self._links is None or not {"invoke.v1", "connector.stdio.v1"} <= (
            self._links.online(ctx.user_id, device_id) or frozenset()
        ):
            return None
        return self._links.connection(ctx.user_id, device_id)

    async def require(self, ctx: TenantContext, target: DeviceStdio) -> UUID:
        row = await self._devices.get(ctx, target.device_id)
        if (
            row is None
            or row.id != target.device_id
            or row.owner_id != ctx.user_id
            or row.revoked_at is not None
        ):
            raise ConnectorNotFound
        current = self.connection(ctx, target.device_id)
        if current is None:
            raise DeviceUnavailable("Device connector offline")
        return current

    async def _send(
        self,
        ctx: TenantContext,
        target: DeviceStdio,
        session: UUID,
        op: str,
        params: JsonObject,
        timeout: float,
        connection: UUID,
        check: Callable[[], Awaitable[None]] | None = None,
    ) -> JsonValue:
        if self._links is None or connection != self.connection(ctx, target.device_id):
            raise DeviceUnavailable("Device connector offline")

        permitted = False

        async def guard() -> None:
            nonlocal permitted
            if connection != await self.require(ctx, target):
                raise DeviceUnavailable("Device connector changed")
            if check is not None:
                await check()
            permitted = True

        result = await self._links.invoke(
            ctx.user_id,
            target.device_id,
            op,
            {"session": session.hex, "command_ref": target.command_ref, **params},
            run_id=session,
            timeout_s=timeout,
            before_send=guard,
        )
        if not permitted or not result.ok:
            raise DeviceUnavailable("Device connector unavailable")
        if connection != await self.require(ctx, target):
            raise DeviceUnavailable("Device connector changed")
        return result.data

    async def discover(self, ctx: TenantContext, target: DeviceStdio) -> tuple[ConnectorTool, ...]:
        try:
            async with asyncio.timeout(DISCOVERY_TIMEOUT):
                data = await self._send(
                    ctx,
                    target,
                    self._ids(),
                    "connector.open",
                    {"hold": False},
                    DISCOVERY_TIMEOUT,
                    await self.require(ctx, target),
                )
                tools, _ = _catalog_snapshot(data)
                return tools
        except ConnectorNotFound:
            raise
        except Exception:  # noqa: BLE001 - never forward device diagnostics.
            pass
        raise ConnectorDiscoveryError("unreachable")

    async def call(
        self,
        ctx: TenantContext,
        target: DeviceStdio,
        tool: ConnectorTool,
        arguments: JsonObject,
        before_call: Callable[[], Awaitable[None]],
    ) -> UntrustedConnectorText:
        # Snapshot before the first await. Never send inputs with discovery.
        params = json.loads(_call_request(tool.name, arguments))["params"]
        session = self._ids()
        connection = await self.require(ctx, target)
        consumed = False
        try:
            async with asyncio.timeout(CALL_TIMEOUT):
                data = await self._send(
                    ctx,
                    target,
                    session,
                    "connector.open",
                    {"hold": True},
                    DISCOVERY_TIMEOUT,
                    connection,
                )
                tools, schema = _catalog_snapshot(data, tool.name)
                if (
                    tool not in tools
                    or schema is None
                    or not _call_schema_accepts(schema, params["arguments"])
                ):
                    raise ValueError("Device tool or arguments changed")
                reply = await self._send(
                    ctx,
                    target,
                    session,
                    "connector.call",
                    params,
                    CALL_TIMEOUT,
                    connection,
                    before_call,
                )
                consumed = True
                if not isinstance(reply, dict):
                    raise ValueError("Invalid device response")
                return _call_text(dict(reply), [])
        finally:
            # Cleanup is not a retry. The device also expires abandoned sessions.
            if not consumed:
                with suppress(Exception):
                    async with asyncio.timeout(2):
                        await self._send(ctx, target, session, "connector.close", {}, 2, connection)
