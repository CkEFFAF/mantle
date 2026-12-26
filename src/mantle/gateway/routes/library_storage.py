"""Where the library is kept: devices, number of copies and the size of the server's cache."""

import asyncio
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.tenancy import TenantContext
from mantle.files.device import validate_path
from mantle.files.spread import SpreadBlobs
from mantle.substrate.library_copies import PostgresLibraryCopies
from mantle.substrate.library_copies_protocol import (
    Host,
    HostRole,
    HostUnavailable,
    HostUse,
    StoragePlan,
)

from ..authentication import BrowserPrincipal, identity_database
from ..library_spread import DISK_RESERVE, FILES_FEATURE, Spreader, free_bytes

router = APIRouter(prefix="/v1/library/storage", tags=["library"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    404: {"model": ErrorEnvelope, "description": "Device unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid request"},
}
_MIN_CACHE = 100 * 1024**2
_MAX_BYTES = 1 << 50


class HostReply(BaseModel):
    device_id: UUID
    folder: str
    role: HostRole
    max_bytes: int
    used_bytes: int
    files: int
    online: bool
    error: str | None


class LibraryStorageReply(BaseModel):
    supported: bool
    """False when files are in an object store, which does not need devices."""
    copies: int
    cache_bytes: int
    cached_bytes: int
    server_free_bytes: int | None
    files: int
    bytes: int
    waiting_files: int
    waiting_bytes: int
    lost_files: int
    leaving_files: int
    """Copies still on devices that no longer keep files."""
    hosts: list[HostReply]


class HostBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: UUID
    folder: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    max_bytes: int = Field(ge=_MIN_CACHE, le=_MAX_BYTES)
    role: HostRole | None = None
    """Left out, it stays what it was."""


class LibraryStorageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    copies: Literal[1, 2, 3]
    cache_bytes: int = Field(ge=_MIN_CACHE, le=_MAX_BYTES)
    hosts: list[HostBody] = Field(max_length=20)

    @model_validator(mode="after")
    def one_main(self) -> Self:
        if sum(host.role == "main" for host in self.hosts) > 1:
            raise ValueError("Only one device is the main one")
        return self


async def _reply(request: Request, ctx: TenantContext) -> LibraryStorageReply:
    store = PostgresLibraryCopies(await identity_database(request))
    plan, use = await store.plan(ctx), await store.use(ctx)
    blobs = request.app.state.library_objects
    spread = isinstance(blobs, SpreadBlobs)
    links = getattr(request.app.state, "device_links", None)

    def online(device: UUID) -> bool:
        return links is not None and FILES_FEATURE in (links.online(ctx.user_id, device) or ())

    chosen = {host.device_id for host in plan.hosts}
    free = await asyncio.to_thread(free_bytes, blobs.root) if spread else None
    return LibraryStorageReply(
        supported=spread,
        copies=plan.copies,
        cache_bytes=plan.cache_bytes,
        cached_bytes=use.cached_bytes,
        server_free_bytes=None if free is None else max(0, free - DISK_RESERVE),
        files=use.files,
        bytes=use.bytes,
        waiting_files=use.waiting_files,
        waiting_bytes=use.waiting_bytes,
        lost_files=use.lost_files,
        leaving_files=sum(u.files for device, u in use.hosts.items() if device not in chosen),
        hosts=[
            HostReply(
                device_id=host.device_id,
                folder=host.folder,
                role=host.role,
                max_bytes=host.max_bytes,
                used_bytes=(held := use.hosts.get(host.device_id, HostUse())).bytes,
                files=held.files,
                online=online(host.device_id),
                error=host.error,
            )
            for host in plan.hosts
        ],
    )


@router.get("", responses=_ERRORS, openapi_extra={"x-mantle-idempotent": False})
async def library_storage(
    request: Request, response: Response, principal: BrowserPrincipal
) -> LibraryStorageReply:
    response.headers["Cache-Control"] = "private, no-store"
    return await _reply(request, principal.tenant())


@router.put("", responses=_ERRORS, openapi_extra={"x-mantle-idempotent": False})
async def save_library_storage(
    request: Request, response: Response, principal: BrowserPrincipal, body: LibraryStorageBody
) -> LibraryStorageReply:
    """Files move in the background. Those on a device taken off the list are copied away first."""
    ctx = principal.tenant()
    for host in body.hosts:
        validate_path(host.folder)
    if body.hosts and not isinstance(request.app.state.library_objects, SpreadBlobs):
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "The library uses an object store", status_code=409
        )
    store = PostgresLibraryCopies(await identity_database(request))
    main = next((h.device_id for h in body.hosts if h.role == "main"), None)
    if main is None:
        old = (await store.plan(ctx)).main
        main = next(
            (h.device_id for h in body.hosts if h.role is None and h.device_id == old), None
        )
    hosts = tuple(
        Host(
            h.device_id,
            h.folder,
            h.max_bytes,
            role="main" if h.device_id == main else "backup",
        )
        for h in body.hosts
    )
    try:
        await store.save_plan(
            ctx,
            StoragePlan(body.copies, body.cache_bytes, hosts),
            request.app.state.library_clock.now(),
        )
    except HostUnavailable:
        raise MantleError(ErrorCode.NOT_FOUND, "Device unavailable", status_code=404) from None
    spreader: Spreader | None = getattr(request.app.state, "library_spreader", None)
    if spreader is not None:
        spreader.nudge(ctx.user_id)
    response.headers["Cache-Control"] = "private, no-store"
    return await _reply(request, ctx)
