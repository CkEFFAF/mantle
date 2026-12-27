"""Experiment events over HTTP (m32 §4.15; R-15).

The SDK and the device supervisor post batches (``experiments.write``); offline buffers replay in
order and retries are ignored by event id. A finished event gets the deterministic summary.
Project error-class patterns are a browser action.
"""

from datetime import datetime
from typing import Annotated, Any, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.research.events import Events, Goal
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_events_protocol import (
    ClassField,
    ClassRule,
    Event,
    EventNotFound,
    EventSource,
    InvalidEvent,
)
from mantle.substrate.research_protocol import InvalidResearch, check_scope
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunNotFound

from ..authentication import identity_database, require_grant
from .research import check_scope_owner

router = APIRouter(prefix="/v1/research", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Forbidden"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_WRITE = {"x-mantle-idempotent": False}
SdkWriter = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]
SdkReader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EventBody(_Body):
    id: UUID
    scope: str = Field(min_length=1, max_length=1024)
    kind: str = Field(max_length=40)
    source: Literal["sdk", "supervisor"]
    run_id: UUID | None = None
    queue_item_id: UUID | None = None
    device_id: UUID | None = None
    seq: int = Field(default=0, ge=0, lt=2**31)
    err_class: str | None = Field(default=None, max_length=20)
    fingerprint: str | None = Field(default=None, max_length=12)
    payload: dict[str, Any] = Field(default_factory=dict)
    stderr_ref: UUID | None = None
    at: datetime | None = None
    goal: dict[str, Any] | None = None
    """For ``exp.run.finished``: ``{metric, direction, notable}`` for the summary."""


class EventsBody(_Body):
    events: list[EventBody] = Field(min_length=1, max_length=100)


class EventReply(_Body):
    id: UUID
    scope_id: str
    kind: str
    source: EventSource
    sources: list[str]
    run_id: UUID | None
    queue_item_id: UUID | None
    device_id: UUID | None
    seq: int
    err_class: str | None
    fingerprint: str | None
    payload: dict[str, Any]
    stderr_ref: UUID | None
    created_at: datetime | None


class IngestReply(_Body):
    event: EventReply
    created: bool
    seen_before: int
    last_run: UUID | None


class RuleBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    err_class: str = Field(max_length=20)
    pattern: str = Field(min_length=1, max_length=300)
    field: ClassField


class RuleReply(_Body):
    id: UUID
    scope_id: str
    err_class: str
    pattern: str
    field: ClassField
    version: int


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, InvalidEvent | InvalidResearch):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (EventNotFound, InvalidEvent, InvalidResearch, RunNotFound)


async def events(request: Request) -> Events:
    database = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    log = PostgresEventLog(database, clock)
    ids: IdSource = request.app.state.research_ids
    return Events(
        PostgresEventStore(database, log),
        PostgresRunInfoStore(database, log),
        PostgresExperimentStore(database),
        PostgresResearchStore(database, log),
        ids,
        clock.now,
    )


Service = Annotated[Events, Depends(events)]


def _event(e: Event) -> EventReply:
    return EventReply(
        id=e.id,
        scope_id=e.scope_id,
        kind=e.kind,
        source=e.source,
        sources=list(e.sources),
        run_id=e.run_id,
        queue_item_id=e.queue_item_id,
        device_id=e.device_id,
        seq=e.seq,
        err_class=e.err_class,
        fingerprint=e.fingerprint,
        payload=dict(e.payload),
        stderr_ref=e.stderr_ref,
        created_at=e.created_at,
    )


def _goal(raw: dict[str, Any] | None) -> Goal | None:
    if not raw or not isinstance(raw.get("metric"), str):
        return None
    notable = raw.get("notable")
    return Goal(
        raw["metric"][:128],
        "min" if raw.get("direction") == "min" else "max",
        float(notable) if isinstance(notable, int | float) else None,
    )


@router.post("/events", openapi_extra=_WRITE, responses=_ERRORS)
async def post_events(
    request: Request, body: EventsBody, principal: SdkWriter, service: Service
) -> list[IngestReply]:
    for item in body.events:
        check_scope_owner(principal, item.scope)
    ctx = principal.tenant()
    replies: list[IngestReply] = []
    try:
        for item in body.events:
            check_scope(ctx, item.scope)
            payload = dict(item.payload)
            if item.kind == "exp.run.finished" and item.run_id is not None:
                payload["summary"] = await service.summary(ctx, item.run_id, _goal(item.goal))
            got = await service.ingest(
                ctx,
                Event(
                    item.id,
                    item.scope,
                    item.kind,
                    item.source,
                    item.run_id,
                    item.queue_item_id,
                    item.device_id,
                    item.seq,
                    item.err_class,
                    item.fingerprint,
                    payload,
                    item.stderr_ref,
                    created_at=item.at,
                ),
            )
            if got.created:
                from .research_auto import after_ingest

                await after_ingest(request, principal, got.event, got.seen_before, got.last_run)
                if got.event.kind == "exp.run.attention":
                    from .research_queue import ask_back

                    await ask_back(request, ctx, got.event)
            replies.append(
                IngestReply(
                    event=_event(got.event),
                    created=got.created,
                    seen_before=got.seen_before,
                    last_run=got.last_run,
                )
            )
    except _HANDLED as error:
        _fail(error)
    return replies


@router.get("/events", responses=_ERRORS)
async def list_events(
    principal: SdkReader,
    service: Service,
    response: Response,
    run_id: UUID | None = None,
    scope: Annotated[str | None, Query(max_length=1024)] = None,
    kind: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[EventReply]:
    check_scope_owner(principal, scope)
    response.headers["Cache-Control"] = "no-store"
    found = await service.store.events(
        principal.tenant(), run_id=run_id, scope_id=scope, kind=kind, limit=limit, timeline=True
    )
    return [_event(e) for e in found]


@router.get("/runs/{run_id}/summary", responses=_ERRORS)
async def run_summary(
    run_id: UUID,
    principal: SdkReader,
    service: Service,
    metric: Annotated[str | None, Query(max_length=128)] = None,
    direction: Literal["max", "min"] = "max",
) -> dict[str, Any]:
    try:
        return dict(
            await service.summary(
                principal.tenant(), run_id, Goal(metric, direction) if metric else None
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.get("/error-classes", responses=_ERRORS)
async def list_rules(
    principal: SdkReader,
    service: Service,
    scope: Annotated[str, Query(min_length=1, max_length=1024)],
) -> list[RuleReply]:
    check_scope_owner(principal, scope)
    return [
        RuleReply(
            id=r.id,
            scope_id=r.scope_id,
            err_class=r.err_class,
            pattern=r.pattern,
            field=r.field,
            version=r.version,
        )
        for r in await service.store.rules(principal.tenant(), scope)
    ]


@router.post("/error-classes", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def add_rule(body: RuleBody, principal: SdkWriter, service: Service) -> RuleReply:
    check_scope_owner(principal, body.scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, body.scope)
        r = await service.store.save_rule(
            ctx,
            ClassRule(service.new_id(), body.scope, body.err_class, body.pattern, body.field),
            service.now(),
        )
    except _HANDLED as error:
        _fail(error)
    return RuleReply(
        id=r.id,
        scope_id=r.scope_id,
        err_class=r.err_class,
        pattern=r.pattern,
        field=r.field,
        version=r.version,
    )


@router.delete("/error-classes/{rule_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_rule(rule_id: UUID, principal: SdkWriter, service: Service) -> Response:
    try:
        await service.store.delete_rule(principal.tenant(), rule_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)
