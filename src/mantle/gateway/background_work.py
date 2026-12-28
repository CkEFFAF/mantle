"""Hear from devices when a command left running is over, and start its bot again (0011 §4.6).

One long call per device with open commands waits for the next end. Whatever ended while the
device was away or this server restarted is told on the next call, because the device keeps it
until it is confirmed.
"""

import asyncio
import logging
import time
from contextlib import suppress
from datetime import timedelta
from uuid import UUID

from fastapi import FastAPI

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.research.events import Events
from mantle.research.rules import Rules
from mantle.runtime.background import (
    BACKGROUND,
    BACKGROUND_SDK,
    GRACE_S,
    BackgroundWakes,
    ending_of,
)
from mantle.runtime.epochs import epoch_in, epochs_of, is_service
from mantle.substrate.background import PostgresBackgroundStore, PostgresBackgroundWork
from mantle.substrate.background_protocol import BackgroundCommand, BackgroundStore, Ending
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_automation import PostgresAutomationStore
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_records import PostgresExpRecordStore
from mantle.substrate.research_results import PostgresResultStore
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.run_limits import PostgresRunLimitStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.workspaces import PostgresWorkspaceStore

from .background_log import LogReader
from .readiness import DatabaseProvider
from .run_records import RunRecords
from .training_watch import TrainingWatch

_LOG = logging.getLogger(__name__)
_EVERY_S = 15.0
_WAIT_S = 240.0
_SETTLING = timedelta(seconds=90)
"""A command the device does not know may still be on its way there."""
_LOOK_S = 60.0
_KEPT = timedelta(days=14)
"""How long a device keeps what a command wrote."""


class DeviceEnds:
    """Listens to devices connected to this process."""

    def __init__(self, links: DeviceLinks, store: BackgroundStore, clock: Clock, ids: IdSource):
        self._links, self._store, self._clock, self._ids = links, store, clock, ids
        self._waiting: dict[UUID, asyncio.Task[None]] = {}
        self.heard = asyncio.Event()
        self.records: RunRecords | None = None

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
                await self._hear_out(ctx, row)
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

    async def _hear_out(self, ctx: TenantContext, row: BackgroundCommand) -> None:
        if self.records is None or not (row.records_open or row.stopped_by):
            return
        try:
            await self.records.ending(ctx, row)
        except CONNECTION_ERRORS:
            raise
        except Exception as error:  # noqa: BLE001 - the end counts either way.
            _LOG.warning("Reading the last records failed (%s)", type(error).__name__)

    async def close(self) -> None:
        waiting = [*self._waiting.values()]
        for task in waiting:
            task.cancel()
        await asyncio.gather(*waiting, return_exceptions=True)


class RecordWatch:
    """Takes in what scripts log with the SDK, every round while they run and to the last line
    once they are over (0023 §5)."""

    def __init__(
        self, links: DeviceLinks, records: RunRecords, clock: Clock, heard: asyncio.Event
    ) -> None:
        self._links, self.records, self._clock, self._heard = links, records, clock, heard
        self._busy: dict[UUID, asyncio.Task[None]] = {}

    def look(self, ctx: TenantContext, rows: list[BackgroundCommand]) -> None:
        for row in rows:
            features = self._links.online(ctx.user_id, row.device_id)
            gone = row.ended_at is not None and self._clock.now() - row.ended_at > _KEPT
            if (
                row.id in self._busy
                or not gone
                and (not features or BACKGROUND_SDK not in features)
            ):
                continue
            task = asyncio.create_task(self._follow(ctx, row, gone), name="mantle-records")
            self._busy[row.id] = task
            task.add_done_callback(lambda _, key=row.id: self._busy.pop(key, None))  # type: ignore[misc]

    async def _follow(self, ctx: TenantContext, row: BackgroundCommand, gone: bool) -> None:
        try:
            saved, whole = (row, True) if gone else await self.records.read(ctx, row)
            if whole and row.status != "running":
                await self.records.close(ctx, saved)
            if whole and (row.status != "running" or saved.asking):
                self._heard.set()  # Its bot may be woken now.
        except (DeviceUnavailable, TimeoutError, *CONNECTION_ERRORS):
            return
        except Exception as error:  # noqa: BLE001 - one run must not stop the others.
            _LOG.warning("Reading the records of a run failed (%s)", type(error).__name__)

    async def close(self) -> None:
        busy = [*self._busy.values()]
        for task in busy:
            task.cancel()
        await asyncio.gather(*busy, return_exceptions=True)


class EpochWatch:
    """Reads how far each running command is from the end of its log, and which GPUs it is on,
    about once a minute. Nothing from the log is kept but two numbers."""

    def __init__(
        self,
        links: DeviceLinks,
        store: BackgroundStore,
        logs: LogReader,
        clock: Clock,
    ) -> None:
        self._links, self._store, self._logs, self._clock = links, store, logs, clock
        self._next: dict[UUID, float] = {}
        self._busy: dict[UUID, asyncio.Task[None]] = {}

    def look(self, ctx: TenantContext, rows: list[BackgroundCommand]) -> None:
        """Starts what is due and returns at once: a slow device holds up nobody."""
        now, running = time.monotonic(), {row.id: row for row in rows if row.status == "running"}
        for key, row in running.items():
            features = self._links.online(ctx.user_id, row.device_id)
            if (
                features is None
                or is_service(row.command)
                or BACKGROUND not in features
                or key in self._busy
                or self._next.get(key, 0) > now
            ):
                continue
            self._next[key] = now + _LOOK_S
            task = asyncio.create_task(self._follow(ctx, row), name="mantle-epochs")
            self._busy[key] = task
            task.add_done_callback(lambda _, key=key: self._busy.pop(key, None))  # type: ignore[misc]
        self._next = {key: at for key, at in self._next.items() if at > now - 10 * _LOOK_S}

    async def _follow(self, ctx: TenantContext, row: BackgroundCommand) -> None:
        try:
            await self.read(ctx, row)
            await self.place(ctx, row)
        except (DeviceUnavailable, TimeoutError, *CONNECTION_ERRORS):
            return
        except Exception as error:  # noqa: BLE001 - only the display depends on it.
            _LOG.warning("Reading an epoch failed (%s)", type(error).__name__)

    async def read(self, ctx: TenantContext, row: BackgroundCommand) -> bool:
        text = await self._logs.tail(ctx, row)
        found = epoch_in(text) if text else None
        if found is None:
            return False
        at, total = found
        total = total or row.epochs or epochs_of(row.command)
        return await self._store.reached(
            ctx, row.id, at, total if total and total >= at else None, self._clock.now()
        )

    async def place(self, ctx: TenantContext, row: BackgroundCommand) -> bool:
        """Before a training has loaded its model no GPU is seen; what is known then stays."""
        gpus, name = await self._logs.gpus(ctx, row)
        return bool(gpus) and await self._store.uses(ctx, row.id, gpus, name)

    async def close(self) -> None:
        busy = [*self._busy.values()]
        for task in busy:
            task.cancel()
        await asyncio.gather(*busy, return_exceptions=True)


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
        PostgresAutomationStore(database),
    )


def build_records(
    database: Database, links: DeviceLinks, clock: Clock, ids: IdSource
) -> RunRecords:
    from .routes.research_auto import build_engine

    log = PostgresEventLog(database, clock)
    engine = build_engine(database, clock, ids)
    return RunRecords(
        links,
        PostgresBackgroundStore(database),
        engine,
        Events(
            PostgresEventStore(database, log),
            engine.runs.store,
            PostgresExperimentStore(database),
            engine.runs.archive,
            ids,
            clock.now,
        ),
        PostgresResultStore(database),
        PostgresConversationStore(database, log),
        clock,
        ids,
    )


def build_trainings(
    database: Database, links: DeviceLinks, clock: Clock, ids: IdSource
) -> TrainingWatch:
    log = PostgresEventLog(database, clock)
    return TrainingWatch(
        links,
        PostgresBackgroundStore(database),
        Rules(
            PostgresRuleStore(database, log),
            PostgresResearchStore(database, log),
            PostgresFindingStore(database, log),
            PostgresExperimentStore(database),
            ids,
            clock.now,
            PostgresBotStore(database, log),
        ),
        PostgresExpRecordStore(database),
        clock,
        ids,
        GRACE_S,
    )


async def look_after(
    ctx: TenantContext,
    database: Database,
    wakes: BackgroundWakes,
    ends: DeviceEnds | None,
    epochs: EpochWatch | None = None,
    records: RecordWatch | None = None,
    trainings: TrainingWatch | None = None,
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
    if epochs is not None:
        epochs.look(ctx, rows)
    if trainings is not None:
        trainings.look(ctx, rows)
    if records is not None:
        records.look(ctx, await wakes.store.recording(ctx))
        try:
            await records.records.stops(ctx, rows, GRACE_S)
        except (DeviceUnavailable, TimeoutError):
            pass  # Asked again in the next round.
    return await wakes.settle(ctx, rows, names)


async def follow_background(app: FastAPI) -> None:
    provider: DatabaseProvider = app.state.databases
    clock: Clock = app.state.supervision_clock
    ids: IdSource = app.state.supervision_ids
    wake: asyncio.Event = app.state.background_wake
    ends: DeviceEnds | None = None
    epochs: EpochWatch | None = None
    records: RecordWatch | None = None
    trainings: TrainingWatch | None = None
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
                        access = PostgresDeviceAccessStore(database, clock)
                        epochs = EpochWatch(
                            links, wakes.store, LogReader(links, access, ids), clock
                        )
                        ends.records = build_records(database, links, clock, ids)
                        records = RecordWatch(links, ends.records, clock, wake)
                        trainings = build_trainings(database, links, clock, ids)
                    for owner in await PostgresBackgroundWork(database).owners():
                        ctx = background_principal(owner).tenant()
                        try:
                            if await look_after(
                                ctx, database, wakes, ends, epochs, records, trainings
                            ):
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
        if trainings is not None:
            await trainings.close()
        if records is not None:
            await records.close()
        if epochs is not None:
            await epochs.close()
        if ends is not None:
            await ends.close()
