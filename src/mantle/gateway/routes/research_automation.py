"""How much of research goes on by itself, set by the owner in Settings (0026)."""

from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.tenancy import TenantContext
from mantle.research.automation import Automations
from mantle.substrate.research_automation_protocol import (
    MAX_LOOKS,
    Automation,
    AutomationConflict,
    InvalidAutomation,
    Work,
    WorkOutcome,
)

from ..authentication import BrowserPrincipal, identity_database
from ..research_automation import build_automations

router = APIRouter(prefix="/v1/research", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Forbidden"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_CHANGED: dict[int | str, dict[str, object]] = {
    **_ERRORS,
    409: {"model": ErrorEnvelope, "description": "Changed since it was read"},
}


class ProjectTeam(BaseModel):
    """Who does it in one project. ``null``: nobody can, so it does not happen there."""

    scope_id: str
    analyst_id: UUID | None
    reviewer_id: UUID | None
    reviewed: str | None = None
    """The day the last nightly check was about."""
    review_outcome: WorkOutcome | None = None
    review_task_id: UUID | None = None


class AutomationReply(BaseModel):
    level: Literal["standard", "high"]
    analyst_id: UUID | None
    reviewer_id: UUID | None
    review_at: int
    zone: str | None
    look_at: list[int]
    since: datetime | None
    version: int
    weekly_day: int | None
    """The day the bots write the weekly report, Monday is 0. ``null``: never."""
    weekly_at: int
    projects: list[ProjectTeam]


class AutomationBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    level: Literal["standard", "high"]
    analyst_id: UUID | None = Field(default=None, strict=False)
    reviewer_id: UUID | None = Field(default=None, strict=False)
    review_at: int = Field(default=0, ge=0, le=1439)
    """Minutes after midnight in ``zone``."""
    zone: str | None = Field(default=None, min_length=1, max_length=64)
    look_at: list[int] = Field(default_factory=list, max_length=MAX_LOOKS)
    """Epochs at which a training asks its bot whether to go on."""
    weekly_day: int | None = Field(default=1, ge=0, le=6)
    weekly_at: int = Field(default=1020, ge=0, le=1439)
    version: int = Field(ge=0)


async def automations(request: Request) -> Automations:
    return build_automations(
        await identity_database(request),
        request.app.state.research_clock,
        request.app.state.research_ids,
    )


async def _reply(service: Automations, ctx: TenantContext, said: Automation) -> AutomationReply:
    teams = await service.teams(ctx, said)
    last = dict[str, Work]()
    since = service.clock.now() - timedelta(days=30)
    for row in await service.store.recent(ctx, kind="review", since=since):
        last.setdefault(row.scope_id, row)
    projects = []
    for scope, team in sorted(teams.items()):
        done = last.get(scope)
        projects.append(
            ProjectTeam(
                scope_id=scope,
                analyst_id=team.analyst.id if team.analyst else None,
                reviewer_id=team.reviewer.id if team.reviewer else None,
                reviewed=done.key if done else None,
                review_outcome=done.outcome if done else None,
                review_task_id=done.task_id if done else None,
            )
        )
    return AutomationReply(
        level=said.level,
        analyst_id=said.analyst_id,
        reviewer_id=said.reviewer_id,
        review_at=said.review_at,
        zone=said.zone,
        look_at=list(said.look_at),
        since=said.since,
        version=said.version,
        weekly_day=said.weekly_day,
        weekly_at=said.weekly_at,
        projects=projects,
    )


Service = Annotated[Automations, Depends(automations)]


@router.get("/automation", responses=_ERRORS)
async def read_automation(principal: BrowserPrincipal, service: Service) -> AutomationReply:
    ctx = principal.tenant()
    return await _reply(service, ctx, await service.store.get(ctx))


@router.put("/automation", openapi_extra={"x-mantle-idempotent": False}, responses=_CHANGED)
async def save_automation(
    body: AutomationBody, principal: BrowserPrincipal, service: Service
) -> AutomationReply:
    """Only the owner in the browser: no bot or token may give itself more room."""
    ctx = principal.tenant()
    try:
        said = await service.store.save(
            ctx,
            Automation(
                body.level,
                body.analyst_id,
                body.reviewer_id,
                body.review_at,
                body.zone,
                tuple(sorted(set(body.look_at))),
                version=body.version,
                weekly_day=body.weekly_day,
                weekly_at=body.weekly_at,
            ),
            service.clock.now(),
        )
    except AutomationConflict:
        raise MantleError(
            ErrorCode.VERSION_CONFLICT, "Changed since it was read", status_code=409
        ) from None
    except InvalidAutomation as error:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    return await _reply(service, ctx, said)
