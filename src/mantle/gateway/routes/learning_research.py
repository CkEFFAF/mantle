"""Browser-only research imports. There is no external SDK or bot grant for learning data."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field

from mantle.learning.research import ResearchSources
from mantle.substrate.learning_research import PostgresLearningResearchStore
from mantle.substrate.learning_research_protocol import ChapterRef, Kind, Material, Origin

from ..authentication import BrowserPrincipal, identity_database
from .learning import _ERRORS, _HANDLED, _READ, _WRITE, SourceReply, _Body, _fail, _source

router = APIRouter(prefix="/v1/learning/research", tags=["learning"])


class CaptureBody(_Body):
    space_id: UUID
    project_id: str = Field(min_length=1, max_length=512, pattern=r"^[^\x00]+$")
    kind: Kind
    key: UUID
    revision: int = Field(strict=True, ge=1, le=2147483647)
    snapshot_version_id: UUID | None = None


async def _service(request: Request, response: Response) -> ResearchSources:
    response.headers["Cache-Control"] = "no-store"
    return ResearchSources(
        PostgresLearningResearchStore(await identity_database(request)),
        request.app.state.learning_clock,
        request.app.state.learning_ids,
    )


Service = Annotated[ResearchSources, Depends(_service)]


@router.get("/materials", openapi_extra=_READ, responses=_ERRORS)
async def materials(
    project_id: Annotated[str, Query(min_length=1, max_length=512, pattern=r"^[^\x00]+$")],
    principal: BrowserPrincipal,
    service: Service,
) -> list[Material]:
    try:
        return await service.materials(principal.tenant(), project_id)
    except _HANDLED as error:
        _fail(error)


@router.get("/chapters", openapi_extra=_READ, responses=_ERRORS)
async def chapters(
    project_id: Annotated[str, Query(min_length=1, max_length=512, pattern=r"^[^\x00]+$")],
    kind: Kind,
    key: UUID,
    principal: BrowserPrincipal,
    service: Service,
) -> list[ChapterRef]:
    try:
        return await service.chapters(principal.tenant(), project_id, kind, key)
    except _HANDLED as error:
        _fail(error)


@router.get("/origins", openapi_extra=_READ, responses=_ERRORS)
async def origins(space_id: UUID, principal: BrowserPrincipal, service: Service) -> list[Origin]:
    try:
        return await service.origins(principal.tenant(), space_id)
    except _HANDLED as error:
        _fail(error)


@router.post("/sources", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def import_research_source(
    body: CaptureBody, principal: BrowserPrincipal, service: Service
) -> SourceReply:
    try:
        stored = await service.capture(
            principal.tenant(),
            space_id=body.space_id,
            project_id=body.project_id,
            kind=body.kind,
            key=body.key,
            revision=body.revision,
            snapshot_version_id=body.snapshot_version_id,
        )
    except _HANDLED as error:
        _fail(error)
    return _source(stored)
