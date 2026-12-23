"""Read-only project audit summaries. Reversal requires a browser session."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.actions_protocol import ActionStore
from mantle.substrate.research_protocol import InvalidResearch, check_scope

from ..authentication import identity_database
from .actions import ActionPage, _cursor
from .research import SdkReader, check_scope_owner
from .research_boards import Scope

router = APIRouter(
    prefix="/v1/research",
    tags=["research"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 422)},
)
type ResearchActor = Literal["sdk", "system", "rule", "bot", "user"]


async def audit_store(request: Request) -> ActionStore:
    return PostgresActionStore(await identity_database(request))


@router.get("/actions", openapi_extra={"x-mantle-idempotent": False})
async def list_research_actions(
    scope: Scope,
    principal: SdkReader,
    response: Response,
    store: Annotated[ActionStore, Depends(audit_store)],
    actor: ResearchActor | None = None,
    cursor: Annotated[str | None, Query(max_length=96)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> ActionPage:
    """Return newest changes first. Undoable indicates eligibility for browser confirmation."""
    response.headers["Cache-Control"] = "private, no-store"
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, scope)
        if not scope.rsplit("/", 1)[-1].startswith("project:") or scope.count("/project:") != 1:
            raise InvalidResearch("scope")
    except InvalidResearch:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid project scope", status_code=422
        ) from None
    rows = await store.page(
        ctx, scope=scope, actor=actor, before=_cursor(cursor), limit=limit + 1, research_only=True
    )
    if any(
        row.scope_id != scope
        or row.target_owner_id != ctx.user_id
        or not row.action.startswith("research.")
        for row in rows
    ):
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404)
    items = [
        row if row.undone_at is None else row.model_copy(update={"undoable": False})
        for row in rows[:limit]
    ]
    after = None
    if len(rows) > limit:
        after = f"{items[-1].created_at.isoformat()}|{items[-1].id}"
    return ActionPage(items=items, next_cursor=after)
