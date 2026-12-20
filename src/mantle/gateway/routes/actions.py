"""Session-only action summaries and idempotent, single-use reversals."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Query, Request, Response
from pydantic import BaseModel

from mantle.attention.actions import History
from mantle.auth.sessions import step_up_required
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.protocol import Clock, JsonObject
from mantle.substrate.action_restore import restore
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.actions_protocol import (
    Action,
    ActionConflict,
    ActionMissing,
    ActionUnavailable,
    ActorKind,
    Cursor,
)
from mantle.substrate.library_protocol import Conflict, Missing
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.skills import PostgresSkillStore

from ..authentication import BrowserPrincipal, authorize_scope, identity_database, require_step_up
from ..idempotency import IdempotentRequest, WriteResponse
from ..memory_writes import memory_writer_store
from ..skills import BUILTINS
from .library import Service

router = APIRouter(prefix="/v1/actions", tags=["actions"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or recent step-up required"},
    403: {
        "model": ErrorEnvelope,
        "description": "Browser session or CSRF required",
    },
    404: {"model": ErrorEnvelope, "description": "Action or target unavailable"},
    409: {"model": ErrorEnvelope, "description": "Target changed or action cannot be undone"},
    422: {"model": ErrorEnvelope, "description": "Invalid filter, action or cursor"},
    503: {"model": ErrorEnvelope, "description": "History unavailable"},
}


class _NeedsConfirmation(Exception):
    """Leave the idempotency key unclaimed until the user confirms."""


class ActionPage(BaseModel):
    items: list[Action]
    next_cursor: str | None = None


def _cursor(value: str | None) -> Cursor | None:
    if value is None:
        return None
    try:
        iso, _, key = value.partition("|")
        at = datetime.fromisoformat(iso)
        if at.utcoffset() is None:
            raise ValueError
        return at, UUID(key)
    except (ValueError, OverflowError):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid action cursor", status_code=422
        ) from None


@router.get("", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def list_actions(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    scope: Annotated[
        str | None, Query(min_length=3, max_length=1024, pattern=r"^[^\x00]+$")
    ] = None,
    actor: ActorKind | None = None,
    cursor: Annotated[str | None, Query(max_length=96)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> ActionPage:
    response.headers["Cache-Control"] = "private, no-store"
    history = History(
        PostgresActionStore(await identity_database(request)), request.app.state.action_clock
    )
    items, after = await history.page(principal.tenant(), scope, actor, _cursor(cursor), limit)
    return ActionPage(items=items, next_cursor=after)


@router.post(
    "/{action_id}/undo",
    status_code=204,
    openapi_extra={"x-mantle-idempotent": True, "x-mantle-step-up": "sensitive"},
    responses=_ERRORS,
)
async def undo_action(
    action_id: UUID,
    request: Request,
    principal: BrowserPrincipal,
    idem: IdempotentRequest,
    library: Service,
) -> Response:
    """Undo a single action. Sensitive bot settings require recent step-up confirmation."""
    ctx = principal.tenant()
    db = await identity_database(request)
    clock: Clock = request.app.state.action_clock
    history = History(PostgresActionStore(db), clock)

    async def apply(row: Action, inverse: JsonObject, work: UnitOfWork) -> None:
        if row.sensitive:
            try:
                await require_step_up(request, principal)
            except MantleError:
                raise _NeedsConfirmation from None
        if row.action == "file.write":
            await authorize_scope(request, principal, GrantOperation.LIBRARY_WRITE, row.scope_id)
            try:
                async with library.store.transaction(ctx, write=True, work=work) as tx:
                    current = await tx.item(row.target_id)
                    if current.version != row.after_version:
                        raise ActionConflict(row.after_version, current.version)
                    await library.revert(
                        row.target_id, UUID(str(inverse["revision"])), row.after_version, work=work
                    )
            except Missing:
                raise ActionMissing from None
            except Conflict:
                raise ActionUnavailable from None
        else:
            await restore(
                db,
                ctx,
                row,
                inverse,
                work,
                clock,
                memory_writer_store(request.app, db),
                skills=PostgresSkillStore(db, BUILTINS),
            )

    async def save(work: UnitOfWork | None) -> WriteResponse:
        try:
            await history.undo(ctx, action_id, apply, work=work)
        except ActionMissing:
            raise MantleError(ErrorCode.NOT_FOUND, "Action unavailable", status_code=404) from None
        except ActionConflict as error:
            raise MantleError(
                ErrorCode.VERSION_CONFLICT,
                "Target changed",
                status_code=409,
                details={"expected": error.expected, "current": error.current},
            ) from None
        except ActionUnavailable:
            raise MantleError(
                ErrorCode.STATE_CONFLICT, "Action cannot be undone", status_code=409
            ) from None
        return WriteResponse(204, None)

    try:
        return await idem.execute(ctx, {"action_id": str(action_id)}, save)
    except _NeedsConfirmation:
        raise step_up_required() from None


def install(app: FastAPI, *, clock: Clock) -> None:
    app.state.action_clock = clock
    app.include_router(router)
