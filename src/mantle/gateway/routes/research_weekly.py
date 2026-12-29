"""The weekly report the bots write (0027): read by the owner and the SDK, started in the browser."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.research.automation import Automations
from mantle.research.weekly import Weeklies
from mantle.substrate.research_reports_protocol import ReportNotFound
from mantle.substrate.research_weekly_protocol import Issue, WeeklyNotFound

from ..authentication import BrowserPrincipal
from .research import SdkReader, check_scope_owner
from .research_automation import automations
from .research_boards import Scope

router = APIRouter(
    prefix="/v1/research/weekly",
    tags=["research"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 422)},
)


class IssueEntry(BaseModel):
    id: UUID
    period_start: datetime
    period_end: datetime
    state: str
    """``draft``: put together by the server; ``writing``, ``done``, or ``stalled``."""
    headline: str = ""


class StartWeekly(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    scope: str = Field(min_length=1, max_length=1024)


Service = Annotated[Automations, Depends(automations)]


def _weeklies(service: Automations) -> Weeklies:
    assert service.weeklies is not None
    return service.weeklies


def _missing() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "Report unavailable", status_code=404)


def _full(weeklies: Weeklies, issue: Issue) -> dict[str, Any]:
    return {**weeklies.view(issue), "markdown": weeklies.markdown(issue)}


@router.get("")
async def list_issues(
    scope: Scope, principal: SdkReader, service: Service, response: Response
) -> list[IssueEntry]:
    """Newest first."""
    check_scope_owner(principal, scope)
    response.headers["Cache-Control"] = "no-store"
    weeklies = _weeklies(service)
    entries = []
    for row in await weeklies.store.issues(principal.tenant(), scope):
        summary = row.parts.get("summary")
        entries.append(
            IssueEntry(
                id=row.id,
                period_start=row.period_start,
                period_end=row.period_end,
                state=weeklies.state(row),
                headline=str(summary.get("headline", "")) if isinstance(summary, dict) else "",
            )
        )
    return entries


@router.get("/{issue_id}")
async def read_issue(
    issue_id: UUID, principal: SdkReader, service: Service, response: Response
) -> dict[str, Any]:
    """One issue with its numbers, texts, figures and table, and the whole as Markdown."""
    response.headers["Cache-Control"] = "no-store"
    weeklies = _weeklies(service)
    try:
        issue = await weeklies.store.get(principal.tenant(), issue_id)
    except WeeklyNotFound:
        raise _missing() from None
    check_scope_owner(principal, issue.scope_id)
    return _full(weeklies, issue)


@router.post("/write", openapi_extra={"x-mantle-idempotent": False})
async def write_issue(
    body: StartWeekly, principal: BrowserPrincipal, service: Service, request: Request
) -> dict[str, Any]:
    """Have the bots write the week so far. ``started`` is false when no bot can: the report then
    holds what the server put together."""
    check_scope_owner(principal, body.scope)
    ctx, weeklies = principal.tenant(), _weeklies(service)
    try:
        zone = await weeklies.store.timezone(ctx)
        issue, started = await service.write_now(ctx, body.scope, zone)
    except (WeeklyNotFound, ReportNotFound):
        raise _missing() from None
    if started and (wake := getattr(request.app.state, "supervision_run_wake", None)):
        wake.set()
    return {**_full(weeklies, issue), "started": started}
