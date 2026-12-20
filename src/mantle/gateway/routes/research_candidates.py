"""Owner review of project candidates. Only a browser can read the draft text."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock
from mantle.research.candidates import Detail, Review, Summary
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.research_candidates import PostgresCandidateStore
from mantle.substrate.research_candidates_protocol import (
    CandidateConflict,
    CandidateDecision,
    CandidateNotFound,
    CandidateStatus,
    InvalidCandidate,
)

from ..authentication import BrowserPrincipal, identity_database
from .research import SdkReader
from .research_boards import Scope

router = APIRouter(
    prefix="/v1/research",
    tags=["research"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422)},
)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    scope: str = Field(min_length=1, max_length=1024)
    status: CandidateDecision
    version: int = Field(strict=True, ge=1, le=2147483647)


@contextmanager
def _errors(response: Response) -> Iterator[None]:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        yield
    except CandidateNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Candidate unavailable", status_code=404) from None
    except CandidateConflict:
        raise MantleError(
            ErrorCode.VERSION_CONFLICT, "Candidate changed", status_code=409
        ) from None
    except InvalidCandidate:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid candidate request", status_code=422
        ) from None


async def candidates(request: Request) -> Review:
    db = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    return Review(PostgresCandidateStore(db, PostgresEventLog(db, clock)), clock)


Service = Annotated[Review, Depends(candidates)]


@router.get("/candidates")
async def list_candidates(
    scope: Scope,
    principal: SdkReader,
    service: Service,
    response: Response,
    status: CandidateStatus | None = None,
) -> list[Summary]:
    with _errors(response):
        return await service.candidates(principal, scope, status)


@router.get("/candidates/{candidate_id}")
async def get_candidate(
    candidate_id: UUID, scope: Scope, principal: SdkReader, service: Service, response: Response
) -> Detail | Summary:
    """Only the owner's browser session receives the untrusted proposal."""
    with _errors(response):
        return await service.get(principal, scope, candidate_id)


@router.post("/candidates/{candidate_id}/decide", openapi_extra={"x-mantle-idempotent": False})
async def review_candidate(
    candidate_id: UUID,
    body: Decision,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> Summary:
    """Accept a draft or reject it. This never runs or approves a proposed action."""
    with _errors(response):
        return await service.decide(principal, body.scope, candidate_id, body.status, body.version)
