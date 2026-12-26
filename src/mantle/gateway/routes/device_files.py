"""HTTP file operations over a live, authenticated device link."""

import logging
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.files.device import (
    MAX_CONTENT,
    DeviceFilePage,
    DeviceFileSaved,
    DeviceFileService,
    DeviceFileStat,
    DeviceFolderMade,
    DeviceSearchResult,
    Digest,
    FileName,
    FilePath,
    Version,
    byte_range,
    changed,
    shared_access,
    unavailable,
    validate_path,
)
from mantle.runtime.devices import MAX_WHOLE
from mantle.substrate.actions import device_action
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.protocol import Owner

from ..authentication import identity_database, require_grant
from ..shown import shown_policy, shown_type
from .devices import RegistryDependency
from .sharing import ShareStoreDependency

_ERRORS: dict[int | str, dict[str, object]] = {
    code: {"model": ErrorEnvelope, "description": label}
    for code, label in (
        (401, "Authentication required"),
        (403, "Insufficient grant, CSRF or confirmation"),
        (404, "Device or file unavailable"),
        (409, "Device version or file conflict"),
        (413, "Write exceeds 4 MiB"),
        (416, "Offset past end"),
        (422, "Invalid input"),
        (429, "Device transfer limit"),
        (502, "Malformed device reply"),
        (503, "Device offline"),
        (504, "Device timeout"),
    )
}
router = APIRouter(prefix="/v1/devices/{device_id}/files", tags=["device files"], responses=_ERRORS)
_READ = {"x-mantle-grant": "files.read", "x-mantle-idempotent": False}
_BINARY = {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}
Reader = Annotated[Principal, Depends(require_grant(GrantOperation.FILES_READ))]
Writer = Annotated[Principal, Depends(require_grant(GrantOperation.FILES_WRITE))]
FOLDER_FEATURE = "files.mkdir.v1"
_PRIVATE = {"Cache-Control": "private, no-store", "X-Mantle-Trust": "untrusted"}


class DeviceFileSearch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: FilePath
    query: str = Field(min_length=1, max_length=256, pattern=r"^[^\x00]+$")
    mode: Literal["name", "content"] = "name"
    limit: int = Field(ge=1, le=200, strict=True, default=100)


class DeviceFolderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: FilePath
    confirm: bool = Field(default=False, description="The person asked for this folder")


# The device's own fixed sentences. Anything else it says is neither logged nor passed on.
_REASONS = {
    "No such file or folder": "missing",
    "The path is outside the allowed folders": "outside",
    "The device user cannot access that path": "denied",
    "Another program is using this folder": "in_use",
    "The path runs through a link": "link",
    "The device could not access this path": "unreadable",
}
_LOG = logging.getLogger("mantle.gateway.device_files")


def _failure(code: ErrorCode | None, reason: str | None = None) -> MantleError:
    if code is ErrorCode.VERSION_CONFLICT:
        return changed()
    if code in (ErrorCode.NOT_FOUND, ErrorCode.FORBIDDEN):
        hidden = unavailable()
        if reason is not None:
            hidden.details = {"reason": reason}
        return hidden
    if code is ErrorCode.ALREADY_EXISTS:
        return MantleError(code, "That name is already taken", status_code=409)
    if code is ErrorCode.VALIDATION_FAILED:
        return MantleError(code, "Invalid file request or search pattern", status_code=422)
    if code is ErrorCode.RANGE_NOT_SATISFIABLE:
        return MantleError(code, "Offset past end of file", status_code=416)
    if code is ErrorCode.RATE_LIMITED:
        return MantleError(code, "Too many transfers", status_code=429)
    return MantleError(ErrorCode.DEVICE_UNAVAILABLE, "Device operation failed", status_code=502)


async def _service(
    request: Request,
    device_id: UUID,
    principal: Principal,
    path: str,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    *,
    write: bool = False,
    confirmed: bool = False,
) -> DeviceFileService:
    validate_path(path)
    ctx = principal.tenant()
    clock: Clock = request.app.state.device_clock
    ids: IdSource = request.app.state.device_ids
    links: DeviceLinks | None = getattr(request.app.state, "device_links", None)
    operation = "files.write" if write else "files.read"

    async def access() -> tuple[UUID, str | None]:
        device = await store.get(ctx, device_id)
        if device is not None:
            if device.revoked_at is not None or device.owner_id != ctx.user_id:
                raise unavailable()
            return ctx.user_id, None
        return shared_access(
            await shares.grants(ctx, device_id),
            ctx.user_id,
            device_id,
            clock.now(),
            path,
            operation,
        )

    owner, boundary = await access()
    if write:
        events = PostgresEventLog(await identity_database(request), clock)
        await events.append(
            ctx,
            EventDraft(
                owner=Owner("user", ctx.user_id),
                actor=EventActor(
                    "user", ctx.user_id, "pat" if principal.kind is PrincipalKind.PAT else "session"
                ),
                type="permission.decided",
                payload={
                    "user_id": str(ctx.user_id),
                    "device_id": str(device_id),
                    "category": "files.write",
                    "rule": "owner" if owner == ctx.user_id else "share",
                    "tainted": False,
                    "result": "allowed" if confirmed else "denied",
                },
            ),
        )
        if not confirmed:
            raise MantleError(
                ErrorCode.APPROVAL_REQUIRED, "Confirm the change on the device", status_code=403
            )
    run_id = ids()

    async def call(op: str, args: JsonObject) -> JsonValue:
        if links is None or (features := links.online(owner, device_id)) is None:
            raise MantleError(ErrorCode.DEVICE_UNAVAILABLE, "Device offline", status_code=503)
        if "files.v2" not in features:
            raise MantleError(
                ErrorCode.STATE_CONFLICT,
                "Update the device client",
                status_code=409,
                details={"reason": "files.v2"},
            )
        if op == "files.mkdir" and FOLDER_FEATURE not in features:
            raise MantleError(
                ErrorCode.STATE_CONFLICT,
                "Update the device client",
                status_code=409,
                details={"reason": FOLDER_FEATURE},
            )
        # A revocation or a narrower grant between chunks cancels the operation.
        if owner != ctx.user_id and await access() != (owner, boundary):
            raise unavailable()
        if boundary is not None:
            args["allowed_root"] = boundary
        args["service"] = "files.v2"
        if op == "files.list" and "files.links.v1" in features:
            args["links"] = True
        if op == "files.mkdir" or (op == "files.write" and args.get("mode") == "commit"):
            await device_action(
                await identity_database(request),
                ctx,
                device_id,
                "files.write",
                run_id,
                clock.now(),
            )
        try:
            result = await links.invoke(owner, device_id, op, args, run_id=run_id, timeout_s=60)
        except DeviceUnavailable:
            raise MantleError(
                ErrorCode.DEVICE_UNAVAILABLE, "Device offline", status_code=503
            ) from None
        except TimeoutError:
            raise MantleError(
                ErrorCode.DEVICE_UNAVAILABLE, "Device timed out", status_code=504
            ) from None
        # Never release an in-flight response to a guest whose read access just ended.
        if not write and owner != ctx.user_id and await access() != (owner, boundary):
            raise unavailable()
        if not result.ok:
            code = ErrorCode(result.error.code.value) if result.error else None
            reason = _REASONS.get(result.error.message) if result.error else None
            _LOG.info(
                "Device %s refused %s: %s, %s",
                device_id,
                op,
                code and code.value,
                reason or "other",
            )
            # Only the owner learns why; a guest cannot tell a hidden path from a missing one.
            raise _failure(code, reason if owner == ctx.user_id else None)
        return result.data

    return DeviceFileService(call)


async def read_text(
    request: Request,
    device_id: UUID,
    principal: Principal,
    path: str,
    store: RegistryDependency,
    shares: ShareStoreDependency,
) -> str:
    """One whole text file, no longer than what a bot may cite."""
    service = await _service(request, device_id, principal, path, store, shares)
    data, total, revision = await service.read(path, 0, MAX_CONTENT, None)
    if total > MAX_WHOLE:
        raise MantleError(ErrorCode.VALIDATION_FAILED, "The file is too long", status_code=422)
    parts = [data]
    while (have := sum(map(len, parts))) < total and parts[-1]:
        parts.append((await service.read(path, have, MAX_CONTENT, revision))[0])
    return b"".join(parts).decode("utf-8", "replace")


@router.get("", openapi_extra=_READ)
async def device_file_list(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: Reader,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    path: FilePath,
    cursor: FileName | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> DeviceFilePage:
    service = await _service(request, device_id, principal, path, store, shares)
    response.headers.update(_PRIVATE)
    return await service.page(path, cursor, limit)


@router.get("/stat", openapi_extra=_READ)
async def device_file_stat(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: Reader,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    path: FilePath,
    compute_hash: Annotated[bool, Query(alias="hash")] = False,
) -> DeviceFileStat:
    service = await _service(request, device_id, principal, path, store, shares)
    response.headers.update(_PRIVATE)
    return await service.stat(path, compute_hash)


@router.post("/search", openapi_extra=_READ)
async def device_file_search(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: Reader,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    body: DeviceFileSearch,
) -> DeviceSearchResult:
    service = await _service(request, device_id, principal, body.root, store, shares)
    response.headers.update(_PRIVATE)
    return await service.search(body.root, body.query, body.mode, body.limit)


@router.get(
    "/content", response_class=Response, responses={200: {"content": _BINARY}}, openapi_extra=_READ
)
async def device_file_read(
    device_id: UUID,
    request: Request,
    principal: Reader,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    path: FilePath,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    length: Annotated[int, Query(ge=1, le=MAX_CONTENT)] = MAX_CONTENT,
    version: Version | None = None,
) -> Response:
    service = await _service(request, device_id, principal, path, store, shares)
    data, total, revision = await service.read(path, offset, length, version)
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            **_PRIVATE,
            "Content-Disposition": "attachment",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "X-File-Version": revision,
            "X-File-Size": str(total),
        },
    )


@router.get(
    "/download",
    response_class=StreamingResponse,
    responses={200: {"content": _BINARY}, 206: {"content": _BINARY}},
    openapi_extra=_READ,
)
async def device_file_download(
    device_id: UUID,
    request: Request,
    principal: Reader,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    path: FilePath,
    inline: bool = False,
    range_header: Annotated[str | None, Header(alias="Range", max_length=100)] = None,
    if_range: Annotated[str | None, Header(alias="If-Range", max_length=200)] = None,
) -> StreamingResponse:
    """A whole file, streamed from the device. ``inline`` shows images, media and PDF in place."""
    service = await _service(request, device_id, principal, path, store, shares)
    info = await service.stat(path, False)
    if info.kind != "file":
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Choose a file", status_code=422)
    tag = f'"{info.version}"'
    part = byte_range(range_header, info.size) if if_range in (None, tag) else None
    start, end = part or (0, info.size)
    # Read once before answering, so that an unreadable file is an error and not a broken download.
    await service.read(path, start, 1, info.version)
    kind = PureWindowsPath if path[1:2] == ":" else PurePosixPath
    name = kind(path).name
    shown = shown_type(name) if inline else None
    return StreamingResponse(
        service.stream(path, start, end, info.version),
        status_code=206 if part else 200,
        media_type=shown or "application/octet-stream",
        headers={
            **_PRIVATE,
            "Accept-Ranges": "bytes",
            "Content-Disposition": f"{'inline' if shown else 'attachment'}; "
            f"filename*=UTF-8''{quote(name, safe='')}",
            "Content-Length": str(end - start),
            "Content-Security-Policy": shown_policy(shown),
            "ETag": tag,
            "X-Content-Type-Options": "nosniff",
            **({"Content-Range": f"bytes {start}-{end - 1}/{info.size}"} if part else {}),
        },
    )


@router.post(
    "/folder",
    status_code=201,
    openapi_extra={"x-mantle-idempotent": False, "x-mantle-grant": "files.write"},
)
async def device_folder_make(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: Writer,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    body: DeviceFolderBody,
) -> DeviceFolderMade:
    """One empty folder inside a folder that exists. Nothing on the device is replaced."""
    service = await _service(
        request,
        device_id,
        principal,
        body.path,
        store,
        shares,
        write=True,
        confirmed=body.confirm,
    )
    response.headers.update(_PRIVATE)
    return await service.make_folder(body.path)


@router.put(
    "/content",
    openapi_extra={
        "x-mantle-idempotent": False,
        "x-mantle-grant": "files.write",
        "x-mantle-confirm": "files.write",
        "requestBody": {"content": _BINARY, "required": True},
    },
)
async def device_file_write(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: Writer,
    store: RegistryDependency,
    shares: ShareStoreDependency,
    path: FilePath,
    base_hash: Digest,
    confirm: Annotated[str | None, Header(alias="X-Mantle-Confirm")] = None,
) -> DeviceFileSaved:
    service = await _service(
        request,
        device_id,
        principal,
        path,
        store,
        shares,
        write=True,
        confirmed=confirm == "files.write",
    )
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > MAX_CONTENT:
            raise MantleError(ErrorCode.VALIDATION_FAILED, "Write exceeds 4 MiB", status_code=413)
        data.extend(part)
    response.headers.update(_PRIVATE)
    ids: IdSource = request.app.state.device_ids
    return await service.write(path, base_hash, bytes(data), ids())
