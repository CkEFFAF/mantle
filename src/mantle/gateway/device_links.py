"""Bind the v4 device handler to standalone mTLS or the challenge endpoint."""

import asyncio
import logging
import ssl
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from http import HTTPStatus
from uuid import UUID

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from mantle_protocol import (
    MAX_FRAME_BYTES,
    CallResultPayload,
    OutboxAck,
    OutboxBatch,
    OutboxReceipt,
)
from pydantic import JsonValue
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request as UpgradeRequest
from websockets.http11 import Response as UpgradeResponse

from mantle.auth.principal import background_principal
from mantle.core.device_pki import DeviceAuthority
from mantle.core.protocol import Clock, IdSource
from mantle.core.settings import Settings
from mantle.fabric.links import DeviceLinks, DeviceSocket, SocketClosed
from mantle.files.spread import SpreadBlobs
from mantle.runtime.agent_tools import AgentToolCalls
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.devices import PostgresDeviceRegistry, device_link_notifications
from mantle.substrate.devices_protocol import Device
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.paths import PostgresPathStore
from mantle.substrate.sync import PostgresDeviceSync
from mantle.substrate.sync_protocol import Report

from .client_updates import ClientUpdates, load_release
from .device_loads import LoadReader
from .device_work import LinkBridge
from .library_spread import Spreader
from .path_sampling import PathSampler
from .readiness import DatabaseProvider
from .relay_keeper import RelayKeeper

DEVICE_PATH = "/device/v4"
_LOG = logging.getLogger(__name__)


async def _accept_outbox(
    db: Database, clock: Clock, owner: UUID, device_id: UUID, batch: OutboxBatch
) -> OutboxAck:
    reports = [
        Report(
            item.seq,
            UUID(item.dispatch_id),
            UUID(item.run_id),
            item.epoch,
            item.kind,
            item.payload,
        )
        for item in batch.items
    ]
    decisions = await PostgresDeviceSync(db, clock).receive(
        background_principal(owner).tenant(), device_id, reports, clock.now()
    )
    return OutboxAck(
        results=[
            OutboxReceipt(seq=item.seq, result=status)
            for item, status in zip(batch.items, decisions, strict=True)
        ]
    )


class _BrowserSocket:
    def __init__(self, socket: WebSocket) -> None:
        self._socket = socket

    async def recv(self) -> str | bytes:
        incoming = await self._socket.receive()
        if incoming["type"] == "websocket.disconnect":
            raise SocketClosed
        value = incoming.get("bytes")
        return value if isinstance(value, bytes) else str(incoming.get("text", ""))

    async def send(self, data: bytes) -> None:
        try:
            await self._socket.send_bytes(data)
        except WebSocketDisconnect:
            raise SocketClosed from None

    async def close(self, code: int) -> None:
        with suppress(WebSocketDisconnect, RuntimeError):
            await self._socket.close(code)


class _NativeSocket:
    def __init__(self, socket: ServerConnection) -> None:
        self._socket = socket

    async def recv(self) -> str | bytes:
        try:
            return await self._socket.recv()
        except ConnectionClosed:
            raise SocketClosed from None

    async def send(self, data: bytes) -> None:
        try:
            await self._socket.send(data)
        except ConnectionClosed:
            raise SocketClosed from None

    async def close(self, code: int) -> None:
        await self._socket.close(code)


async def _handle(
    app: FastAPI,
    socket: DeviceSocket,
    *,
    challenge: bool,
    peer_certificate: bytes | None = None,
) -> None:
    provider: DatabaseProvider = app.state.databases
    clock: Clock = app.state.device_clock
    links: DeviceLinks = app.state.device_links
    try:
        database = await provider.get()
        if database is None:
            await socket.close(1013)
            return
        store = PostgresDeviceRegistry(database, PostgresEventLog(database, clock))
        await links.serve(socket, store, peer_certificate=peer_certificate, challenge=challenge)
    except CONNECTION_ERRORS:
        _LOG.warning("Device session storage is unavailable")
        with suppress(SocketClosed):
            await socket.close(1013)


def install_challenge(app: FastAPI) -> None:
    @app.websocket(DEVICE_PATH)
    async def challenge(socket: WebSocket) -> None:
        await socket.accept()
        if socket.url.query:
            await socket.close(4400)
            return
        await _handle(app, _BrowserSocket(socket), challenge=True)


def _tls_context(configuration: Settings, authority: DeviceAuthority) -> ssl.SSLContext:
    cert = configuration.device_tls_cert
    key = configuration.device_tls_key
    if cert is None or key is None:
        raise ValueError("Device TLS needs an explicit server certificate and key")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_cert_chain(certfile=cert, keyfile=key)
    context.load_verify_locations(cadata=authority.ca_pem.decode("ascii"))
    return context


def _upgrade(socket: ServerConnection, request: UpgradeRequest) -> UpgradeResponse | None:
    if request.path != DEVICE_PATH:
        return socket.respond(HTTPStatus.NOT_FOUND, "Device endpoint unavailable")
    return None


async def refresh_after_revocation(links: DeviceLinks, device_id: UUID) -> None:
    try:
        await links.refresh(device_id)
    except CONNECTION_ERRORS:
        _LOG.warning("Device revocation notification could not be checked")


async def _watch_revocations(dsn: str, links: DeviceLinks) -> None:
    while True:
        try:
            async with device_link_notifications(dsn) as notices:
                while (device_id := await notices.get()) is not None:
                    await refresh_after_revocation(links, device_id)
        except CONNECTION_ERRORS:
            _LOG.warning("Device notification listener is unavailable")
        await asyncio.sleep(1)


@asynccontextmanager
async def run_device_links(app: FastAPI, config: Settings) -> AsyncIterator[None]:
    if "m1" not in config.features or config.device_endpoint is None:
        yield
        return
    authority: DeviceAuthority = app.state.device_authority
    clock: Clock = app.state.device_clock
    ids: IdSource = app.state.device_ids
    links = DeviceLinks(authority, clock, ids, heartbeat_s=config.device_heartbeat_s)
    app.state.device_links = links
    release = await asyncio.to_thread(load_release, config.device_client_dir)
    app.state.client_updates = ClientUpdates(links, clock, ids, release)

    async def resume(owner: UUID, device_id: UUID) -> None:
        if getattr(app.state, "supervision_clock", None) is None:
            return
        database = await app.state.databases.get()
        if database is not None:
            from .supervision import _supervisor

            tenant = background_principal(owner).tenant()
            if links.on_inventory:
                try:
                    await links.on_inventory(owner, device_id)
                except Exception:
                    _LOG.warning("Agent inventory unavailable on connect", exc_info=True)
            await _supervisor(app, database).resume_waiting(tenant, "device", device_id)

    links.on_online = resume
    if getattr(app.state, "agent_inventory", False):
        from .routes.agents import refresh

        async def inventory(owner: UUID, device_id: UUID) -> None:
            database = await app.state.databases.get()
            if database is not None:
                await refresh(
                    links, database, background_principal(owner).tenant(), device_id, clock, ids
                )

        links.on_inventory = inventory

    if {"m2", "m6"} <= config.features:

        async def accept(owner: UUID, device_id: UUID, batch: OutboxBatch) -> OutboxAck:
            db = await app.state.databases.get()
            if db is None:
                raise SocketClosed
            return await _accept_outbox(db, clock, owner, device_id, batch)

        links.on_outbox = accept

    async def call(
        owner: UUID,
        device_id: UUID,
        run_id: UUID,
        epoch: int,
        tool: str,
        args: dict[str, JsonValue],
    ) -> CallResultPayload:
        from .duty_acp import dispatch_duty_call

        duty_reply = await dispatch_duty_call(app, owner, device_id, run_id, epoch, tool, args)
        if duty_reply is not None:
            return duty_reply
        database = await app.state.databases.get()
        if database is None or getattr(app.state, "supervision_clock", None) is None:
            return CallResultPayload(ok=False, error="Mantle is not ready for tool calls")
        from .supervision import _supervisor

        _supervisor(app, database)  # Builds the tool registry once per process.
        calls: AgentToolCalls = app.state.agent_tool_calls
        outcome = await calls.call(
            background_principal(owner).tenant(), device_id, run_id, epoch, tool, args
        )
        if outcome.ok:
            return CallResultPayload(ok=True, content=outcome.content)
        return CallResultPayload(ok=False, error=outcome.error or "The tool failed")

    if {"m2", "m3"} <= config.features:
        links.on_call = call

    async def native(socket: ServerConnection) -> None:
        tls = socket.transport.get_extra_info("ssl_object")
        certificate = tls.getpeercert(binary_form=True) if isinstance(tls, ssl.SSLObject) else None
        await _handle(app, _NativeSocket(socket), challenge=False, peer_certificate=certificate)

    async with AsyncExitStack() as stack:
        if config.device_auth == "mtls":
            await stack.enter_async_context(
                serve(
                    native,
                    config.device_host,
                    config.device_port,
                    ssl=_tls_context(config, authority),
                    process_request=_upgrade,
                    max_size=MAX_FRAME_BYTES,
                    ping_interval=None,
                    close_timeout=2,
                    compression=None,
                )
            )
        monitor = (
            asyncio.create_task(_watch_revocations(config.database_url.get_secret_value(), links))
            if config.database_url is not None
            else None
        )

        async def sample_routes() -> None:
            sampler = PathSampler(links, clock, ids, app.state.path_locks)
            keeper = RelayKeeper(links, clock, ids, app.state.path_locks)
            app.state.relay_keeper = keeper
            loads = app.state.device_loads = LoadReader(links, clock, ids)
            updates: ClientUpdates = app.state.client_updates
            blobs = getattr(app.state, "library_objects", None)
            spreader = None
            if isinstance(blobs, SpreadBlobs):

                async def bridge() -> LinkBridge | None:
                    db = await app.state.databases.get()
                    return None if db is None else LinkBridge(lambda: links, db, clock)

                spreader = Spreader(links, blobs, bridge, clock, ids)
                app.state.library_spreader = blobs.remote = spreader
            while True:
                await asyncio.sleep(10)
                try:
                    db = await app.state.databases.get()
                    if db is not None:
                        if spreader is not None:
                            spreader.tick()
                        registry = PostgresDeviceRegistry(db, PostgresEventLog(db, clock))

                        async def find(
                            owner: UUID, device: UUID, store: PostgresDeviceRegistry = registry
                        ) -> Device | None:
                            return await store.get(background_principal(owner).tenant(), device)

                        await loads.tick(find)
                        await updates.tick(find)
                        await keeper.tick(PostgresPathStore(db))
                        await sampler.tick(PostgresPathStore(db))
                except CONNECTION_ERRORS:
                    _LOG.warning("Relay sampling storage unavailable")

        sampling = asyncio.create_task(sample_routes()) if {"m2", "m6"} <= config.features else None
        try:
            yield
        finally:
            if sampling is not None:
                sampling.cancel()
                with suppress(asyncio.CancelledError):
                    await sampling
                await app.state.device_loads.close()
                if (spreader := getattr(app.state, "library_spreader", None)) is not None:
                    await spreader.close()
            await app.state.client_updates.close()
            for name in ("agent_quotas", "agent_models"):
                if (reader := getattr(app.state, name, None)) is not None:
                    await reader.close()
            if monitor is not None:
                monitor.cancel()
                with suppress(asyncio.CancelledError):
                    await monitor
