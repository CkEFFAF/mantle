"""Automatic handling, firings and stop requests over HTTP (m32 §4.15.5; R-17).

Rules are edited in the browser (they decide whether stopping a run needs approval); the SDK and
queue worker read firings and fetch approved stop signals. Approving a stop is a browser action.
"""

from datetime import datetime, timedelta
from typing import Annotated, Any, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.research.archive import Archive
from mantle.research.auto import TEMPLATES, Context, Engine
from mantle.research.duties import Experimenter
from mantle.research.findings import Findings
from mantle.research.queue import Queues
from mantle.research.runs import Runs
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_auto import PostgresAutoStore
from mantle.substrate.research_auto_protocol import (
    AutoConflict,
    AutoNotFound,
    AutoRule,
    Firing,
    InvalidAuto,
    StopRequest,
)
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_protocol import InvalidResearch, check_scope
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_runs import PostgresRunInfoStore

from ..authentication import BrowserPrincipal, identity_database, require_grant
from .research import check_scope_owner

router = APIRouter(prefix="/v1/research", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Forbidden"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The item changed"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_WRITE = {"x-mantle-idempotent": False}
SdkReader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]
SdkWriter = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RuleReply(_Body):
    id: UUID
    scope_id: str
    name: str
    template: str | None
    trigger: dict[str, Any]
    actions: list[dict[str, Any]]
    cooldown_s: int
    max_per_day: int
    enabled: bool
    version: int


class RuleBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    name: str = Field(min_length=1, max_length=80)
    trigger: dict[str, Any]
    actions: list[dict[str, Any]] = Field(min_length=1, max_length=8)
    cooldown_s: int = Field(default=0, ge=0, le=7 * 86400)
    max_per_day: int = Field(default=50, ge=1, le=1000)
    enabled: bool = True


class RulePatch(_Body):
    version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    trigger: dict[str, Any] | None = None
    actions: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=8)
    cooldown_s: int | None = Field(default=None, ge=0, le=7 * 86400)
    max_per_day: int | None = Field(default=None, ge=1, le=1000)
    enabled: bool | None = None


class FiringReply(_Body):
    id: UUID
    rule_id: UUID
    event_id: UUID
    outcome: str
    actions: list[dict[str, Any]]
    run_id: UUID | None
    created_at: datetime | None


class NoticeReply(_Body):
    scope_id: str
    firing_id: UUID
    rule_id: UUID
    at: datetime
    run_id: UUID | None
    text: str


class StopReply(_Body):
    id: UUID
    scope_id: str
    run_id: UUID | None
    queue_item_id: UUID | None
    reason: str
    requested_by: dict[str, Any]
    state: str
    version: int
    created_at: datetime | None


class StopBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    reason: str = Field(min_length=1, max_length=1000)
    queue_item_id: UUID | None = None


class DecideBody(_Body):
    version: int = Field(ge=1)
    approve: bool


class DeliveredBody(_Body):
    version: int = Field(ge=1)


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, AutoConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The item changed",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidAuto | InvalidResearch):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (AutoNotFound, AutoConflict, InvalidAuto, InvalidResearch, LookupError)


def build_engine(database: Any, clock: Clock, ids: IdSource) -> Engine:
    log = PostgresEventLog(database, clock)
    archive_store = PostgresResearchStore(database, log)
    runs = Runs(PostgresRunInfoStore(database, log), archive_store, clock.now)
    queues = Queues(PostgresQueueStore(database, log), archive_store, ids, clock.now)
    findings = Findings(
        PostgresFindingStore(database, log),
        Archive(archive_store, ids, clock.now),
        runs.store,
        PostgresExperimentStore(database),
        ids,
        clock.now,
    )
    experimenter = Experimenter(
        PostgresDutyStore(database), PostgresBotStore(database, log), clock, ids
    )
    return Engine(
        PostgresAutoStore(database, log),
        queues,
        runs,
        findings,
        ids,
        clock.now,
        escalate=experimenter.enqueue,
        rule_actor=lambda rule: research_actor(clock, "rule", rule),
    )


async def engine(request: Request) -> Engine:
    return build_engine(
        await identity_database(request),
        request.app.state.research_clock,
        request.app.state.research_ids,
    )


Service = Annotated[Engine, Depends(engine)]


def _rule(r: AutoRule) -> RuleReply:
    return RuleReply(
        id=r.id,
        scope_id=r.scope_id,
        name=r.name,
        template=r.template,
        trigger=dict(r.trigger),
        actions=[dict(a) for a in r.actions],
        cooldown_s=r.cooldown_s,
        max_per_day=r.max_per_day,
        enabled=r.enabled,
        version=r.version,
    )


def _firing(f: Firing) -> FiringReply:
    return FiringReply(
        id=f.id,
        rule_id=f.rule_id,
        event_id=f.event_id,
        outcome=f.outcome,
        actions=[dict(a) for a in f.actions],
        run_id=f.run_id,
        created_at=f.created_at,
    )


def _stop(s: StopRequest) -> StopReply:
    return StopReply(
        id=s.id,
        scope_id=s.scope_id,
        run_id=s.run_id,
        queue_item_id=s.queue_item_id,
        reason=s.reason,
        requested_by=dict(s.requested_by),
        state=s.state,
        version=s.version,
        created_at=s.created_at,
    )


Scope = Annotated[str, Query(min_length=1, max_length=1024)]


@router.get("/auto/templates", responses=_ERRORS)
async def templates(principal: SdkReader) -> dict[str, Any]:
    return {
        k: {
            "name": v["name"],
            "trigger": v["trigger"],
            "actions": v["actions"],
            "default": bool(v.get("default")),
        }
        for k, v in TEMPLATES.items()
    }


@router.get("/auto/rules", responses=_ERRORS)
async def list_rules(principal: SdkReader, service: Service, scope: Scope) -> list[RuleReply]:
    check_scope_owner(principal, scope)
    return [_rule(r) for r in await service.store.rules(principal.tenant(), scope)]


@router.post("/auto/rules/defaults", openapi_extra=_WRITE, responses=_ERRORS)
async def install_defaults(
    principal: BrowserPrincipal, service: Service, scope: Scope
) -> list[RuleReply]:
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, scope)
        await service.install_defaults(ctx, scope)
    except _HANDLED as error:
        _fail(error)
    return [_rule(r) for r in await service.store.rules(ctx, scope)]


@router.post("/auto/rules", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def add_rule(body: RuleBody, principal: BrowserPrincipal, service: Service) -> RuleReply:
    check_scope_owner(principal, body.scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, body.scope)
        rule = AutoRule(
            service.new_id(),
            body.scope,
            body.name,
            body.trigger,
            tuple(body.actions),
            None,
            body.cooldown_s,
            body.max_per_day,
            body.enabled,
        )
        return _rule(await service.store.save_rule(ctx, rule, service.now()))
    except _HANDLED as error:
        _fail(error)


@router.patch("/auto/rules/{rule_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_rule(
    rule_id: UUID, body: RulePatch, principal: BrowserPrincipal, service: Service, scope: Scope
) -> RuleReply:
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    try:
        found = next((r for r in await service.store.rules(ctx, scope) if r.id == rule_id), None)
        if found is None:
            raise AutoNotFound
        from dataclasses import replace

        changes = body.model_dump(exclude_unset=True, exclude={"version"})
        if "actions" in changes:
            changes["actions"] = tuple(changes["actions"])
        return _rule(
            await service.store.save_rule(
                ctx, replace(found, **changes), service.now(), expected=body.version
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.delete("/auto/rules/{rule_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_rule(
    rule_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    version: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
) -> Response:
    try:
        await service.store.delete_rule(principal.tenant(), rule_id, expected=version)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.post("/auto/rules/{rule_id}/dry-run", openapi_extra=_WRITE, responses=_ERRORS)
async def dry_run(
    request: Request,
    rule_id: UUID,
    principal: SdkReader,
    service: Service,
    scope: Scope,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[dict[str, Any]]:
    """Replay recent events through one rule; nothing is executed or recorded."""
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    rule = next((r for r in await service.store.rules(ctx, scope) if r.id == rule_id), None)
    if rule is None:
        _fail(AutoNotFound())
    events = await PostgresEventStore(await identity_database(request)).events(
        ctx, scope_id=scope, limit=limit
    )
    return await service.dry_run(ctx, rule, list(reversed(events)))


@router.get("/auto/firings", responses=_ERRORS)
async def firings(
    principal: SdkReader,
    service: Service,
    run_id: UUID | None = None,
    rule_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[FiringReply]:
    return [
        _firing(f)
        for f in await service.store.firings(
            principal.tenant(), rule_id=rule_id, run_id=run_id, limit=limit
        )
    ]


@router.get("/auto/diagnoses", responses=_ERRORS)
async def diagnoses(
    request: Request, principal: SdkReader, scope: Scope, run_id: UUID | None = None
) -> list[dict[str, Any]]:
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, scope)
        tasks = await PostgresDutyStore(await identity_database(request)).diagnoses(
            ctx, scope, run_id
        )
    except _HANDLED as error:
        _fail(error)
    return [
        {
            "task_id": str(t.id),
            "event_id": t.subject["event_id"],
            "run_id": t.subject["run_id"],
            "status": t.status,
            "draft": t.output,
        }
        for t in tasks
    ]


@router.get("/auto/notifications", responses=_ERRORS)
async def notifications(
    principal: SdkReader,
    service: Service,
    response: Response,
    days: Annotated[int, Query(ge=1, le=30)] = 1,
    scope: Annotated[str | None, Query(min_length=1, max_length=1024)] = None,
) -> list[NoticeReply]:
    """Recent successful notifications, optionally limited to one research project."""
    check_scope_owner(principal, scope)
    ctx = principal.tenant()
    if scope is not None:
        try:
            check_scope(ctx, scope)
        except InvalidResearch as error:
            _fail(error)
    response.headers["Cache-Control"] = "private, no-store"
    since = service.now() - timedelta(days=days)
    rows = await service.store.notices(ctx, scope_id=scope, since=since, limit=1000)
    replies = []
    for row in rows:
        if scope is None:
            # Legacy unscoped reads must also exclude malformed project identifiers.
            try:
                check_scope(ctx, row.scope_id)
            except InvalidResearch:
                continue
        replies.append(
            NoticeReply(
                scope_id=row.scope_id,
                firing_id=row.firing_id,
                rule_id=row.rule_id,
                at=row.at,
                run_id=row.run_id,
                text="可以登记为基线候选" if row.baseline else "科研规则触发了通知",
            )
        )
    return replies


@router.get("/stops", responses=_ERRORS)
async def list_stops(
    principal: SdkReader,
    service: Service,
    scope: Annotated[str | None, Query(max_length=1024)] = None,
) -> list[StopReply]:
    check_scope_owner(principal, scope)
    return [
        _stop(s)
        for s in await service.store.stops(
            principal.tenant(),
            scope_id=scope,
            states=("requested", "approved", "delivered", "rejected"),
        )
    ]


@router.post("/runs/{run_id}/stop", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def stop_run(
    run_id: UUID, body: StopBody, principal: BrowserPrincipal, service: Service
) -> StopReply:
    """A person asking to stop a run: approved at once and delivered by the queue worker."""
    check_scope_owner(principal, body.scope)
    ctx = principal.tenant()
    try:
        check_scope(ctx, body.scope)
        return _stop(
            await service.request_user_stop(
                ctx, body.scope, run_id, body.queue_item_id, body.reason
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.post("/stops/{stop_id}/decision", openapi_extra=_WRITE, responses=_ERRORS)
async def decide_stop(
    stop_id: UUID, body: DecideBody, principal: BrowserPrincipal, service: Service
) -> StopReply:
    try:
        return _stop(
            await service.store.set_stop(
                principal.tenant(),
                stop_id,
                "approved" if body.approve else "rejected",
                body.version,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.get("/queue/devices/{device_id}/signals", responses=_ERRORS)
async def signals(device_id: UUID, principal: SdkWriter, service: Service) -> list[StopReply]:
    """Approved stops for queue items running on this device (the worker sends SIGTERM)."""
    return [_stop(stop) for stop in await service.signals(principal.tenant(), device_id)]


@router.post("/stops/{stop_id}/delivered", openapi_extra=_WRITE, responses=_ERRORS)
async def delivered(
    stop_id: UUID, body: DeliveredBody, principal: SdkWriter, service: Service
) -> StopReply:
    try:
        return _stop(
            await service.store.set_stop(principal.tenant(), stop_id, "delivered", body.version)
        )
    except _HANDLED as error:
        _fail(error)


async def after_ingest(
    request: Request, principal: Principal, event: Any, seen: int, last_run: UUID | None
) -> None:
    """Run the automatic rules for a newly stored event; failures never break ingestion."""
    try:
        eng = build_engine(
            await identity_database(request),
            request.app.state.research_clock,
            request.app.state.research_ids,
        )
        await eng.handle(principal.tenant(), Context(event, seen, last_run))
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger("mantle.research.auto").warning("Automatic handling failed for an event")
