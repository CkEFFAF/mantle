"""Take your data with you, or delete the account (m16 §5)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from mantle.auth.account import AccountClosure
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock
from mantle.files.account_export import AccountExport
from mantle.substrate.account_export import PostgresAccountExport
from mantle.substrate.account_export_protocol import ExportSize
from mantle.substrate.auth import PostgresAccountClosure, PostgresAccountStore
from mantle.substrate.events import PostgresEventLog

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database

router = APIRouter(prefix="/v1/me", tags=["account"])
_WRITE = {"x-mantle-idempotent": False}
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or a recent check required"},
    403: {"model": ErrorEnvelope, "description": "Browser session or CSRF check failed"},
    503: {"model": ErrorEnvelope, "description": "Storage unavailable"},
}


class DeleteAccount(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    username: str = Field(min_length=1, max_length=64)


class DeletionScheduled(BaseModel):
    delete_after: datetime


async def _closure(request: Request) -> AccountClosure:
    database = await identity_database(request)
    clock: Clock = request.app.state.login_clock
    events = PostgresEventLog(database, clock)
    return AccountClosure(
        PostgresAccountClosure(database, events), PostgresAccountStore(database, events), clock
    )


Closure = Annotated[AccountClosure, Depends(_closure)]


async def _exports(request: Request) -> PostgresAccountExport:
    return PostgresAccountExport(await identity_database(request))


Exports = Annotated[PostgresAccountExport, Depends(_exports)]


@router.get("/export/size", responses=_ERRORS)
async def export_size(response: Response, principal: RecentPrincipal, store: Exports) -> ExportSize:
    response.headers["Cache-Control"] = "no-store"
    return await store.size(principal.tenant())


@router.get(
    "/export",
    response_class=StreamingResponse,
    responses={
        **_ERRORS,
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}},
    },
)
async def export_everything(
    request: Request, principal: RecentPrincipal, store: Exports
) -> StreamingResponse:
    clock: Clock = request.app.state.login_clock
    objects = getattr(request.app.state, "library_objects", None)
    if objects is None:
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "File storage is not configured", status_code=503
        )
    name = f"mantle-export-{clock.now():%Y-%m-%d}.zip"
    return StreamingResponse(
        AccountExport(store, objects, clock).stream(principal.tenant()),
        media_type="application/zip",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="{name}"',
        },
    )


@router.post(
    "/delete",
    status_code=202,
    openapi_extra=_WRITE,
    responses={
        **_ERRORS,
        400: {"model": ErrorEnvelope, "description": "Unreadable request body"},
        409: {"model": ErrorEnvelope, "description": "Only administrator or group owner"},
        422: {"model": ErrorEnvelope, "description": "Username does not match"},
    },
)
async def delete_account(
    body: DeleteAccount, principal: RecentPrincipal, service: Closure
) -> DeletionScheduled:
    return DeletionScheduled(delete_after=await service.request(principal, body.username))


@router.post("/delete/cancel", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def cancel_deletion(principal: BrowserPrincipal, service: Closure) -> Response:
    await service.cancel(principal)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def install(app: FastAPI) -> None:
    app.include_router(router)
