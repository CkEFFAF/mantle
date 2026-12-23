"""Codebase cards over HTTP (m32 §4.17). The SDK on the device pushes scans; people and bots add
the written summary; everyone (including bots new to the project) reads the same card."""

from datetime import datetime
from typing import Annotated, Any, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.protocol import Clock
from mantle.substrate.research_code import PostgresCodeCardStore
from mantle.substrate.research_code_protocol import (
    CodeCard,
    CodeCardConflict,
    CodeCardNotFound,
    CodeCardStore,
    InvalidCodeCard,
)

from ..authentication import CurrentPrincipal, identity_database
from .research import authorize_research_project

router = APIRouter(prefix="/v1/research", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Forbidden"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The item changed"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_WRITE = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScanBody(_Body):
    commit: str = Field(default="", max_length=64)
    card: dict[str, Any]
    excerpts: dict[str, Any] = Field(default_factory=dict)


class SummaryBody(_Body):
    summary: str = Field(max_length=8000)
    version: int = Field(ge=1)


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, CodeCardConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The card changed",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidCodeCard):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (CodeCardNotFound, CodeCardConflict, InvalidCodeCard)


async def store(request: Request) -> PostgresCodeCardStore:
    return PostgresCodeCardStore(await identity_database(request))


Store = Annotated[CodeCardStore, Depends(store)]


def _now(request: Request) -> datetime:
    clock: Clock = request.app.state.research_clock
    return clock.now()


def _public(card: CodeCard) -> dict[str, Any]:
    excerpts: dict[str, Any] = dict(card.excerpts)
    return {
        "repo_id": str(card.repo_id),
        "commit": card.commit,
        "card": dict(card.card),
        "excerpts": [
            {
                "id": k,
                "path": v.get("path"),
                "start": v.get("start"),
                "end": v.get("end"),
                "name": v.get("name"),
            }
            for k, v in excerpts.items()
        ],
        "summary": card.summary,
        "summary_by": dict(card.summary_by),
        "scanned_at": card.scanned_at.isoformat() if card.scanned_at else None,
        "version": card.version,
    }


@router.get("/repos/{repo_id}/card", responses=_ERRORS)
async def get_card(
    request: Request,
    repo_id: UUID,
    principal: CurrentPrincipal,
    cards: Store,
) -> dict[str, Any]:
    ctx = principal.tenant()
    try:
        scope = await cards.project(ctx, repo_id)
        await authorize_research_project(request, principal, GrantOperation.EXPERIMENTS_READ, scope)
        return _public(await cards.get(ctx, repo_id))
    except _HANDLED as error:
        _fail(error)


@router.get("/repos/{repo_id}/card/excerpts/{excerpt_id:path}", responses=_ERRORS)
async def get_excerpt(
    request: Request,
    repo_id: UUID,
    excerpt_id: str,
    principal: CurrentPrincipal,
    cards: Store,
) -> dict[str, Any]:
    ctx = principal.tenant()
    try:
        scope = await cards.project(ctx, repo_id)
        await authorize_research_project(request, principal, GrantOperation.EXPERIMENTS_READ, scope)
        card = await cards.get(ctx, repo_id)
    except _HANDLED as error:
        _fail(error)
    if excerpt_id not in card.excerpts:
        _fail(CodeCardNotFound())
    excerpt: Any = card.excerpts[excerpt_id]
    return dict(excerpt)


@router.put("/repos/{repo_id}/card", openapi_extra=_WRITE, responses=_ERRORS)
async def push_scan(
    request: Request, repo_id: UUID, body: ScanBody, principal: CurrentPrincipal, cards: Store
) -> dict[str, Any]:
    """A fresh scan from the device replaces the scanned part; the written summary is kept."""
    ctx, now = principal.tenant(), _now(request)
    try:
        scope = await cards.project(ctx, repo_id)
        await authorize_research_project(
            request, principal, GrantOperation.EXPERIMENTS_WRITE, scope
        )
        try:
            current = await cards.get(ctx, repo_id)
        except CodeCardNotFound:
            current = None
        card = CodeCard(
            repo_id,
            body.commit,
            body.card,
            body.excerpts,
            current.summary if current else "",
            dict(current.summary_by) if current else {},
            now,
        )
        saved = await cards.save(ctx, card, now, expected=current.version if current else None)
    except _HANDLED as error:
        _fail(error)
    return _public(saved)


@router.put("/repos/{repo_id}/card/summary", openapi_extra=_WRITE, responses=_ERRORS)
async def set_summary(
    request: Request, repo_id: UUID, body: SummaryBody, principal: CurrentPrincipal, cards: Store
) -> dict[str, Any]:
    """The written overview (what the data is, how the model works, where to change things)."""
    from dataclasses import replace

    ctx = principal.tenant()
    try:
        scope = await cards.project(ctx, repo_id)
        await authorize_research_project(
            request, principal, GrantOperation.EXPERIMENTS_WRITE, scope
        )
        current = await cards.get(ctx, repo_id)
        who: dict[str, Any] = {"kind": "user" if principal.kind.name == "SESSION" else "sdk"}
        saved = await cards.save(
            ctx,
            replace(current, summary=body.summary, summary_by=who),
            _now(request),
            expected=body.version,
        )
    except _HANDLED as error:
        _fail(error)
    return _public(saved)
