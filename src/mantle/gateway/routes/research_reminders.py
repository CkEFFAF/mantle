"""Browser-only decisions and private text. SDK readers get scheduling metadata."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.research.reminders import Detail, Reminders, Summary
from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.reminders_protocol import ReminderDecision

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
    decision: ReminderDecision
    version: int = Field(strict=True, ge=1, le=2147483647)


@contextmanager
def _errors(response: Response) -> Iterator[None]:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        yield
    except DutyNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Reminder unavailable", status_code=404) from None
    except DutyConflict:
        raise MantleError(
            ErrorCode.VERSION_CONFLICT, "Reminder changed or expired", status_code=409
        ) from None


async def reminders(request: Request) -> Reminders:
    db = await identity_database(request)
    clock = request.app.state.research_clock
    return Reminders(
        PostgresReminderStore(db, PostgresEventLog(db, clock)),
        clock,
        request.app.state.research_ids,
    )


Service = Annotated[Reminders, Depends(reminders)]


@router.get("/reminders")
async def list_reminders(
    scope: Scope, bot_id: UUID, principal: SdkReader, service: Service, response: Response
) -> list[Detail | Summary]:
    with _errors(response):
        return await service.reminders(principal, scope, bot_id)


@router.post("/reminders/{reminder_id}/decision", openapi_extra={"x-mantle-idempotent": False})
async def review_reminder(
    reminder_id: UUID,
    body: Decision,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> Summary:
    with _errors(response):
        return await service.decide(principal, body.scope, reminder_id, body.decision, body.version)
