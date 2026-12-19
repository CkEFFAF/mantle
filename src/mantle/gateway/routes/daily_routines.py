"""Daily routines over HTTP: built-in templates and one-sentence drafts (m34 §4.4; 0010 §6).

Creating, changing, running and listing routines uses the M5 trigger API (``/v1/triggers``,
which asks for a recent password check); these endpoints only prepare the definition.
"""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.daily.routines import FOOTER, TEMPLATES, UnclearSchedule, parse

from ..authentication import BrowserPrincipal

router = APIRouter(prefix="/v1/daily", tags=["daily"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    422: {"model": ErrorEnvelope, "description": "No schedule in the sentence"},
}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RoutineDraftReply(_Body):
    key: str | None
    name: str
    bot_slug: str
    cron: str
    when: str
    instructions: str
    description: str
    """What the bot's task carries: the instructions plus the standing routine rules."""


class ParseBody(_Body):
    text: str = Field(min_length=2, max_length=300)


@router.get("/routine-templates", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def routine_templates(principal: BrowserPrincipal) -> list[RoutineDraftReply]:
    return [
        RoutineDraftReply(
            key=t.key,
            name=t.name,
            bot_slug=t.bot_slug,
            cron=t.cron,
            when=t.when,
            instructions=t.instructions,
            description=t.instructions + FOOTER,
        )
        for t in TEMPLATES
    ]


@router.post("/routines/parse", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def parse_routine(body: ParseBody, principal: BrowserPrincipal) -> RoutineDraftReply:
    try:
        draft = parse(body.text)
    except UnclearSchedule:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "Say when, e.g. 每天 8 点 / 每周五下午 4 点 / 每月 1 号",
            status_code=422,
        ) from None
    return RoutineDraftReply(
        key=None,
        name=draft.name,
        bot_slug=draft.bot_slug,
        cron=draft.cron,
        when=draft.when,
        instructions=draft.instructions,
        description=draft.instructions + FOOTER,
    )
