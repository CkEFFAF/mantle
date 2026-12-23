"""Weekly project reports and inspection of manuscript references."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.research.reports import Reports
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog

from ..authentication import identity_database, require_grant
from .research import SdkReader, SdkWriter, check_scope_owner
from .research_boards import Scope, build_boards

router = APIRouter(
    prefix="/v1/research",
    tags=["research"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 422)},
)
_META = {"x-mantle-idempotent": False}
type Period = Literal["this", "last"]


class Generate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    scope: str = Field(min_length=1, max_length=1024)
    period: Period = "last"


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    scope: str = Field(min_length=1, max_length=1024)
    text: str = Field(max_length=262144)
    doc_id: UUID | None = None


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except LookupError:
        raise MantleError(ErrorCode.NOT_FOUND, "Material unavailable", status_code=404) from None
    except ValueError:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid report input", status_code=422
        ) from None


def build_reports(db: Database, ids: IdSource, clock: Clock) -> Reports:
    from mantle.substrate.research_reports import PostgresReportStore

    return Reports(
        PostgresReportStore(db, PostgresEventLog(db, clock), ids),
        build_boards(db, ids, clock),
        clock,
        ids,
    )


async def reports(request: Request) -> Reports:
    return build_reports(
        await identity_database(request),
        request.app.state.research_ids,
        request.app.state.research_clock,
    )


Service = Annotated[Reports, Depends(reports)]


@router.get("/reports")
async def list_reports(
    scope: Scope,
    principal: SdkReader,
    service: Service,
    response: Response,
    period: Period | None = None,
) -> list[dict[str, Any]]:
    check_scope_owner(principal, scope)
    response.headers["Cache-Control"] = "no-store"
    with _errors():
        return [asdict(r) for r in await service.reports(principal.tenant(), scope, period)]


@router.post("/reports/generate", openapi_extra=_META)
async def generate(body: Generate, principal: SdkWriter, service: Service) -> dict[str, Any]:
    check_scope_owner(principal, body.scope)
    with _errors():
        return asdict(await service.generate(principal.tenant(), body.scope, body.period))


@router.post("/drafts/check", openapi_extra=_META)
async def check_draft(
    body: Draft, principal: SdkReader, service: Service, request: Request
) -> JsonObject:
    check_scope_owner(principal, body.scope)
    if body.doc_id is not None:
        await require_grant(GrantOperation.EXPERIMENTS_WRITE)(request, principal)
    with _errors():
        return await service.check(principal.tenant(), body.scope, body.text, body.doc_id)
