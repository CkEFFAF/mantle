"""Recurring exam plans over HTTP (m31 §4.12.4; L-11)."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from mantle.core.protocol import Clock, IdSource
from mantle.learning.exam_plans import ExamPlans
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning_exam_plans import PostgresExamPlanStore
from mantle.substrate.learning_exam_plans_protocol import ExamPlan, PlanKind

from ..authentication import BrowserPrincipal, identity_database
from .learning_exams import (
    _ERRORS,
    _HANDLED,
    _READ,
    _WRITE,
    SessionReply,
    _Body,
    _fail,
    _session,
    build_exams,
)

router = APIRouter(prefix="/v1/learning/exam/plans", tags=["learning"])


class PlanReply(_Body):
    id: UUID
    kind: PlanKind
    enabled: bool
    at_time: str
    time_zone: str
    minutes: int
    weekday: int | None
    book_id: UUID | None
    target_date: date | None
    next_due_at: datetime | None
    due_at: datetime | None
    due_count: int
    version: int


class PlanBody(_Body):
    enabled: bool = Field(strict=True)
    at_time: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$", max_length=5)
    time_zone: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_+/-]+$")
    minutes: Literal[5, 10, 20] = 10
    weekday: int | None = Field(default=None, ge=0, le=6, strict=True)
    book_id: UUID | None = None
    target_date: date | None = None
    version: int | None = Field(default=None, ge=1, le=2147483647, strict=True)


def build_plans(database: Database, clock: Clock, ids: IdSource) -> ExamPlans:
    store = PostgresExamPlanStore(database, PostgresEventLog(database, clock))
    return ExamPlans(store, build_exams(database, clock, ids), ids, clock.now)


async def plans(request: Request, response: Response) -> ExamPlans:
    response.headers["Cache-Control"] = "no-store"
    clock: Clock = request.app.state.learning_clock
    return build_plans(await identity_database(request), clock, request.app.state.learning_ids)


Service = Annotated[ExamPlans, Depends(plans)]


def _reply(plan: ExamPlan) -> PlanReply:
    return PlanReply.model_validate(plan, from_attributes=True)


@router.get("", openapi_extra=_READ, responses=_ERRORS)
async def list_plans(principal: BrowserPrincipal, service: Service) -> list[PlanReply]:
    return [_reply(plan) for plan in await service.store.list_plans(principal.tenant())]


@router.put("/{kind}", openapi_extra=_WRITE, responses=_ERRORS)
async def save_plan(
    kind: PlanKind, body: PlanBody, principal: BrowserPrincipal, service: Service
) -> PlanReply:
    try:
        return _reply(
            await service.save(
                principal.tenant(),
                kind,
                enabled=body.enabled,
                at_time=body.at_time,
                time_zone=body.time_zone,
                minutes=body.minutes,
                weekday=body.weekday,
                book_id=body.book_id,
                target_date=body.target_date,
                expected=body.version,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.post("/{plan_id}/start", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def start_plan(plan_id: UUID, principal: BrowserPrincipal, service: Service) -> SessionReply:
    ctx = principal.tenant()
    try:
        made = await service.start(ctx, plan_id)
        questions = [await service.exams.store.get_question(ctx, q) for q in made.question_ids]
    except _HANDLED as error:
        _fail(error)
    return _session(made, questions, now=service.exams.now())
