"""Coalesce run completions and check active research projects without model access."""

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.research.reports import Reports
from mantle.substrate.database import CONNECTION_ERRORS
from mantle.substrate.events_protocol import StreamEvent
from mantle.substrate.research_audit import research_actor

from .readiness import DatabaseProvider
from .routes.research_reports import build_reports

_LOGGER = logging.getLogger(__name__)
type Project = tuple[UUID, str]


class Projects(Protocol):
    async def projects(
        self, after: Project | None = None, limit: int = 100
    ) -> list[tuple[UUID, str, str]]: ...


@dataclass
class ReportWake:
    signal: asyncio.Event = field(default_factory=asyncio.Event)
    pending: set[Project] = field(default_factory=set)
    rescan: bool = False

    def receive(self, stream: StreamEvent) -> None:
        event = stream.event
        scope = event.scope_id
        if (
            event.type != "research.run.ended"
            or event.owner.kind != "user"
            or not scope
            or not scope.startswith(f"user:{event.owner.id}/")
        ):
            return
        if len(self.pending) < 512:
            self.pending.add((event.owner.id, scope))
        else:
            self.rescan = True
        self.signal.set()


async def check_embeds(service: Reports, ctx: TenantContext, scope: str) -> None:
    for key in await service.store.embedded_snapshots(ctx, scope):
        try:
            snap = await service.boards.store.get_snapshot(ctx, key)
            if snap.scope_id != scope:
                continue
            stale = bool((await service.boards.status(ctx, snap))["stale"])
        except (LookupError, ValueError):
            # A referenced source that disappeared also needs a manual review.
            stale = True
        if stale:
            with research_actor(service.clock, "system"):
                await service.store.mark_stale(ctx, scope, key, service.clock.now())


def schedule(now: datetime, zone: str) -> tuple[bool, datetime]:
    """Local Monday 08:00. Recover the last complete week on restart."""
    local = now.astimezone(ZoneInfo(zone))
    monday = local.replace(hour=8, minute=0, second=0, microsecond=0) - timedelta(
        days=local.weekday()
    )
    due = local >= monday
    return due, (monday + timedelta(weeks=int(due))).astimezone(UTC)


async def sweep(service: Reports, work: Projects) -> datetime:
    now = service.clock.now()
    next_scan = now + timedelta(hours=1)
    cursor: Project | None = None
    while rows := await work.projects(cursor, 100):
        for owner, scope, zone in rows:
            ctx = background_principal(owner).tenant()
            try:
                await check_embeds(service, ctx, scope)
                due, upcoming = schedule(now, zone)
                next_scan = min(next_scan, upcoming)
                if due:
                    with research_actor(service.clock, "system"):
                        await service.generate(ctx, scope, "last", zone, automatic=True)
            except (LookupError, ValueError, ZoneInfoNotFoundError):
                _LOGGER.warning("Research report input unavailable")
        cursor = rows[-1][:2]
        if len(rows) < 100:
            break
    return next_scan


async def follow_reports(app: FastAPI) -> None:
    from mantle.substrate.research_reports import PostgresReportWork

    provider: DatabaseProvider = app.state.databases
    clock: Clock = app.state.research_clock
    wake: ReportWake = app.state.report_wake
    next_scan = clock.now()
    while True:
        wake.signal.clear()
        try:
            db = await provider.get()
            if db is None or not await db.schema_ready():
                await asyncio.sleep(5)
                continue
            service = build_reports(db, app.state.research_ids, clock)
            if wake.rescan or clock.now() >= next_scan:
                wake.rescan = False
                wake.pending.clear()
                next_scan = await sweep(service, PostgresReportWork(db))
            batch, wake.pending = wake.pending, set()
            for owner, scope in batch:
                try:
                    await check_embeds(service, background_principal(owner).tenant(), scope)
                except (LookupError, ValueError):
                    _LOGGER.warning("Research project unavailable")
        except CONNECTION_ERRORS:
            _LOGGER.warning("Research reports waiting for database")
            wake.rescan = True
            await asyncio.sleep(10)
            continue
        delay = max(1.0, (next_scan - clock.now()).total_seconds())
        with suppress(TimeoutError):
            await asyncio.wait_for(wake.signal.wait(), delay)
