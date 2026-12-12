"""Browser-only import control. The gateway only spools bytes, never opens the archive."""

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.importer.files import receive, spool
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.imports import PostgresImportStore
from mantle.substrate.imports_protocol import (
    MAX_FILE,
    ImportAction,
    ImportErrorCode,
    ImportJob,
    ImportNotFound,
    InvalidTransition,
    MappingOptions,
    ReviewMemory,
    ReviewRequest,
)

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database

router = APIRouter(prefix="/v1/imports", tags=["imports"])
_READ = {"x-mantle-idempotent": False}
_ERRORS: dict[int | str, dict[str, object]] = {
    code: {"model": ErrorEnvelope, "description": reason}
    for code, reason in [
        (401, "Browser session required"),
        (403, "CSRF or recent authentication required"),
        (404, "Import or project unavailable"),
        (409, "Stale version or action unavailable"),
        (413, "Archive too large"),
        (422, "Invalid request"),
        (503, "Storage unavailable"),
    ]
}
_UPLOAD = {
    **_READ,
    "x-mantle-step-up": True,
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "additionalProperties": False,
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    },
}


class UploadReply(BaseModel):
    job: ImportJob
    duplicate: bool


class ImportChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    projects: dict[str, str] = Field(default_factory=dict, max_length=500)
    exclude: list[str] = Field(default_factory=list, max_length=10000)
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_limits(self) -> "ImportChoice":
        if self.since and self.until and self.since >= self.until:
            raise ValueError("Invalid range")
        if any(not key or len(key) > 180 for key in [*self.projects, *self.exclude]) or any(
            not scope or len(scope) > 1024 for scope in self.projects.values()
        ):
            raise ValueError("Invalid mapping")
        return self

    def options(self) -> MappingOptions:
        return MappingOptions(**self.model_dump(exclude={"version"}))


def _missing() -> NoReturn:
    raise MantleError(ErrorCode.NOT_FOUND, "Import or project unavailable", status_code=404)


def _invalid(status: int = 422) -> NoReturn:
    raise MantleError(
        ErrorCode.VALIDATION_FAILED, "Invalid or oversized upload", status_code=status
    )


async def import_store(request: Request, response: Response) -> PostgresImportStore:
    response.headers["Cache-Control"] = "no-store"
    db = await identity_database(request)
    return PostgresImportStore(
        db, PostgresEventLog(db, request.app.state.memory_clock), request.app.state.memory_ids
    )


Store = Annotated[PostgresImportStore, Depends(import_store)]
Version = Annotated[int, Query(ge=1)]


async def _limited(request: Request) -> AsyncGenerator[bytes]:
    consumed = 0
    async for chunk in request.stream():
        consumed += len(chunk)
        if consumed > MAX_FILE + 65536:
            _invalid(413)
        yield chunk


class _SingleFile(MultiPartParser):
    header_bytes = 0
    finished = False

    def _check(self, count: int) -> None:
        self.header_bytes += count
        if self.header_bytes > 16384:
            raise MultiPartException("Headers too long")

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._check(end - start)
        super().on_header_field(data, start, end)

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._check(end - start)
        super().on_header_value(data, start, end)

    def on_end(self) -> None:
        self.finished = True
        super().on_end()


@router.post("", status_code=201, responses=_ERRORS, openapi_extra=_UPLOAD)
async def upload(request: Request, principal: RecentPrincipal, store: Store) -> UploadReply:
    content_type = request.headers.get("content-type", "")
    if len(content_type) > 512 or content_type.partition(";")[0].lower() != "multipart/form-data":
        _invalid()
    root: Path = request.app.state.import_storage
    ids: IdSource = request.app.state.memory_ids
    clock: Clock = request.app.state.memory_clock
    job_id = ids()
    keep = False
    try:
        parser = _SingleFile(request.headers, _limited(request), max_files=1, max_fields=0)
        form = await parser.parse()
        try:
            file = form.get("file")
            if not parser.finished or not isinstance(file, UploadFile):
                _invalid()
            if file.size and file.size > MAX_FILE:
                _invalid(413)
            digest = await asyncio.to_thread(receive, root, job_id, file.file)
        finally:
            await form.close()
        job = await store.create(principal.tenant(), job_id, digest, clock.now())
        keep = job.id == job_id
        return UploadReply(job=job, duplicate=not keep)
    except (MultiPartException, ImportErrorCode, ValueError):
        _invalid()
    except OSError:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "Import storage unavailable", status_code=503
        ) from None
    finally:
        if not keep:
            spool(root, job_id).unlink(missing_ok=True)


@router.get("", responses=_ERRORS, openapi_extra=_READ)
async def recent(principal: BrowserPrincipal, store: Store) -> list[ImportJob]:
    return await store.recent(principal.tenant())


@router.get("/{job_id}", responses=_ERRORS, openapi_extra=_READ)
async def status(job_id: UUID, principal: BrowserPrincipal, store: Store) -> ImportJob:
    try:
        return (await store.get(principal.tenant(), job_id)).job
    except ImportNotFound:
        _missing()


@router.post("/{job_id}/octopus-review", responses=_ERRORS, openapi_extra=_READ)
async def octopus_review(
    job_id: UUID, body: ReviewRequest, request: Request, principal: BrowserPrincipal, store: Store
) -> list[ReviewMemory]:
    """Match local source fingerprints. This lookup never approves or modifies memories."""
    try:
        return await store.review(
            principal.tenant(), job_id, body, request.app.state.memory_clock.now()
        )
    except ImportNotFound:
        _missing()
    except InvalidTransition:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Import or review does not match", status_code=409
        ) from None


async def _change(
    request: Request,
    principal: Principal,
    store: PostgresImportStore,
    job_id: UUID,
    version: int,
    action: ImportAction,
    options: MappingOptions | None = None,
) -> ImportJob:
    clock: Clock = request.app.state.memory_clock
    try:
        return await store.change(principal.tenant(), job_id, version, action, options, clock.now())
    except ImportNotFound:
        _missing()
    except InvalidTransition:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Import has changed or action unavailable", status_code=409
        ) from None


@router.post("/{job_id}/sample", status_code=202, responses=_ERRORS, openapi_extra=_READ)
async def sample(
    job_id: UUID, body: ImportChoice, request: Request, principal: BrowserPrincipal, store: Store
) -> ImportJob:
    return await _change(request, principal, store, job_id, body.version, "sample", body.options())


@router.post("/{job_id}/confirm", status_code=202, responses=_ERRORS, openapi_extra=_READ)
async def confirm(
    job_id: UUID, body: ImportChoice, request: Request, principal: BrowserPrincipal, store: Store
) -> ImportJob:
    return await _change(request, principal, store, job_id, body.version, "confirm", body.options())


@router.post("/{job_id}/cancel", status_code=202, responses=_ERRORS, openapi_extra=_READ)
async def cancel(
    job_id: UUID, version: Version, request: Request, principal: BrowserPrincipal, store: Store
) -> ImportJob:
    return await _change(request, principal, store, job_id, version, "cancel")


@router.delete("/{job_id}/data", status_code=202, responses=_ERRORS, openapi_extra=_READ)
async def undo(
    job_id: UUID, version: Version, request: Request, principal: BrowserPrincipal, store: Store
) -> ImportJob:
    return await _change(request, principal, store, job_id, version, "undo")


def install(app: FastAPI, storage: Path) -> None:
    app.state.import_storage = storage
    app.include_router(router)
