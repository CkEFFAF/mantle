"""Owner review of job statuses which arrived after their lease ended."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from mantle.core.errors import ErrorCode, MantleError
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.sync import PostgresDeviceSync
from mantle.substrate.tasks import PostgresTaskStore

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(prefix="/v1/runs", tags=["devices"])


class LateResultView(BaseModel):
    dispatch_id: UUID
    device_id: UUID
    epoch: int
    step: int
    received_at: datetime
    exit_code: int
    timed_out: bool
    adopted_at: datetime | None


@router.get("/{run_id}/late-results")
async def late_results(
    run_id: UUID, request: Request, principal: BrowserPrincipal
) -> list[LateResultView]:
    ctx = principal.tenant()
    db = await identity_database(request)
    clock = request.app.state.work_clock
    tasks = PostgresTaskStore(db, PostgresEventLog(db, clock))
    if not await tasks.get_run(ctx, run_id):
        raise MantleError(ErrorCode.NOT_FOUND, "Run unavailable", status_code=404)
    return [
        LateResultView.model_validate(
            {
                "dispatch_id": i.dispatch.id,
                "device_id": i.dispatch.device,
                "epoch": i.dispatch.epoch,
                "step": i.dispatch.step,
                "received_at": i.received_at,
                "adopted_at": i.adopted_at,
                "exit_code": i.payload["exit_code"],
                "timed_out": i.payload["timed_out"],
            }
        )
        for i in await PostgresDeviceSync(db, clock).late(ctx, run_id)
    ]


@router.post(
    "/{run_id}/late-results/{dispatch_id}/adopt",
    status_code=204,
    openapi_extra={"x-mantle-idempotent": False},
)
async def adopt(
    run_id: UUID, dispatch_id: UUID, request: Request, principal: BrowserPrincipal
) -> Response:
    """Record an owner decision without changing the active run's cursor or state."""
    clock = request.app.state.work_clock
    db = await identity_database(request)
    if not await PostgresDeviceSync(db, clock).adopt(
        principal.tenant(), run_id, dispatch_id, clock.now()
    ):
        raise MantleError(ErrorCode.NOT_FOUND, "Unreviewed result unavailable", status_code=404)
    return Response(status_code=204)
