"""Browser controls for shared-memory spaces and proposals."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.memory.spaces import MemorySpaceService, SharePreview
from mantle.substrate.memory_protocol import (
    MEMORY_KINDS,
    InvalidMemory,
    MemoryConflict,
    MemoryForbidden,
    MemoryKind,
    MemoryNotFound,
    Sensitivity,
)
from mantle.substrate.memory_spaces import PostgresMemorySpaceStore
from mantle.substrate.memory_spaces_protocol import (
    Decision,
    Proposal,
    ProposalState,
    ReaderPolicy,
    Space,
    SpaceRules,
    Submit,
)

from ..authentication import BrowserPrincipal, identity_database
from .memory import StoreDependency

router = APIRouter(
    prefix="/v1/memory",
    tags=["memory"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422, 503)},
)
_META = {"x-mantle-idempotent": False}
_DEFAULT = SpaceRules()


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    @model_validator(mode="before")
    @classmethod
    def _reject_unknown_fields(cls, data: object) -> object:
        # Validation error paths must not reflect user-supplied field names.
        if isinstance(data, dict) and data.keys() - cls.model_fields.keys():
            raise ValueError("Unsupported memory space fields")
        return data


class _PreviewBody(_Input):
    group_id: UUID


class _ShareBody(_PreviewBody):
    redact: Annotated[bool, Field(strict=True)] = True
    source_version: Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)] | None = None
    rules_version: Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)] | None = None


class _RulesBody(_Input):
    submit: Submit = _DEFAULT.submit
    admin_kinds: tuple[MemoryKind, ...] = Field(
        default=_DEFAULT.admin_kinds, max_length=len(MEMORY_KINDS)
    )
    forbidden_sensitivity: tuple[Sensitivity, ...] = Field(
        default=_DEFAULT.forbidden_sensitivity, max_length=3
    )
    redact: Annotated[bool, Field(strict=True)] = _DEFAULT.redact
    reader_policy: ReaderPolicy = _DEFAULT.reader_policy
    version: Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)]

    def rules(self) -> SpaceRules:
        return SpaceRules(
            submit=self.submit,
            admin_kinds=self.admin_kinds,
            forbidden_sensitivity=self.forbidden_sensitivity,
            redact=self.redact,
            reader_policy=self.reader_policy,
            version=self.version,
        )


class _ProposalBody(_Input):
    kind: MemoryKind
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class _DecisionBody(_Input):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None


async def _service(request: Request, memory: StoreDependency) -> MemorySpaceService:
    database = await identity_database(request)
    clock: Clock = request.app.state.memory_clock
    ids: IdSource = request.app.state.memory_ids
    return MemorySpaceService(PostgresMemorySpaceStore(database, clock, ids), memory, clock)


Service = Annotated[MemorySpaceService, Depends(_service)]


@contextmanager
def _errors(response: Response, *, versioned: bool = False) -> Iterator[None]:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        yield
    except MemoryNotFound:
        raise MantleError(
            ErrorCode.NOT_FOUND, "Shared memory resource unavailable", status_code=404
        ) from None
    except MemoryForbidden:
        raise MantleError(
            ErrorCode.FORBIDDEN, "Shared memory action forbidden", status_code=403
        ) from None
    except MemoryConflict as error:
        if versioned:
            raise MantleError(
                ErrorCode.VERSION_CONFLICT,
                "Shared memory rules changed",
                status_code=409,
                details={"current_version": error.current},
            ) from None
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Shared memory state changed", status_code=409
        ) from None
    except InvalidMemory:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid shared memory request", status_code=422
        ) from None


def _visible(proposal: Proposal, user_id: UUID) -> Proposal:
    if proposal.user_id != user_id:
        return replace(proposal, source_memory_id=None)
    return proposal


@router.get("/spaces", openapi_extra=_META)
async def list_memory_spaces(
    response: Response, principal: BrowserPrincipal, service: Service
) -> list[Space]:
    with _errors(response):
        return await service.spaces(principal.tenant())


@router.get("/spaces/{group_id}/rules", openapi_extra=_META)
async def get_memory_space_rules(
    group_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> SpaceRules:
    with _errors(response):
        return await service.rules(principal.tenant(), group_id)


@router.put("/spaces/{group_id}/rules", openapi_extra=_META)
async def put_memory_space_rules(
    group_id: UUID,
    body: _RulesBody,
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
) -> SpaceRules:
    with _errors(response, versioned=True):
        return await service.put_rules(principal.tenant(), group_id, body.rules())


@router.get("/spaces/{group_id}/proposals", openapi_extra=_META)
async def list_memory_space_proposals(
    group_id: UUID,
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    state: Annotated[ProposalState | None, Query()] = None,
) -> list[Proposal]:
    with _errors(response):
        proposals = await service.proposals(principal.tenant(), group_id, state)
        return [_visible(proposal, principal.user_id) for proposal in proposals]


@router.post("/spaces/{group_id}/proposals", status_code=201, openapi_extra=_META)
async def submit_memory_space_proposal(
    group_id: UUID,
    body: _ProposalBody,
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
) -> Proposal:
    with _errors(response):
        proposal = await service.propose(principal.tenant(), group_id, body.kind, body.text)
        return _visible(proposal, principal.user_id)


@router.post("/{memory_id}/share/preview", openapi_extra=_META)
async def preview_memory_share(
    memory_id: UUID,
    body: _PreviewBody,
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
) -> SharePreview:
    with _errors(response):
        return await service.preview_share(principal.tenant(), memory_id, body.group_id)


@router.post("/{memory_id}/share", status_code=201, openapi_extra=_META)
async def share_memory(
    memory_id: UUID,
    body: _ShareBody,
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
) -> Proposal:
    with _errors(response):
        proposal = await service.share(
            principal.tenant(),
            memory_id,
            body.group_id,
            body.redact,
            source_version=body.source_version,
            rules_version=body.rules_version,
        )
        return _visible(proposal, principal.user_id)


@router.post("/proposals/{proposal_id}/{decision}", openapi_extra=_META)
async def decide_memory_space_proposal(
    proposal_id: UUID,
    decision: Decision,
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    body: _DecisionBody | None = None,
) -> Proposal:
    with _errors(response):
        proposal = await service.decide(
            principal.tenant(), proposal_id, decision, body.reason if body is not None else None
        )
        return _visible(proposal, principal.user_id)
