"""Learning plans led by a bot: ask for one, read it, use it (0020)."""

from contextlib import suppress
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field

from mantle.auth.throttle import AttemptLimits
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.duties import PLAN
from mantle.learning.plans import MAX_CHAPTERS, MAX_SOURCES, Plans
from mantle.learning.workshop import OPEN
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.duties_protocol import DutyConflict, DutyTask
from mantle.substrate.learning_content_protocol import Depth, Goal
from mantle.substrate.learning_protocol import LearningNotFound, SpaceInUse

from ..authentication import BrowserPrincipal
from ..duty_acp import WEB_FEATURE
from .duties import Duties, Feedback, _errors, preflight, services, submit_learning
from .learning import _ERRORS, _READ, _WRITE, _Body
from .learning_content import BookDetail, _book, _chapter

router = APIRouter(prefix="/v1/learning/plans", tags=["learning"])


class PlanBody(_Body):
    space_id: UUID
    bot_id: UUID
    topic: str = Field(min_length=1, max_length=80, pattern=r"\S")
    goal: Goal = "hobby"
    depth: Depth = "system"
    instruction: str = Field(default="", max_length=500)
    previous_id: UUID | None = None
    """The plan to change, with ``instruction`` saying how."""


class PlanReply(_Body):
    id: UUID
    space_id: UUID
    bot_id: UUID
    status: str
    topic: str
    goal: Goal
    depth: Depth
    web: bool
    instruction: str
    plan: JsonObject | None
    decision: str | None
    """What the owner did with it: ``adopt``, ``modify`` or ``reject``."""
    created_at: datetime


class PlanLine(_Body):
    """A plan the owner has not settled, without its contents."""

    id: UUID
    space_id: UUID
    bot_id: UUID
    status: str
    topic: str
    web: bool
    created_at: datetime


class ApplyBody(_Body):
    drop_sources: list[Annotated[str, Field(max_length=16)]] = Field(
        default_factory=list, max_length=MAX_SOURCES
    )
    drop_chapters: list[Annotated[int, Field(ge=0, lt=MAX_CHAPTERS)]] = Field(
        default_factory=list, max_length=MAX_CHAPTERS
    )
    writer: UUID | None = None
    """Who writes the chapters. Without one the approved outline waits."""


def _reply(task: DutyTask) -> PlanReply:
    asked = task.input.get("request")
    request = asked if isinstance(asked, dict) else {}
    decision = (task.feedback or {}).get("decision")
    return PlanReply.model_validate(
        {
            "id": task.id,
            "space_id": UUID(str(task.subject["space_id"])),
            "bot_id": task.bot_id,
            "status": task.status,
            "topic": request.get("topic", ""),
            "goal": request.get("goal", "hobby"),
            "depth": request.get("depth", "system"),
            "web": request.get("web") is True,
            "instruction": request.get("instruction", ""),
            "plan": task.output,
            "decision": decision,
            "created_at": task.created_at,
        }
    )


async def _plan(api: Duties, ctx: TenantContext, key: UUID) -> DutyTask:
    task = await api.tasks.get(ctx, key)
    if task.duty != PLAN:
        raise LearningNotFound
    return task


@router.post(
    "",
    status_code=201,
    openapi_extra=_WRITE,
    responses={**_ERRORS, 429: {"model": ErrorEnvelope, "description": "Plan limit reached"}},
)
async def ask_for_plan(body: PlanBody, request: Request, principal: BrowserPrincipal) -> PlanReply:
    ctx = principal.tenant()
    api = await services(request)
    with _errors():
        bot = await api.bots.get(ctx, body.bot_id)
        if bot is None:
            raise LearningNotFound
        if bot.status != "active":
            raise DutyConflict
        web = bot.runtime.get("kind") == "acp"
        if web:
            links = getattr(request.app.state, "device_links", None)
            device = UUID(str(bot.runtime.get("device_id")))
            features = links.online(ctx.user_id, device) if links is not None else None
            if features is not None and WEB_FEATURE not in features:
                raise MantleError(
                    ErrorCode.STATE_CONFLICT,
                    "Update the Mantle client on this device first",
                    status_code=409,
                    details={"reason": "client_outdated"},
                )
        await AttemptLimits(
            PostgresAuthStore(api.db),
            request.app.state.secrets.token_hmac_key,
            family="learning-plan",
            message="Plan limit reached",
        ).check("user", ctx.user_id.bytes, api.clock.now(), minutes=60, limit=20)
        data: JsonObject = {
            "topic": body.topic.strip(),
            "goal": body.goal,
            "depth": body.depth,
            "instruction": body.instruction.strip(),
            "web": web,
        }
        if body.previous_id is not None:
            data["previous_id"] = str(body.previous_id)
        # Refuse a wrong space or an unfinished plan before the duty changes hands.
        await api.learning.prepare(ctx, PLAN, {"space_id": str(body.space_id)}, data)
        if (await api.tasks.assignments(ctx)).get(PLAN) != bot.id:
            await api.tasks.assign(ctx, PLAN, bot.id, api.clock.now())
        task = await api.submit(ctx, PLAN, body.space_id, bot, data)
        if body.previous_id is not None:
            previous = await _plan(api, ctx, body.previous_id)
            if previous.feedback is None:
                note = body.instruction.strip()
                await api.review(ctx, previous.id, Feedback(decision="modify", note=note))
    return _reply(task)


@router.get("", openapi_extra=_READ, responses=_ERRORS)
async def latest_plan(
    space_id: Annotated[UUID, Query()],
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
) -> PlanReply | None:
    """The newest plan asked for in this space, so its window can be opened again."""
    response.headers["Cache-Control"] = "no-store"
    api = await services(request)
    task = await api.tasks.latest(principal.tenant(), PLAN, {"space_id": str(space_id)})
    return None if task is None else _reply(task)


@router.get("/open", openapi_extra=_READ, responses=_ERRORS)
async def open_plans(
    request: Request, response: Response, principal: BrowserPrincipal
) -> list[PlanLine]:
    """Plans being made, waiting for the owner's decision, or failed and not tried again."""
    response.headers["Cache-Control"] = "no-store"
    api = await services(request)
    found: list[PlanLine] = []
    there = {space.id for space in await api.learning.library.web.spaces(principal.tenant())}
    spaces: set[UUID] = set()
    for task in await api.tasks.recent(principal.tenant(), PLAN):
        plan = _reply(task)
        if plan.space_id not in there:
            continue  # Its space was deleted, so there is nowhere left to use it.
        newer = plan.space_id in spaces
        spaces.add(plan.space_id)
        if (
            task.status in OPEN
            or (task.status == "done" and plan.decision is None)
            or (task.status == "failed" and not newer)
        ):
            found.append(
                PlanLine.model_validate(plan.model_dump(include=set(PlanLine.model_fields)))
            )
    return found


@router.delete("/{task_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def drop_plan(task_id: UUID, request: Request, principal: BrowserPrincipal) -> Response:
    """Stop a plan that is being made, or put away one that is not wanted. Safe to repeat.

    A space that was opened for this plan and never got anything goes with it.
    """
    ctx = principal.tenant()
    api = await services(request)
    with _errors():
        plan = _reply(await _plan(api, ctx, task_id))
        await api.tasks.dismiss(ctx, task_id, api.clock.now())
        web = api.learning.library.web
        latest = await api.tasks.latest(ctx, PLAN, {"space_id": str(plan.space_id)})
        if latest is not None and latest.id == task_id:
            for space in await web.spaces(ctx):
                if space.id == plan.space_id and space.title == plan.topic:
                    with suppress(SpaceInUse, LearningNotFound):
                        await web.delete_space(ctx, space.id, only_empty=True)
    return Response(status_code=204)


@router.get("/{task_id}", openapi_extra=_READ, responses=_ERRORS)
async def read_plan(
    task_id: UUID, request: Request, response: Response, principal: BrowserPrincipal
) -> PlanReply:
    response.headers["Cache-Control"] = "no-store"
    with _errors():
        return _reply(await _plan(await services(request), principal.tenant(), task_id))


@router.post("/{task_id}/apply", openapi_extra=_WRITE, responses=_ERRORS)
async def apply_plan(
    task_id: UUID, body: ApplyBody, request: Request, principal: BrowserPrincipal
) -> BookDetail:
    ctx = principal.tenant()
    api = await services(request)
    writer = (
        await preflight(request, ctx, "learning.write", body.writer, None) if body.writer else None
    )
    with _errors():
        task = await _plan(api, ctx, task_id)
        decision = (task.feedback or {}).get("decision")
        if task.status != "done" or decision not in (None, "adopt"):
            raise DutyConflict
        asked = _reply(task)
        library = api.learning.library
        plans = Plans(library.web, library.content, api.ids, api.clock.now)
        book, chapters = await plans.apply(
            ctx,
            task.id,
            task.output,
            goal=asked.goal,
            depth=asked.depth,
            drop_sources=frozenset(body.drop_sources),
            drop_chapters=frozenset(body.drop_chapters),
        )
        first = decision is None
        if first:
            try:
                await api.review(ctx, task.id, Feedback(decision="adopt"))
            except DutyConflict:
                first = False  # The same request arrived twice; the other one starts the writing.
    if first and writer is not None:
        for chapter in chapters:
            if chapter.status == "queued":
                await submit_learning(request, ctx, "learning.write", chapter.id, writer)
    return BookDetail(book=_book(book), chapters=[_chapter(c) for c in chapters])
