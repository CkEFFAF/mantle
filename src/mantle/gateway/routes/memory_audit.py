"""Browser-session access to the account's memory audit history."""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, FastAPI, Query, Request, Response
from pydantic import AwareDatetime, BaseModel

from mantle.context.memory_audit import MemoryAccessAudit, MemoryAccessAuditPage
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import grant_scope
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.memory_access_log import PostgresMemoryAccessLog
from mantle.substrate.memory_access_log_protocol import (
    AccessCursor,
    AccessFilter,
    AccessForbidden,
    AccessGroupNotFound,
    AccessOp,
)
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
_PRIVATE_CACHE = "private, no-store"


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


def _invalid(message: str) -> NoReturn:
    raise MantleError(ErrorCode.VALIDATION_FAILED, message, status_code=422)


def _not_found() -> NoReturn:
    raise MantleError(ErrorCode.NOT_FOUND, "Memory audit space unavailable", status_code=404)


def _access_cursor(value: str | None) -> AccessCursor | None:
    if value is None:
        return None
    try:
        iso, _, entry = value.partition("|")
        at = datetime.fromisoformat(iso)
        identifier = UUID(entry.removeprefix("access:"))
        if at.utcoffset() is not None and entry == f"access:{identifier}":
            return at.astimezone(UTC), identifier
    except (ValueError, OverflowError):
        pass
    _invalid("Invalid memory access audit cursor")


def _group_id(space: str | None, user_id: UUID) -> UUID | None:
    if space is None or space == "me":
        return None
    kind, separator, identifier = space.partition(":")
    if not separator:
        kind, identifier = "group", kind
    if kind not in ("user", "group"):
        _invalid("Invalid memory audit space")
    try:
        owner = UUID(identifier)
    except ValueError:
        _invalid("Invalid memory audit space")
    if kind == "group":
        return owner
    if owner != user_id:
        _not_found()
    return None


def _utc(value: datetime | None) -> datetime | None:
    try:
        return value.astimezone(UTC) if value is not None else None
    except (ValueError, OverflowError):
        _invalid("Invalid memory audit timestamp")


async def _access(
    request: Request,
    db: Database,
    ctx: TenantContext,
    filters: AccessFilter,
    cursor: AccessCursor | None,
    limit: int,
    *,
    csv_format: bool,
) -> MemoryAccessAuditPage | Response:
    clock: Clock = request.app.state.memory_audit_clock
    ids: IdSource = request.app.state.memory_audit_ids
    service = MemoryAccessAudit(PostgresMemoryAccessLog(db), db.unit_of_work, clock, ids)
    try:
        if not csv_format:
            return await service.page(ctx, filters, cursor, limit)
        data = await service.export(ctx, filters, cursor, limit)
    except AccessGroupNotFound:
        _not_found()
    except (AccessForbidden, *CONNECTION_ERRORS):
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "Memory audit storage unavailable", status_code=503
        ) from None
    headers = {
        "Cache-Control": _PRIVATE_CACHE,
        "Content-Disposition": 'attachment; filename="mantle-memory-audit.csv"',
    }
    if data.next_cursor is not None:
        headers["X-Mantle-Next-Cursor"] = data.next_cursor
    return Response(data.csv, headers=headers, media_type="text/csv")


@router.get(
    "",
    response_model=MemoryAuditPage | MemoryAccessAuditPage,
    openapi_extra={"x-mantle-idempotent": False},
    responses={
        200: {
            "content": {"text/csv": {"schema": {"type": "string"}}},
            "headers": {
                "X-Mantle-Next-Cursor": {
                    "description": "Continuation cursor when more CSV rows match the filters",
                    "schema": {"type": "string"},
                }
            },
        },
        401: {"model": ErrorEnvelope, "description": "Authentication required"},
        403: {"model": ErrorEnvelope, "description": "Browser session required"},
        404: {"model": ErrorEnvelope, "description": "Audit space unavailable"},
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
    view: Annotated[Literal["access"] | None, Query()] = None,
    format_: Annotated[Literal["csv", "json"] | None, Query(alias="format")] = None,
    actor: Annotated[UUID | None, Query()] = None,
    op: Annotated[AccessOp | None, Query()] = None,
    memory_id: Annotated[UUID | None, Query()] = None,
    start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    end: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    space: Annotated[str | None, Query(max_length=48)] = None,
) -> MemoryAuditPage | MemoryAccessAuditPage | Response:
    response.headers["Cache-Control"] = _PRIVATE_CACHE
    ctx = principal.tenant()
    if any(value is not None for value in (view, format_, actor, op, memory_id, start, end, space)):
        if scope is not None or audit_filter != "all":
            _invalid("History filters cannot be combined with memory access filters")
        start, end = _utc(start), _utc(end)
        if start is not None and end is not None and start > end:
            _invalid("Invalid memory audit time range")
        filters = AccessFilter(
            actor=actor,
            op=op,
            memory_id=memory_id,
            start=start,
            end=end,
            group_id=_group_id(space, ctx.user_id),
        )
        access_before = _access_cursor(cursor)
        db = await identity_database(request)
        return await _access(
            request, db, ctx, filters, access_before, limit, csv_format=format_ == "csv"
        )
    before = _cursor(cursor)
    scope_id = _scope(scope)
    clock: Clock = request.app.state.memory_audit_clock
    db = await identity_database(request)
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


def configure(app: FastAPI, clock: Clock, ids: IdSource) -> None:
    app.state.memory_audit_clock = clock
    app.state.memory_audit_ids = ids
    app.include_router(router)
