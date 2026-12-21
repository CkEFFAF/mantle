"""Structured run results over HTTP (m32 §4.19): labelled arrays and tables from the SDK capture
framework, read by boards, records and bots. The platform stores shapes and numbers only."""

from datetime import datetime
from typing import Annotated, Any, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_protocol import ResearchNotFound
from mantle.substrate.research_results import PostgresResultStore
from mantle.substrate.research_results_protocol import InvalidResult, Result, ResultNotFound
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunNotFound

from ..authentication import identity_database, require_grant
from .research import check_scope_owner

router = APIRouter(prefix="/v1/research", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_WRITE = {"x-mantle-idempotent": False}
SdkReader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]
SdkWriter = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResultBody(_Body):
    key: str = Field(min_length=1, max_length=160)
    kind: Literal["array", "table"]
    at: dict[str, float | int] = Field(default_factory=dict, max_length=8)
    payload: dict[str, Any]


class ResultsBody(_Body):
    items: list[ResultBody] = Field(min_length=1, max_length=50)


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, InvalidResult):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


async def store(request: Request) -> PostgresResultStore:
    return PostgresResultStore(await identity_database(request))


Store = Annotated[PostgresResultStore, Depends(store)]


async def run_scope(request: Request, principal: Principal, run_id: UUID) -> str:
    """The project of a research run, from its variant (404 for runs outside any project)."""
    database = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    log = PostgresEventLog(database, clock)
    ctx = principal.tenant()
    info = await PostgresRunInfoStore(database, log).get(ctx, run_id)
    if info.variant_id is None:
        raise ResultNotFound
    archive = PostgresResearchStore(database, log)
    variant = await archive.get_variant(ctx, info.variant_id)
    return (await archive.get_idea(ctx, variant.idea_id)).scope_id


def _public(r: Result) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "run_id": str(r.run_id),
        "key": r.key,
        "kind": r.kind,
        "at": dict(r.at),
        "payload": dict(r.payload),
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


_HANDLED = (ResultNotFound, InvalidResult, RunNotFound, ResearchNotFound)


@router.post("/runs/{run_id}/results", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def add_results(
    request: Request, run_id: UUID, body: ResultsBody, principal: SdkWriter, results: Store
) -> dict[str, Any]:
    ctx = principal.tenant()
    ids: IdSource = request.app.state.research_ids
    now: datetime = request.app.state.research_clock.now()
    try:
        scope = await run_scope(request, principal, run_id)
        check_scope_owner(principal, scope)
        saved = await results.add(
            ctx,
            [
                Result(ids(), scope, run_id, i.key, i.kind, dict(i.payload), dict(i.at))
                for i in body.items
            ],
            now,
        )
    except _HANDLED as error:
        _fail(error)
    return {"saved": len(saved), "ids": [str(r.id) for r in saved]}


@router.get("/results", responses=_ERRORS)
async def read_results(
    principal: SdkReader,
    results: Store,
    scope: Annotated[str, Query(min_length=1, max_length=1024)],
    run_id: Annotated[list[UUID], Query(min_length=1, max_length=40)],
    key: Annotated[list[str], Query(min_length=1, max_length=40)],
) -> list[dict[str, Any]]:
    check_scope_owner(principal, scope)
    try:
        rows = await results.for_runs(principal.tenant(), scope, list(run_id), list(key))
    except _HANDLED as error:
        _fail(error)
    return [_public(r) for r in rows]


@router.get("/results/catalog", responses=_ERRORS)
async def catalog(
    principal: SdkReader,
    results: Store,
    scope: Annotated[str, Query(min_length=1, max_length=1024)],
) -> list[dict[str, Any]]:
    check_scope_owner(principal, scope)
    return await results.catalog(principal.tenant(), scope)
