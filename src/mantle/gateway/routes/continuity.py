"""Authenticated template copies and explicit handoffs between personal workspaces."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel

from mantle.attention.continuity import Continuity
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.substrate.bots_protocol import BotConflict, TemplateNotFound
from mantle.substrate.continuity import PostgresContinuityStore
from mantle.substrate.continuity_protocol import (
    Draft,
    Handoff,
    Instance,
    Missing,
    Model,
    Name,
    Packet,
    Stale,
    Template,
    Version,
)
from mantle.substrate.layouts import PostgresLayoutStore
from mantle.substrate.layouts_protocol import InvalidLayout, LayoutExists, LayoutUnavailable
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.tasks_protocol import TaskNotFound

from ..authentication import BrowserPrincipal, identity_database
from ..idempotency import IdempotentRequest, WriteResponse
from . import bots, tasks

_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Session required"},
    403: {"model": ErrorEnvelope, "description": "Session and CSRF required"},
    404: {"model": ErrorEnvelope, "description": "Unavailable resource"},
    409: {"model": ErrorEnvelope, "description": "Name taken or newer version available"},
    422: {"model": ErrorEnvelope, "description": "Invalid request"},
    503: {"model": ErrorEnvelope, "description": "Storage unavailable"},
}
router = APIRouter(prefix="/v1", tags=["workspace"], responses=_ERRORS)
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": True}


@asynccontextmanager
async def _errors() -> AsyncIterator[None]:
    try:
        yield
    except (Missing, LayoutUnavailable, TaskNotFound, TemplateNotFound):
        raise MantleError(ErrorCode.NOT_FOUND, "Resource unavailable", status_code=404) from None
    except Stale:
        raise MantleError(ErrorCode.VERSION_CONFLICT, "Template changed", status_code=409) from None
    except (LayoutExists, BotConflict):
        raise MantleError(ErrorCode.ALREADY_EXISTS, "Name taken", status_code=409) from None
    except InvalidLayout:
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid layout", status_code=422) from None


async def _service(request: Request, response: Response) -> Continuity:
    response.headers["Cache-Control"] = "private, no-store"
    return Continuity(
        PostgresContinuityStore(await identity_database(request)),
        request.app.state.layout_clock,
        request.app.state.layout_ids,
    )


Service = Annotated[Continuity, Depends(_service)]
Limit = Annotated[int, Query(ge=1, le=50)]


class Templates(BaseModel):
    items: list[Template]
    next_cursor: UUID | None


class Copies(BaseModel):
    items: list[Instance]
    next_cursor: UUID | None


class Replace(Draft):
    version: Version


class Instantiate(Model):
    version: Version
    name: Name | None = None


class SavedVersion(BaseModel):
    id: UUID
    version: int


class Destination(BaseModel):
    task_id: UUID | None = None
    link: str | None = None


@router.get("/templates", openapi_extra=_READ)
async def list_workspace_templates(
    principal: BrowserPrincipal, service: Service, cursor: UUID | None = None, limit: Limit = 25
) -> Templates:
    rows = await service.store.templates(principal.tenant(), cursor, limit + 1)
    return Templates(
        items=rows[:limit], next_cursor=rows[limit - 1].id if len(rows) > limit else None
    )


@router.get("/templates/{template_id}", openapi_extra=_READ)
async def get_workspace_template(
    template_id: UUID, principal: BrowserPrincipal, service: Service
) -> Template:
    async with _errors():
        return await service.store.get(principal.tenant(), template_id)


@router.post("/templates", status_code=201, response_model=SavedVersion, openapi_extra=_WRITE)
async def create_template(
    body: Draft, principal: BrowserPrincipal, service: Service, idem: IdempotentRequest
) -> Response:
    ctx = principal.tenant()

    async def save(work: UnitOfWork | None) -> WriteResponse:
        row = await service.store.save(ctx, service.ids(), body, None, work=work)
        return WriteResponse(201, row.model_dump(mode="json", include={"id", "version"}))

    return await idem.execute(ctx, body.model_dump(mode="json"), save)


@router.put("/templates/{template_id}", response_model=SavedVersion, openapi_extra=_WRITE)
async def replace_template(
    template_id: UUID,
    body: Replace,
    principal: BrowserPrincipal,
    service: Service,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()

    async def save(work: UnitOfWork | None) -> WriteResponse:
        async with _errors():
            row = await service.store.save(ctx, template_id, body, body.version, work=work)
            return WriteResponse(200, row.model_dump(mode="json", include={"id", "version"}))

    return await idem.execute(ctx, body.model_dump(mode="json"), save)


@router.delete("/templates/{template_id}", status_code=204, openapi_extra=_WRITE)
async def delete_template(
    template_id: UUID,
    version: Version,
    principal: BrowserPrincipal,
    service: Service,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()

    async def delete(work: UnitOfWork | None) -> WriteResponse:
        async with _errors():
            await service.store.delete(ctx, template_id, version, work=work)
            return WriteResponse(204, None)

    return await idem.execute(ctx, {"version": version}, delete)


@router.post(
    "/templates/{template_id}/instantiate",
    status_code=201,
    response_model=SavedVersion,
    openapi_extra=_WRITE,
)
async def instantiate_template(
    template_id: UUID,
    body: Instantiate,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
    idem: IdempotentRequest,
    found: bots.Found,
) -> Response:
    ctx = principal.tenant()
    db = await identity_database(request)
    roles = await found.templates.templates()

    async def make_copy(work: UnitOfWork | None) -> WriteResponse:
        async with _errors(), db.unit_of_work(ctx, work) as unit:
            item = await service.instantiate(
                ctx,
                template_id,
                body.version,
                body.name,
                bots=found.bots,
                roles=roles,
                layouts=PostgresLayoutStore(db),
                work=unit,
            )
            return WriteResponse(201, item.model_dump(mode="json", include={"id", "version"}))

    return await idem.execute(ctx, body.model_dump(mode="json"), make_copy)


@router.get("/template-instances", openapi_extra=_READ)
async def list_instances(
    principal: BrowserPrincipal, service: Service, cursor: UUID | None = None, limit: Limit = 25
) -> Copies:
    rows = await service.store.instances(principal.tenant(), cursor, limit + 1)
    return Copies(items=rows[:limit], next_cursor=rows[limit - 1].id if len(rows) > limit else None)


@router.delete("/template-instances/{instance_id}", status_code=204, openapi_extra=_WRITE)
async def remove_instance(
    instance_id: UUID, principal: BrowserPrincipal, service: Service, idem: IdempotentRequest
) -> Response:
    ctx = principal.tenant()

    async def remove(work: UnitOfWork | None) -> WriteResponse:
        async with _errors():
            await service.store.forget(ctx, instance_id, work=work)
            return WriteResponse(204, None)

    return await idem.execute(ctx, {}, remove)


@router.post("/handoffs", status_code=201, response_model=Destination, openapi_extra=_WRITE)
async def create_handoff(
    body: Packet,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()
    db = await identity_database(request)
    jobs = await tasks.services(request) if body.to_bot else None

    async def transfer(work: UnitOfWork | None) -> WriteResponse:
        async with _errors(), db.unit_of_work(ctx, work) as unit:
            key = await service.handoff(ctx, body, jobs.store if jobs else None, unit)
            result = (
                Destination(task_id=key) if jobs else Destination(link=f"/workspace?handoff={key}")
            )
            return WriteResponse(201, result.model_dump(mode="json"))

    response = await idem.execute(ctx, body.model_dump(mode="json"), transfer)
    if response.status_code == 201 and jobs and body.to_bot:
        if getattr(request.app.state, "run_bots", True):
            request.app.state.supervision_run_wake.set()
        else:
            await jobs.service.fill(ctx, body.to_bot)
    return response


@router.get("/handoffs/{handoff_id}", openapi_extra=_READ)
async def get_handoff(handoff_id: UUID, principal: BrowserPrincipal, service: Service) -> Handoff:
    async with _errors():
        return await service.store.handoff(principal.tenant(), handoff_id)


@router.delete("/handoffs/{handoff_id}", status_code=204, openapi_extra=_WRITE)
async def withdraw_handoff(
    handoff_id: UUID, principal: BrowserPrincipal, service: Service, idem: IdempotentRequest
) -> Response:
    ctx = principal.tenant()

    async def remove(work: UnitOfWork | None) -> WriteResponse:
        async with _errors():
            await service.store.withdraw(ctx, handoff_id, work=work)
            return WriteResponse(204, None)

    return await idem.execute(ctx, {}, remove)


def install(app: FastAPI) -> None:
    app.include_router(router)
