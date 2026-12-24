"""How far a task may go before Mantle stops it, set by the owner in Settings (0011 §4.7)."""

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.substrate.run_limits import PostgresRunLimitStore
from mantle.substrate.run_limits_protocol import (
    RANGES,
    RunLimits,
    RunLimitsConflict,
    RunLimitsInvalid,
)

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(prefix="/v1/run-limits", tags=["settings"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
}
_SAVE_ERRORS = {
    **_ERRORS,
    409: {"model": ErrorEnvelope, "description": "Changed since they were read"},
    422: {"model": ErrorEnvelope, "description": "Outside the range"},
}


class RunLimitReply(BaseModel):
    value: int
    default: int
    least: int
    most: int


class RunLimitsReply(BaseModel):
    version: int
    limits: dict[str, RunLimitReply]


class RunLimitsBody(BaseModel):
    """Every limit left out goes back to its default."""

    model_config = ConfigDict(extra="forbid", strict=True)

    version: int = Field(ge=0)
    values: dict[str, int] = Field(max_length=len(RANGES))


def _reply(limits: RunLimits) -> RunLimitsReply:
    return RunLimitsReply(
        version=limits.version,
        limits={
            name: RunLimitReply(value=getattr(limits, name), **span._asdict())
            for name, span in RANGES.items()
        },
    )


@router.get("", responses=_ERRORS)
async def read_run_limits(
    request: Request, response: Response, principal: BrowserPrincipal
) -> RunLimitsReply:
    response.headers["Cache-Control"] = "no-store"
    store = PostgresRunLimitStore(await identity_database(request))
    return _reply(await store.get(principal.tenant()))


@router.put("", responses=_SAVE_ERRORS)
async def save_run_limits(
    body: RunLimitsBody, request: Request, principal: BrowserPrincipal
) -> RunLimitsReply:
    store = PostgresRunLimitStore(await identity_database(request))
    try:
        if not body.values.keys() <= RANGES.keys():
            raise RunLimitsInvalid
        limits = RunLimits(**body.values, version=body.version)
        now = request.app.state.supervision_clock.now()
        return _reply(await store.save(principal.tenant(), limits, now))
    except RunLimitsInvalid:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "A limit is outside its range", status_code=422
        ) from None
    except RunLimitsConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "The limits were changed since", status_code=409
        ) from None
