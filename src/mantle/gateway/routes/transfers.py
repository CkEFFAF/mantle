"""Own-device durable transfers with server-side progress and operation fencing."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, ConfigDict

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.protocol import Clock, IdSource
from mantle.files.device import validate_path
from mantle.runtime.protocol import DeviceOffline
from mantle.runtime.transfer import CHUNK, MAX_BYTES, LibrarySource, TransferFailed
from mantle.runtime.transfer_jobs import STALE_AFTER, CopyJob, TransferJobs, require_endpoints
from mantle.substrate.actions import device_action
from mantle.substrate.library_protocol import LibraryError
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

from ..authentication import BrowserPrincipal, authorize_scope, identity_database
from ..device_work import Bridge, DevicePath
from .library import open_library

router = APIRouter(prefix="/v1/transfers", tags=["transfers"])
library_router = APIRouter(prefix="/v1/transfers", tags=["transfers"])
_PLAIN = {"x-mantle-idempotent": False}
_LIBRARY_ERRORS: dict[int | str, dict[str, object]] = {
    code: {"model": ErrorEnvelope, "description": label}
    for code, label in (
        (401, "Browser session required"),
        (403, "CSRF check or write confirmation failed"),
        (404, "Source, transfer or device unavailable"),
        (409, "Version, transfer state, size or device capability conflict"),
        (422, "Invalid path or request"),
        (429, "Device transfer limit reached"),
        (503, "Device offline"),
    )
}


class CreateTransfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_device: UUID
    from_path: DevicePath
    to_device: UUID
    to_path: DevicePath
    on_conflict: ConflictPolicy = "fail"


class CreateLibraryTransfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: UUID
    version_id: UUID
    to_device: UUID
    to_path: DevicePath
    on_conflict: Literal["fail", "rename"] = "fail"


class _TransferInfo[T](BaseModel):
    id: UUID
    source_device: T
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

    @classmethod
    def of(cls, row: Transfer, clock: Clock) -> Self:
        result = cls.model_validate(row, from_attributes=True)
        result.stale = (
            row.status in ("running", "verifying") and clock.now() - row.updated_at >= STALE_AFTER
        )
        return result


class TransferView(_TransferInfo[UUID]):
    pass


class LibraryTransferView(_TransferInfo[None]):
    source_item: UUID
    source_version: UUID


class TransferList(BaseModel):
    items: list[TransferView]


class TransferQueue(BaseModel):
    items: list[TransferView | LibraryTransferView]


@contextmanager
def translate() -> Iterator[None]:
    try:
        yield
    except TransferMissing:
        raise MantleError(
            ErrorCode.NOT_FOUND, "Transfer, source or device not found", status_code=404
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
            TransferView.of(row, request.app.state.work_clock)
            for row in await store.recent(principal.tenant(), devices_only=True)
        ]
    )


@library_router.get("/queue/recent")
async def recent_queue(request: Request, principal: BrowserPrincipal) -> TransferQueue:
    """Opt into both origins without changing the device-only v1 contract."""
    store = PostgresTransferStore(await identity_database(request))
    clock: Clock = request.app.state.work_clock
    return TransferQueue(
        items=[
            TransferView.of(row, clock)
            if row.source_device is not None
            else LibraryTransferView.of(row, clock)
            for row in await store.recent(principal.tenant())
        ]
    )


@library_router.get("/from-library/{transfer_id}")
async def get_library_transfer(
    transfer_id: UUID, request: Request, principal: BrowserPrincipal
) -> LibraryTransferView:
    store = PostgresTransferStore(await identity_database(request))
    row = await store.get(principal.tenant(), transfer_id)
    if not row or row.source_item is None:
        raise MantleError(ErrorCode.NOT_FOUND, "Transfer not found", status_code=404)
    return LibraryTransferView.of(row, request.app.state.work_clock)


@router.get("/{transfer_id}")
async def get_transfer(
    transfer_id: UUID, request: Request, principal: BrowserPrincipal
) -> TransferView:
    store = PostgresTransferStore(await identity_database(request))
    row = await store.get(principal.tenant(), transfer_id)
    if not row or row.source_device is None:
        raise MantleError(ErrorCode.NOT_FOUND, "Transfer not found", status_code=404)
    return TransferView.of(row, request.app.state.work_clock)


@router.post("", status_code=202, openapi_extra=_PLAIN)
async def create_transfer(
    body: CreateTransfer, request: Request, principal: BrowserPrincipal, found: Bridge
) -> TransferView:
    clock: Clock = request.app.state.work_clock
    ids: IdSource = request.app.state.work_ids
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
    await _enqueue(request, principal, found, item)
    return TransferView.of(item, clock)


async def _library_source(
    request: Request, principal: BrowserPrincipal, item_id: UUID, version: UUID
) -> tuple[str, LibrarySource]:
    if not hasattr(request.app.state, "library_objects"):
        raise TransferMissing
    scope = f"user:{principal.user_id}"
    await authorize_scope(request, principal, GrantOperation.LIBRARY_READ, scope)
    lib = await open_library(request, principal)
    try:
        row, blob = await lib.content(item_id)
    except LibraryError:
        raise TransferMissing from None
    if row.scope_id != scope:
        raise TransferMissing
    if row.current_version_id != version:
        raise TransferFailed("source_changed", "Select the current version of the library file")
    if blob.size > MAX_BYTES:
        raise TransferFailed("too_large", "Select a file of at most 1 GiB")

    # Only the tenant-bound service and the pinned object outlive the HTTP request.
    async def check() -> None:
        try:
            current = await lib.get(item_id)
        except LibraryError:
            raise TransferFailed("not_found", "The library file is unavailable") from None
        if current.scope_id != scope or current.current_version_id != version:
            raise TransferFailed("source_changed", "The library version has changed")

    async def read(offset: int, count: int) -> bytes:
        try:
            stream = await lib.stream(blob, offset, count)
            return b"".join([part async for part in stream])
        except LibraryError:
            raise TransferFailed("storage_unavailable", "Library content unavailable") from None

    return row.name, LibrarySource(item_id, version, blob.size, blob.sha256, read, check)


@library_router.post(
    "/from-library",
    status_code=202,
    openapi_extra={**_PLAIN, "x-mantle-confirm": "files.write"},
    responses=_LIBRARY_ERRORS,
)
async def create_library_transfer(
    body: CreateLibraryTransfer,
    request: Request,
    principal: BrowserPrincipal,
    found: Bridge,
    confirm: Annotated[str | None, Header(alias="X-Mantle-Confirm")] = None,
) -> LibraryTransferView:
    if confirm != "files.write":
        raise MantleError(
            ErrorCode.APPROVAL_REQUIRED, "Confirm writing to the device", status_code=403
        )
    validate_path(body.to_path)
    if body.to_path.replace("\\", "/").split("/")[-1] in ("", ".", ".."):
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Select a filename", status_code=422)
    with translate():
        name, source = await _library_source(request, principal, body.item_id, body.version_id)
    ids: IdSource = request.app.state.work_ids
    clock: Clock = request.app.state.work_clock
    now = clock.now()
    item = Transfer(
        ids(),
        None,
        name,
        body.to_device,
        body.to_path,
        body.on_conflict,
        CHUNK,
        now,
        now,
        source_item=body.item_id,
        source_version=body.version_id,
    )
    await _enqueue(request, principal, found, item, source)
    return LibraryTransferView.of(item, clock)


async def _enqueue(
    request: Request,
    principal: BrowserPrincipal,
    found: Bridge,
    item: Transfer,
    library: LibrarySource | None = None,
) -> None:
    ctx = principal.tenant()
    db = await identity_database(request)
    clock: Clock = request.app.state.work_clock
    jobs: TransferJobs = request.app.state.transfer_jobs
    store = PostgresTransferStore(db)
    with translate():
        await require_endpoints(found, ctx, item)
        await device_action(db, ctx, item.dest_device, "files.write", item.id, item.created_at)
        await store.create(ctx, item)
        jobs.start(CopyJob(ctx, item, store, found, clock, library))


@router.post("/{transfer_id}/{action}", openapi_extra=_PLAIN)
async def control_transfer(
    transfer_id: UUID,
    action: Literal["pause", "resume", "cancel"],
    request: Request,
    principal: BrowserPrincipal,
    found: Bridge,
) -> TransferView:
    item = await _control(transfer_id, action, request, principal, found, library=False)
    return TransferView.of(item, request.app.state.work_clock)


@library_router.post(
    "/from-library/{transfer_id}/{action}", openapi_extra=_PLAIN, responses=_LIBRARY_ERRORS
)
async def control_library_transfer(
    transfer_id: UUID,
    action: Literal["pause", "resume", "cancel"],
    request: Request,
    principal: BrowserPrincipal,
    found: Bridge,
) -> LibraryTransferView:
    item = await _control(transfer_id, action, request, principal, found, library=True)
    return LibraryTransferView.of(item, request.app.state.work_clock)


async def _control(
    transfer_id: UUID,
    action: Literal["pause", "resume", "cancel"],
    request: Request,
    principal: BrowserPrincipal,
    found: Bridge,
    *,
    library: bool,
) -> Transfer:
    ctx = principal.tenant()
    db = await identity_database(request)
    store = PostgresTransferStore(db)
    clock: Clock = request.app.state.work_clock
    jobs: TransferJobs = request.app.state.transfer_jobs
    with translate():
        item = await store.get(ctx, transfer_id)
        if not item or library != (item.source_item is not None):
            raise TransferMissing
        job = CopyJob(ctx, item, store, found, clock)
        if action == "resume":
            if item.status == "verifying":
                await job.reconcile()
                return job.item
            await require_endpoints(found, ctx, item)
            if item.status == "running" and clock.now() - item.updated_at >= STALE_AFTER:
                await job.change(Change("paused", error="interrupted"))
            if job.item.status not in ("paused", "failed") or item.error_code == "commit_uncertain":
                raise TransferConflict
            if item.source_item is not None and item.source_version is not None:
                _, job.library = await _library_source(
                    request, principal, item.source_item, item.source_version
                )
            await device_action(db, ctx, item.dest_device, "files.write", item.id, clock.now())
            await job.change(Change("running"))
            jobs.start(job)
        else:
            await job.change(Change("paused" if action == "pause" else "cancelled"))
            await jobs.stop(job)
            if action == "cancel":
                await job.discard()
        return job.item
    raise TransferConflict
