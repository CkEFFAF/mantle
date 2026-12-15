"""Own-device durable transfers with server-side progress and operation fencing."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.runtime.protocol import DeviceOffline
from mantle.runtime.transfer import CHUNK, TransferFailed
from mantle.runtime.transfer_jobs import (
    STALE_AFTER,
    CopyJob,
    TransferJobs,
    choose_destination,
    require_endpoints,
)
from mantle.substrate.actions import device_action
from mantle.substrate.transfers import PostgresTransferStore
from mantle.substrate.transfers_protocol import (
    Change,
    ConflictPolicy,
    State,
    Transfer,
    TransferBusy,
    TransferConflict,
    TransferMissing,
)

from ..authentication import BrowserPrincipal, identity_database
from ..device_work import Bridge, DevicePath

router = APIRouter(prefix="/v1/transfers", tags=["transfers"])
_PLAIN = {"x-mantle-idempotent": False}


class CreateTransfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_device: UUID
    from_path: DevicePath
    to_device: UUID
    to_path: DevicePath
    on_conflict: ConflictPolicy = "fail"


class TransferView(BaseModel):
    id: UUID
    source_device: UUID
    source_path: str
    dest_device: UUID
    dest_path: str
    on_conflict: ConflictPolicy
    status: State
    route: Literal["via_server"] = "via_server"
    size: int | None
    bytes_done: int
    chunk_size: int
    content_hash: str | None
    manifest_sha256: str | None
    created_at: datetime
    updated_at: datetime
    error_code: str | None
    stale: bool = False


class TransferList(BaseModel):
    items: list[TransferView]


def view(row: Transfer, clock: Clock) -> TransferView:
    result = TransferView.model_validate(row, from_attributes=True)
    result.stale = (
        row.status in ("running", "verifying") and clock.now() - row.updated_at >= STALE_AFTER
    )
    return result


@contextmanager
def translate() -> Iterator[None]:
    try:
        yield
    except TransferMissing:
        raise MantleError(
            ErrorCode.NOT_FOUND, "Transfer or device not found", status_code=404
        ) from None
    except TransferBusy:
        raise MantleError(
            ErrorCode.RATE_LIMITED, "A device already has three active transfers", status_code=429
        ) from None
    except (DeviceOffline, TimeoutError):
        raise MantleError(
            ErrorCode.DEVICE_UNAVAILABLE, "A device is offline", status_code=503
        ) from None
    except TransferFailed as exc:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, exc.message, details={"reason": exc.code}, status_code=409
        ) from None
    except TransferConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "The transfer state changed", status_code=409
        ) from None


@router.get("")
async def list_transfers(request: Request, principal: BrowserPrincipal) -> TransferList:
    store = PostgresTransferStore(await identity_database(request))
    return TransferList(
        items=[
            view(row, request.app.state.work_clock)
            for row in await store.recent(principal.tenant())
        ]
    )


@router.get("/{transfer_id}")
async def get_transfer(
    transfer_id: UUID, request: Request, principal: BrowserPrincipal
) -> TransferView:
    store = PostgresTransferStore(await identity_database(request))
    row = await store.get(principal.tenant(), transfer_id)
    if not row:
        raise MantleError(ErrorCode.NOT_FOUND, "Transfer not found", status_code=404)
    return view(row, request.app.state.work_clock)


@router.post("", status_code=202, openapi_extra=_PLAIN)
async def create_transfer(
    body: CreateTransfer, request: Request, principal: BrowserPrincipal, found: Bridge
) -> TransferView:
    ctx = principal.tenant()
    db = await identity_database(request)
    clock: Clock = request.app.state.work_clock
    ids: IdSource = request.app.state.work_ids
    jobs: TransferJobs = request.app.state.transfer_jobs
    now = clock.now()
    item = Transfer(
        ids(),
        body.from_device,
        body.from_path,
        body.to_device,
        body.to_path,
        body.on_conflict,
        CHUNK,
        now,
        now,
    )
    store = PostgresTransferStore(db)
    with translate():
        item = await choose_destination(found, ctx, item)
        await device_action(db, ctx, item.dest_device, "files.write", item.id, now)
        await store.create(ctx, item)
        jobs.start(CopyJob(ctx, item, store, found, clock))
    return view(item, clock)


@router.post("/{transfer_id}/{action}", openapi_extra=_PLAIN)
async def control_transfer(
    transfer_id: UUID,
    action: Literal["pause", "resume", "cancel"],
    request: Request,
    principal: BrowserPrincipal,
    found: Bridge,
) -> TransferView:
    ctx = principal.tenant()
    db = await identity_database(request)
    store = PostgresTransferStore(db)
    clock: Clock = request.app.state.work_clock
    jobs: TransferJobs = request.app.state.transfer_jobs
    with translate():
        item = await store.get(ctx, transfer_id)
        if not item:
            raise TransferMissing
        job = CopyJob(ctx, item, store, found, clock)
        if action == "resume":
            if item.status == "verifying":
                await job.reconcile()
                return view(job.item, clock)
            await require_endpoints(found, ctx, item)
            if item.status == "running" and view(item, clock).stale:
                await job.change(Change("paused", error="interrupted"))
            if job.item.status not in ("paused", "failed") or item.error_code == "commit_uncertain":
                raise TransferConflict
            await device_action(db, ctx, item.dest_device, "files.write", item.id, clock.now())
            await job.change(Change("running"))
            jobs.start(job)
        else:
            await job.change(Change("paused" if action == "pause" else "cancelled"))
            await jobs.stop(job)
            if action == "cancel":
                await job.discard()
        return view(job.item, clock)
    raise TransferConflict
