"""Run explicitly against a disposable database. No production devices or network required."""

import asyncio
import json
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import pytest
from device_sync_support import seed_dispatches
from mantle_protocol import OutboxAckFrame, OutboxBatchFrame, decode_frame, encode_frame
from test_device_access_store import ALICE, LAPTOP
from test_device_access_store import access_db as access_db

from mantle.core.clock import SystemClock
from mantle.gateway.device_links import _accept_outbox
from mantle.substrate.database import Database

ROOT = Path(__file__).resolve().parents[2]
JOBS = 5000


@pytest.mark.integration
async def test_device_outbox_replay(
    access_db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.syspath_prepend(str(ROOT / "device" / "src"))
    from mantle_device.outbox import Outbox

    outbox = Outbox(tmp_path, LAPTOP)
    runs = [uuid4() for _ in range(JOBS)]
    dispatches = [uuid4() for _ in runs]
    with outbox._db() as db:
        db.executemany(
            """INSERT INTO outbox(device,kind,run_id,dispatch_id,epoch,payload,created_at)
            VALUES(?,?,?,?,1,?,1)""",
            (
                (str(LAPTOP), kind, str(run), str(dispatch), payload)
                for run, dispatch in zip(runs, dispatches, strict=True)
                for kind, payload in (
                    ("run.progress", '{"percent":0}'),
                    ("run.result", '{"exit_code":0,"timed_out":false}'),
                )
            ),
        )
    await seed_dispatches(access_db, runs, dispatches)
    clock = SystemClock()
    budget = json.loads((ROOT / "bench" / "budgets.json").read_text(encoding="utf-8"))[
        "device_outbox_10000_seconds"
    ]
    count = 0
    batches = 0
    started = perf_counter()
    while batch := await asyncio.to_thread(outbox.batch):
        batches += 1
        frame = decode_frame(encode_frame(OutboxBatchFrame(id=batches, p=batch)))
        assert isinstance(frame, OutboxBatchFrame)
        ack = await _accept_outbox(access_db, clock, ALICE.user_id, LAPTOP, frame.p)
        reply = decode_frame(encode_frame(OutboxAckFrame(id=batches, re=frame.id, p=ack)))
        assert isinstance(reply, OutboxAckFrame) and reply.re == frame.id
        assert all(item.result == "applied" for item in reply.p.results)
        await asyncio.to_thread(outbox.acknowledge, batch, reply.p)
        count += len(reply.p.results)
    elapsed = perf_counter() - started
    print(f"SQLite -> protocol -> PostgreSQL -> SQLite, {count} receipts in {elapsed:.3f}s")
    assert count == 2 * JOBS
    async with access_db.tenant_transaction(ALICE) as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM public.device_outbox_receipts WHERE device_id=$1 AND result='applied'",
                LAPTOP,
            )
            == count
        )
        assert (
            await conn.fetchval(
                """
            SELECT count(*) FROM public.tasks t JOIN public.runs r ON r.task_id = t.id
            WHERE r.id=ANY($1::uuid[]) AND t.progress->'step_percent'='0'::jsonb
            """,
                runs,
            )
            == JOBS
        )
        assert (
            await conn.fetchval(
                """
            SELECT count(DISTINCT payload->>'run_id') FROM public.events
            WHERE type='run.progress' AND payload->>'run_id'=ANY($1::text[])
            """,
                [str(run) for run in runs],
            )
            == JOBS
        )
    summary = {
        "scope": "local_sqlite_v4_postgres",
        "receipts": count,
        "batches": batches,
        "seconds": elapsed,
        "budget_seconds": budget,
    }
    if path := os.environ.get("MANTLE_TEST_SYNC_REPORT"):
        Path(path).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    assert elapsed <= budget, summary
