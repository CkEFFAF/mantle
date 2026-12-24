"""Hear from devices when a command left running is over, and start its bot again (0011 §4.6).

One long call per device with open commands waits for the next end. Whatever ended while the
device was away or this server restarted is told on the next call, because the device keeps it
until it is confirmed.
"""

import asyncio
import logging
from contextlib import suppress
from datetime import timedelta
from uuid import UUID

from fastapi import FastAPI

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.runtime.background import BACKGROUND, BackgroundWakes, ending_of
from mantle.substrate.background import PostgresBackgroundStore, PostgresBackgroundWork
from mantle.substrate.background_protocol import BackgroundCommand, BackgroundStore, Ending
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.run_limits import PostgresRunLimitStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.workspaces import PostgresWorkspaceStore

from .readiness import DatabaseProvider

_LOG = logging.getLogger(__name__)
_EVERY_S = 15.0
_WAIT_S = 240.0
_SETTLING = timedelta(seconds=90)
"""A command the device does not know may still be on its way there."""


class DeviceEnds:
    """Listens to devices connected to this process."""

    def __init__(self, links: DeviceLinks, store: BackgroundStore, clock: Clock, ids: IdSource):
        self._links, self._store, self._clock, self._ids = links, store, clock, ids
        self._waiting: dict[UUID, asyncio.Task[None]] = {}
        self.heard = asyncio.Event()

    def listen(self, ctx: TenantContext, rows: list[BackgroundCommand]) -> None:
        for device in {row.device_id for row in rows if row.status == "running"}:
            features = self._links.online(ctx.user_id, device)
            if features is None or BACKGROUND not in features or device in self._waiting:
                continue
            task = asyncio.create_task(self._follow(ctx, device), name="mantle-background")
            self._waiting[device] = task
            task.add_done_callback(lambda _, key=device: self._waiting.pop(key, None))  # type: ignore[misc]

    async def _follow(self, ctx: TenantContext, device: UUID) -> None:
        try:
            while await self.hear(ctx, device, _WAIT_S):
                pass
        except (DeviceUnavailable, TimeoutError, *CONNECTION_ERRORS):
            return  # The next round starts again once the device is there.
        except Exception as error:  # noqa: BLE001 - one device must not stop the others.
            _LOG.warning("Listening for background commands failed (%s)", type(error).__name__)

    async def hear(self, ctx: TenantContext, device: UUID, wait_s: float) -> bool:
        """One call. ``False`` when nothing is left to wait for."""
        result = await self._links.invoke(
            ctx.user_id,
            device,
            "background.wait",
            {"timeout_s": wait_s},
            run_id=self._ids(),
            timeout_s=wait_s + 30,
        )
        data = result.data
        if not result.ok or not isinstance(data, dict):
            return False
        over, running = data.get("over"), data.get("running")
        now, told, ended = self._clock.now(), list[str](), set[UUID]()
        for state in over if isinstance(over, list) else []:
            if not isinstance(state, dict) or (ending := ending_of(state)) is None:
                continue
            try:
                key = UUID(str(state.get("id")))
            except ValueError:
                continue
            row = await self._store.get(ctx, key)
            if row is not None and row.device_id == device:
                ended.add(key)
                await self._store.finish(ctx, key, ending, now)
            told.append(str(key))
        known = {str(key) for key in running} if isinstance(running, list) else set()
        left = 0
        for row in await self._store.open(ctx):
            if row.device_id != device or row.status != "running":
                continue
            left += 1
            if str(row.id) not in known and row.id not in ended and len(told) < 20:
                if now - row.started_at > _SETTLING:
                    await self._store.finish(ctx, row.id, Ending("lost"), now)
                    ended.add(row.id)
                    left -= 1
        if ended:
            self.heard.set()
        if told:
            await self._links.invoke(
                ctx.user_id,
                device,
                "background.forget",
                {"ids": [*told]},
                run_id=self._ids(),
                timeout_s=30,
            )
        elif left and not known:
            await asyncio.sleep(2)  # Just started, and the device does not list it yet.
        return left > 0

    async def close(self) -> None:
        waiting = [*self._waiting.values()]
        for task in waiting:
            task.cancel()
        await asyncio.gather(*waiting, return_exceptions=True)


def build_wakes(database: Database, clock: Clock, ids: IdSource) -> BackgroundWakes:
    events = PostgresEventLog(database, clock)
    return BackgroundWakes(
        PostgresBackgroundStore(database),
        PostgresTaskStore(database, events),
        PostgresBotStore(database, events),
        PostgresConversationStore(database, events),
        clock,
        ids,
        database.unit_of_work,
        PostgresWorkspaceStore(database).automation_allowed,
        PostgresRunLimitStore(database),
    )


async def look_after(
    ctx: TenantContext, database: Database, wakes: BackgroundWakes, ends: DeviceEnds | None
) -> int:
    """One owner: listen where something runs, and wake the bots whose work is over."""
    rows = await wakes.store.open(ctx)
    registry = PostgresDeviceRegistry(database, PostgresEventLog(database, wakes.clock))
    names = {}
    for key in {row.device_id for row in rows}:
        device = await registry.get(ctx, key)
        if device is not None and device.revoked_at is None:
            names[key] = device.name
    gone = [row for row in rows if row.status == "running" and row.device_id not in names]
    for row in gone:  # Removed from the account: nobody will report its end.
        await wakes.store.finish(ctx, row.id, Ending("lost"), wakes.clock.now())
    if gone:
        rows = await wakes.store.open(ctx)
    if ends is not None:
        ends.listen(ctx, rows)
    return await wakes.settle(ctx, rows, names)


async def follow_background(app: FastAPI) -> None:
    provider: DatabaseProvider = app.state.databases
    clock: Clock = app.state.supervision_clock
    ids: IdSource = app.state.supervision_ids
    wake: asyncio.Event = app.state.background_wake
    ends: DeviceEnds | None = None
    try:
        while True:
            wake.clear()
            try:
                database = await provider.get()
                if database is not None and await database.schema_ready():
                    wakes = build_wakes(database, clock, ids)
                    links: DeviceLinks | None = getattr(app.state, "device_links", None)
                    if ends is None and links is not None:
                        ends = DeviceEnds(links, wakes.store, clock, ids)
                        ends.heard = wake
                    for owner in await PostgresBackgroundWork(database).owners():
                        ctx = background_principal(owner).tenant()
                        try:
                            if await look_after(ctx, database, wakes, ends):
                                app.state.supervision_run_wake.set()
                        except CONNECTION_ERRORS:
                            raise
                        except Exception as error:  # noqa: BLE001 - go on with the other owners.
                            _LOG.warning("Background wake failed (%s)", type(error).__name__)
            except CONNECTION_ERRORS:
                _LOG.warning("Background commands waiting for PostgreSQL")
            with suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), _EVERY_S)
    finally:
        if ends is not None:
            await ends.close()
