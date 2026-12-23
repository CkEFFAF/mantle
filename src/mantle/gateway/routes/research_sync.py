"""Keep research runs in line with experiments (m32 §4.1; fixes status drift).

A run can end outside the research path: an old SDK patches the experiment status, a log import
closes it, or the heartbeat stops and the experiments list marks it ``crashed``. These helpers
record the same end reason on the research run and refresh its variant, so nothing keeps showing
"running". They never break the request that triggered them.
"""

import logging
from uuid import UUID

from fastapi import Request

from mantle.core.tenancy import TenantContext
from mantle.research.runs import Runs
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_runs import PostgresRunInfoStore

from ..authentication import identity_database

_LOG = logging.getLogger("mantle.research.sync")


async def _runs(request: Request) -> tuple[Runs, PostgresExperimentStore]:
    database = await identity_database(request)
    state = request.app.state
    clock = getattr(state, "research_clock", None) or state.experiment_clock
    log = PostgresEventLog(database, clock)
    return Runs(
        PostgresRunInfoStore(database, log), PostgresResearchStore(database, log), clock.now
    ), PostgresExperimentStore(database)


async def reconcile_runs(request: Request, ctx: TenantContext) -> None:
    try:
        runs, experiments = await _runs(request)
        await runs.reconcile(ctx, experiments)
    except Exception:  # noqa: BLE001 - a read must not fail because reconciliation did
        _LOG.warning("Research run reconciliation failed")


async def close_run(request: Request, ctx: TenantContext, experiment_id: UUID, status: str) -> None:
    try:
        runs, _ = await _runs(request)
        await runs.close_from_experiment(ctx, experiment_id, status)
    except Exception:  # noqa: BLE001
        _LOG.warning("Closing the research run failed")
