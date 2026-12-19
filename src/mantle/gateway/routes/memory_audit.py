"""Browser-session access to the account's memory audit history."""

import re
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, FastAPI, Query, Request, Response
from pydantic import BaseModel

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import grant_scope
from mantle.core.protocol import Clock
from mantle.substrate.memory_audit import (
    TRACE_RETENTION_DAYS,
    AuditCursor,
    AuditFilter,
    MemoryAuditEntry,
    MemoryAuditSummary,
    PostgresMemoryAudit,
)
from mantle.substrate.memory_policy import PostgresMemoryPolicyStore

from ..authentication import BrowserPrincipal, identity_database

router = APIRouter(prefix="/v1/memory/audit", tags=["memory"])
_CURSOR = re.compile(
    r"(?:event:[1-9][0-9]{0,18}|trace:[0-9a-f-]{36}:(?:recalled|used):[0-9a-f-]{36})"
)


class MemoryAuditPage(BaseModel):
    items: list[MemoryAuditEntry]
    next_cursor: str | None
    summary: MemoryAuditSummary | None
    retention_days: Literal[180, 365]
    trace_retention_days: Literal[30] = TRACE_RETENTION_DAYS


def _cursor(value: str | None) -> AuditCursor | None:
    if value is None:
        return None
    try:
        iso, _, entry = value.partition("|")
        at = datetime.fromisoformat(iso)
        if at.utcoffset() is not None and _CURSOR.fullmatch(entry):
            return at, entry
    except (ValueError, OverflowError):
        pass
    raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid memory audit cursor", status_code=422)


def _scope(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        if grant_scope(value) == value:
            return value
    except ValueError:
        pass
    raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid memory audit scope", status_code=422)


@router.get(
    "",
    openapi_extra={"x-mantle-idempotent": False},
    responses={
        401: {"model": ErrorEnvelope, "description": "Authentication required"},
        403: {"model": ErrorEnvelope, "description": "Browser session required"},
        422: {"model": ErrorEnvelope, "description": "Invalid filter or cursor"},
        503: {"model": ErrorEnvelope, "description": "Audit storage unavailable"},
    },
)
async def list_memory_audit(
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    cursor: Annotated[str | None, Query(max_length=140)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
    audit_filter: Annotated[AuditFilter, Query(alias="filter")] = "all",
    scope: Annotated[str | None, Query(max_length=1024)] = None,
) -> MemoryAuditPage:
    response.headers["Cache-Control"] = "private, no-store"
    before = _cursor(cursor)
    scope_id = _scope(scope)
    clock: Clock = request.app.state.memory_audit_clock
    db = await identity_database(request)
    ctx = principal.tenant()
    policy = await PostgresMemoryPolicyStore(db).get(ctx)
    rows, summary = await PostgresMemoryAudit(db).page(
        ctx,
        clock.now(),
        before,
        limit + 1,
        retention_days=policy.audit_retention_days,
        audit_filter=audit_filter,
        scope_id=scope_id,
    )
    after = None
    if len(rows) > limit:
        last = rows[limit - 1]
        after = f"{last.occurred_at.isoformat()}|{last.id}"
    return MemoryAuditPage(
        items=rows[:limit],
        next_cursor=after,
        summary=summary,
        retention_days=policy.audit_retention_days,
    )


def configure(app: FastAPI, clock: Clock) -> None:
    app.state.memory_audit_clock = clock
    app.include_router(router)
