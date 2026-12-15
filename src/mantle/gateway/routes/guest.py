"""Browser-only explicit guest submission, never a shell or proxy to host operations."""

from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.fabric.guest import GuestResult, GuestRunner
from mantle.substrate.shares_protocol import GuestActivity

from ..authentication import BrowserPrincipal
from .sharing import ShareStoreDependency

router = APIRouter(prefix="/v1/devices", tags=["device sharing"])


@router.get("/{device_id}/guest-jobs")
async def guest_activity(
    device_id: UUID, response: Response, principal: BrowserPrincipal, store: ShareStoreDependency
) -> list[GuestActivity]:
    """Only the requester's own metadata, even after a grant is withdrawn."""
    response.headers["Cache-Control"] = "no-store"
    return await store.guest_history(principal.tenant(), device_id)


class GuestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    input: str = Field(max_length=16384)
    timeout_s: int = Field(default=60, ge=1, le=300)
    confirmed: bool = False

    @field_validator("input")
    @classmethod
    def limit_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 16384:
            raise ValueError("Guest input is limited to 16 KiB")
        return value


@router.post(
    "/{device_id}/guest-jobs",
    openapi_extra={"x-mantle-idempotent": False},
    responses={code: {"model": ErrorEnvelope} for code in (401, 403, 404, 422, 503)},
)
async def submit_guest_job(
    device_id: UUID,
    body: GuestRequest,
    request: Request,
    principal: BrowserPrincipal,
    store: ShareStoreDependency,
) -> GuestResult:
    if not body.confirmed:
        raise MantleError(
            ErrorCode.APPROVAL_REQUIRED, "Confirm the shared-device job", status_code=403
        )
    state = request.app.state
    runner = GuestRunner(
        store, getattr(state, "device_links", None), state.device_clock, state.device_ids
    )
    return await runner.run(
        principal.tenant(), device_id, body.input, body.timeout_s, request.is_disconnected
    )
