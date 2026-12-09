"""Measure concurrent event appends in the nightly PostgreSQL benchmark."""

import asyncio
import json
import os
from pathlib import Path
from time import perf_counter
from uuid import UUID

import pytest
from conftest import ALICE, BOB, DatabaseUrls

from mantle.bench.http_reads import p95
from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.protocol import Owner


@pytest.mark.integration
async def test_event_append_throughput(migrated_database: DatabaseUrls) -> None:
    owners = (ALICE, BOB) * 4
    events_per_writer = 125
    database = await Database.open(
        migrated_database.app, min_size=len(owners), max_size=len(owners)
    )
    events = PostgresEventLog(database, SystemClock())

    async def write_batch(owner: UUID, count: int) -> list[tuple[int, float]]:
        context = TenantContext(owner)
        draft = EventDraft(Owner.user(owner), EventActor("user", owner), "user.registered", {})
        samples = []
        for _ in range(count):
            started = perf_counter()
            event = await events.append(context, draft)
            samples.append((event.id, (perf_counter() - started) * 1000))
        return samples

    try:
        await asyncio.gather(*(write_batch(owner, 1) for owner in owners))
        started = perf_counter()
        batches = await asyncio.gather(*(write_batch(owner, events_per_writer) for owner in owners))
        elapsed = perf_counter() - started
    finally:
        await database.close()

    samples = [sample for batch in batches for sample in batch]
    count = len(samples)
    assert len({event_id for event_id, _ in samples}) == count == len(owners) * events_per_writer
    report = {
        "writers": len(owners),
        "tenants": len(set(owners)),
        "committed_events": count,
        "events_per_second": round(count / elapsed, 1),
        "append_p95_ms": round(p95([elapsed_ms for _, elapsed_ms in samples]), 2),
    }
    report_json = json.dumps(report, indent=2) + "\n"
    print(report_json, end="")
    report_path = os.environ.get("MANTLE_TEST_EVENT_BENCH_REPORT")
    if report_path:
        Path(report_path).write_text(report_json, encoding="utf-8")
