"""Opt-in full replay. Uses a verified local file and a disposable integration DB."""

import os
from pathlib import Path

import pytest
from test_group_store import group_db as group_db
from test_weekly_evaluation import ALICE
from test_weekly_evaluation import weekly_db as weekly_db

from mantle.core.clock import SystemClock
from mantle.core.settings import Settings
from mantle.evals.longmem import PROTOCOL, REFERENCE_PPM
from mantle.ops.timers import Timers
from mantle.substrate.database import Database
from mantle.substrate.jobs import PostgresJobQueue
from mantle.worker import evaluation_worker


@pytest.mark.integration
async def test_weekly_longmemeval(weekly_db: Database) -> None:
    clock = SystemClock()
    config = Settings(longmemeval_path=Path(os.environ["MANTLE_LONGMEMEVAL_PATH"]))
    timer = Timers(
        PostgresJobQueue(weekly_db), clock, context_enabled=True, public_evaluations=True
    )
    await timer.tick()
    worker = evaluation_worker(weekly_db, config, clock)
    handled = await worker.run_once()
    assert handled == 1
    async with weekly_db.tenant_transaction(ALICE) as conn:
        result = await conn.fetchrow("""SELECT metrics,config,ended_at-started_at AS elapsed FROM public.eval_runs
            WHERE owner_kind='global' AND suite='longmemeval'""")
    assert result is not None
    print(result["metrics"], result["elapsed"])
    assert result["config"]["protocol"] == PROTOCOL
    assert result["config"]["previous_ppm"] == REFERENCE_PPM
    assert result["metrics"]["passed"]
