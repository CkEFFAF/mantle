"""Browser-owned assignments and review. Duty leases and source copies stay server-side."""

import json
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.auth.throttle import AttemptLimits
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.duties import COACH_DUTIES, DUTIES, PLAN, validate_input
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import DIAGNOSE, DutyConflict, DutyNotFound, DutyTask
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning_content_protocol import MAX_BLOCKS, Chapter, Goal
from mantle.substrate.learning_exam_protocol import Question
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Space,
)
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import MemoryDraft
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import bot_workspace_domains

from ..authentication import BrowserPrincipal, identity_database
from ..learning_duties import LearningDuties

router = APIRouter(
    prefix="/v1/duties",
    tags=["duties"],
    responses={code: {"model": ErrorEnvelope} for code in (401, 403, 404, 409, 422)},
)
_META = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Assignment(_Body):
    bot_id: UUID | None


class Submission(_Body):
    duty: str = Field(min_length=1, max_length=96)
    target_id: UUID
    source_ids: list[UUID] = Field(default_factory=list, max_length=6)
    instruction: str = Field(default="", max_length=500)
    expected_revision: int | None = Field(default=None, strict=True, ge=1)
    block_idx: int | None = Field(default=None, strict=True, ge=0, lt=MAX_BLOCKS)
    bot_id: UUID | None = None


class Feedback(_Body):
    decision: Literal["adopt", "modify", "reject"]
    note: str = Field(default="", max_length=500)


class Redo(_Body):
    note: str = Field(min_length=1, max_length=500, pattern=r"\S")


class SendBack(Redo):
    """An owner's "change this": the words, and who redoes it (default: whoever has the duty)."""

    version: int = Field(strict=True, ge=1)
    writer: UUID | None = None


class Reply(_Body):
    id: UUID
    bot_id: UUID
    duty: str
    status: str
    subject: JsonObject
    draft: JsonObject | None
    feedback: JsonObject | None
    executor: JsonObject | None = None


def _reply(task: DutyTask) -> Reply:
    output = task.output
    if output and task.duty == "learning.questions":
        # Never expose answers via a second read API.
        output = {"status": "draft", "draft_id": output.get("draft_id")}
    return Reply(
        id=task.id,
        bot_id=task.bot_id,
        duty=task.duty,
        status=task.status,
        subject=task.subject,
        draft=output,
        feedback=task.feedback,
        executor=task.executor,
    )


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (DutyNotFound, LearningNotFound):
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None
    except (DutyConflict, LearningConflict):
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Duty or target changed", status_code=409
        ) from None
    except InvalidLearning:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid duty input", status_code=422
        ) from None


type Returnable = Literal["section", "visual", "question"]
type SendTask = Callable[[UnitOfWork], Awaitable[DutyTask]]
RETURNS: dict[Returnable, str] = {
    "section": "learning.rewrite",
    "visual": "learning.visual",
    "question": "learning.questions",
}
"""Who redoes what the owner sends back."""
REDOABLE = frozenset(DUTIES) - COACH_DUTIES - {PLAN}


class Duties:
    def __init__(self, database: Database, clock: Clock, ids: IdSource) -> None:
        self.db, self.clock, self.ids = database, clock, ids
        self.events = PostgresEventLog(database, clock)
        self.bots = PostgresBotStore(database, self.events)
        self.tasks = PostgresDutyStore(database)
        self.learning = LearningDuties(database, clock, ids)

    async def bot(
        self, ctx: TenantContext, duty: str, bot_id: UUID | None, chat: UUID | None = None
    ) -> Bot:
        if duty not in DUTIES:
            raise DutyNotFound
        current = (await self.tasks.assignments(ctx)).get(duty)
        key = bot_id or current
        bot = await self.bots.get(ctx, key) if key else None
        if bot is None:
            raise DutyNotFound
        if chat is not None:
            room = await PostgresConversationStore(self.db, self.events).get(ctx, chat)
            if room is None or room.archived_at or bot.id not in room.bot_ids:
                raise DutyNotFound
        if bot.status != "active" or current not in (None, bot.id):
            raise DutyConflict
        return bot

    async def submit(
        self,
        ctx: TenantContext,
        duty: str,
        target: UUID,
        bot: Bot,
        data: JsonObject,
        *,
        key: UUID | None = None,
    ) -> DutyTask:
        """``key``: the id of the task, for callers that must not make the same one twice."""
        if duty in COACH_DUTIES and "learning" not in await bot_workspace_domains(
            PostgresWorkspaceStore(self.db), ctx, bot
        ):
            raise DutyNotFound
        task = await self._drafted(ctx, duty, target, bot, data)
        if key is not None:
            task = replace(task, id=key)
        if "bot_id" in data:
            # create() locks and verifies the existing assignment. Never restore
            # a binding the user removed between selecting and submitting.
            if data["bot_id"] != str(bot.id):
                raise DutyConflict
        else:
            await self.tasks.assign(ctx, duty, bot.id, task.created_at, only_if_empty=True)
        return await self.tasks.create(ctx, task)

    async def submit_plan(
        self, ctx: TenantContext, space_id: UUID | None, bot: Bot, data: JsonObject, goal: Goal
    ) -> DutyTask:
        new_space = None
        if space_id is None:
            if "previous_id" in data:
                raise InvalidLearning
            space_id = self.ids()
            new_space = Space(space_id, str(data["topic"]), goal)
        task = await self._drafted(ctx, PLAN, space_id, bot, data, new_space=new_space)
        async with self.db.unit_of_work(ctx) as work:
            try:
                await self.tasks.assign(
                    ctx, PLAN, bot.id, task.created_at, only_if_idle=True, work=work
                )
            except DutyConflict:
                raise MantleError(
                    ErrorCode.STATE_CONFLICT,
                    "Another plan is in progress",
                    status_code=409,
                    details={"reason": "plan_in_progress"},
                ) from None
            if new_space is not None:
                await self.learning.library.web.save_space(
                    ctx, new_space, task.created_at, work=work
                )
            return await self.tasks.create(ctx, task, work=work)

    async def _drafted(
        self,
        ctx: TenantContext,
        duty: str,
        target: UUID,
        bot: Bot,
        data: JsonObject,
        *,
        returning: bool = False,
        new_space: Space | None = None,
    ) -> DutyTask:
        spec = DUTIES[duty]
        subject: JsonObject = {spec.subject_key: str(target)}
        snapshot = await self.learning.prepare(
            ctx, duty, subject, data, returning=returning, new_space=new_space
        )
        return DutyTask(
            self.ids(),
            bot.id,
            duty,
            subject,
            snapshot,
            self.clock.now(),
            scope_id=bot.scope_id,
            description=f"{duty} · {target} · {', '.join(spec.tools)}",
        )

    async def review(self, ctx: TenantContext, key: UUID, body: Feedback) -> DutyTask:
        now = self.clock.now()
        async with self.db.unit_of_work(ctx) as work:
            task = await self.tasks.feedback(ctx, key, body.model_dump(mode="json"), now, work=work)
            bot = await self.bots.get(ctx, task.bot_id, work=work)
            if bot is None or task.scope_id != bot.scope_id:
                raise DutyNotFound
            await self._remember(ctx, bot, task, body.decision, body.note, now, work)
        return task

    async def _remember(
        self,
        ctx: TenantContext,
        bot: Bot,
        task: DutyTask,
        decision: str,
        note: str,
        now: datetime,
        work: UnitOfWork | None = None,
    ) -> None:
        """The owner's taste, kept in the bot's own memory for its next work of this kind."""
        memory = MemoryDraft(
            self.ids(),
            bot.scope_id,
            "preference",
            f"{task.duty} · {decision} {note.strip()}".rstrip(),
            authority_bot_id=bot.id,
            trust="untrusted",
            provenance={"source": "duty_feedback", "duty": task.duty, "task_id": str(task.id)},
        )
        await PostgresMemoryStore(self.db, self.events, ids=self.ids).remember(
            ctx, memory, now, work=work
        )

    async def returned(
        self,
        ctx: TenantContext,
        kind: Returnable,
        key: UUID,
        version: int,
        writer: UUID | None,
        words: JsonObject,
    ) -> SendTask:
        """One piece of learning content goes back with the owner's words, to ``writer`` or whoever has the duty.

        Everything is read and checked now; what changes, changes in the caller's transaction.
        A candidate or draft is dropped and redone. What is in use stays until its new version is
        approved, and a section gets suggestions the owner keeps one by one.
        """
        data: JsonObject = dict(words)
        reason = str(words.get("instruction") or "审议院退回修改")

        async def drop(work: UnitOfWork) -> None:
            return None

        if kind == "section":
            section = await self.learning.library.content.get_section(ctx, key)
            if section.revision != version:
                raise LearningConflict(section.revision)
            target = key
        else:
            data["previous_id"] = str(key)
        if kind == "visual":
            visuals = self.learning.visuals
            visual = await visuals.store.get_visual(ctx, key)
            if visual.version != version:
                raise LearningConflict(visual.version)
            target = visual.space_id
            if visual.status == "candidate":

                async def drop(work: UnitOfWork) -> None:
                    await visuals.decide(ctx, key, "reject", reason, version, work=work)

        elif kind == "question":
            exams = self.learning.exams
            question = await exams.store.get_question(ctx, key)
            if question.version != version or question.status == "retired":
                raise LearningConflict(question.version)
            target = (await self.chapter_of(ctx, question)).id
            if question.status == "draft":

                async def drop(work: UnitOfWork) -> None:
                    await exams.set_status(ctx, key, False, version, work=work)

        duty = RETURNS[kind]
        bot = await self.bot(ctx, duty, writer)
        task = await self._drafted(ctx, duty, target, bot, data, returning=True)

        async def send(work: UnitOfWork) -> DutyTask:
            await drop(work)
            await self.tasks.assign(
                ctx, duty, bot.id, task.created_at, only_if_empty=True, work=work
            )
            return await self.tasks.create(ctx, task, work=work)

        return send

    async def again(self, ctx: TenantContext, task_id: UUID) -> SendTask:
        """The same request once more, after the bot failed. Nothing was changed by the first try."""
        failed = await self.tasks.get(ctx, task_id)
        request = failed.input.get("request")
        if failed.status != "failed" or not isinstance(request, dict):
            raise DutyConflict
        assigned = (await self.tasks.assignments(ctx)).get(failed.duty)
        bot = await self.bot(ctx, failed.duty, assigned or failed.bot_id)
        target = UUID(str(next(iter(failed.subject.values()))))
        data: JsonObject = {k: v for k, v in request.items() if k != "bot_id"}
        task = await self._drafted(ctx, failed.duty, target, bot, data, returning=True)

        async def send(work: UnitOfWork) -> DutyTask:
            return await self.tasks.create(ctx, task, work=work)

        return send

    async def chapter_of(self, ctx: TenantContext, question: Question) -> Chapter:
        chapters = await self.learning.library.content.chapters(ctx, question.book_id)
        chapter = next((c for c in chapters if c.idx == question.chapter_idx), None)
        if chapter is None:
            raise InvalidLearning("chapter_idx")
        return chapter

    async def send_back(
        self, ctx: TenantContext, kind: Returnable, key: UUID, body: SendBack
    ) -> DutyTask:
        words: JsonObject = {"instruction": body.note.strip(), "source_ids": []}
        send = await self.returned(ctx, kind, key, body.version, body.writer, words)
        async with self.db.unit_of_work(ctx) as work:
            task = await send(work)
            bot = await self.bots.get(ctx, task.bot_id, work=work)
            if bot is None:
                raise DutyNotFound
            await self._remember(ctx, bot, task, "modify", body.note, self.clock.now(), work)
        return task

    async def redo(self, ctx: TenantContext, key: UUID, note: str) -> DutyTask:
        """Hand a finished draft back with the owner's words; the bot makes the next version."""
        task = await self.tasks.get(ctx, key)
        if task.status != "done" or task.feedback is not None:
            raise DutyConflict
        if task.duty not in REDOABLE:
            raise InvalidLearning("duty")
        draft = (task.output or {}).get("draft_id")
        duty, target, previous = task.duty, UUID(str(next(iter(task.subject.values())))), None
        if duty in ("learning.write", "learning.visual", "learning.questions") and not draft:
            raise DutyConflict
        if duty == "learning.write":
            duty, target = "learning.rewrite", UUID(str(draft))
        elif duty in ("learning.visual", "learning.questions"):
            previous = UUID(str(draft))
        assigned = (await self.tasks.assignments(ctx)).get(duty)
        writer = assigned or task.bot_id
        if previous is None:
            again: JsonObject = {"instruction": note.strip(), "source_ids": []}
            made = await self.submit(ctx, duty, target, await self.bot(ctx, duty, writer), again)
        elif duty == "learning.visual":
            visual = await self.learning.visuals.store.get_visual(ctx, previous)
            body = SendBack(note=note, version=visual.version, writer=writer)
            made = await self.send_back(ctx, "visual", previous, body)
        else:
            question = await self.learning.exams.store.get_question(ctx, previous)
            body = SendBack(note=note, version=question.version, writer=writer)
            made = await self.send_back(ctx, "question", previous, body)
        await self.review(ctx, key, Feedback(decision="modify", note=note.strip()))
        return made


async def services(request: Request) -> Duties:
    return Duties(
        await identity_database(request),
        request.app.state.learning_clock,
        request.app.state.learning_ids,
    )


async def preflight(
    request: Request, ctx: TenantContext, duty: str, bot_id: UUID, chat: UUID | None
) -> Bot:
    with _errors():
        return await (await services(request)).bot(ctx, duty, bot_id, chat)


async def _rewrite_quota(request: Request, api: Duties, ctx: TenantContext, duty: str) -> None:
    if duty == "learning.rewrite":
        limits = AttemptLimits(
            PostgresAuthStore(api.db),
            request.app.state.secrets.token_hmac_key,
            family="learning-rewrite",
            message="Rewrite limit reached",
        )
        await limits.check("user", ctx.user_id.bytes, api.clock.now(), minutes=1, limit=20)


async def check_returns(request: Request, ctx: TenantContext) -> None:
    """Every way of sending learning content back counts towards one limit."""
    await _rewrite_quota(request, await services(request), ctx, "learning.rewrite")


async def submit_learning(
    request: Request, ctx: TenantContext, duty: str, target: UUID, bot: Bot
) -> UUID:
    with _errors():
        api = await services(request)
        await _rewrite_quota(request, api, ctx, duty)
        return (await api.submit(ctx, duty, target, bot, {})).id


async def send_back_learning(
    request: Request,
    ctx: TenantContext,
    kind: Literal["visual", "question"],
    key: UUID,
    body: SendBack,
) -> UUID:
    with _errors():
        api = await services(request)
        await _rewrite_quota(request, api, ctx, "learning.rewrite")
        return (await api.send_back(ctx, kind, key, body)).id


COACH = "study-coach"


async def coach_task(request: Request, ctx: TenantContext, duty: str, target: UUID) -> UUID | None:
    """Hand a learner's answer to the learning coach's duty (0009 LS-3-3, LS-5-8, LS-5-9).

    The assigned bot does it; with no assignment the active learning coach takes the duty.
    Returns None when nobody can (the keyword result then stands), never raising for that.
    """
    api = await services(request)
    try:
        current = (await api.tasks.assignments(ctx)).get(duty)
        bot = await api.bots.get(ctx, current) if current else None
        if current is None:
            domains = PostgresWorkspaceStore(api.db)
            for candidate in await api.bots.list_bots(ctx):
                if (
                    candidate.slug == COACH
                    and candidate.status == "active"
                    and "learning" in await bot_workspace_domains(domains, ctx, candidate)
                ):
                    bot = candidate
                    break
        if bot is None or bot.status != "active":
            return None
        return (await api.submit(ctx, duty, target, bot, {})).id
    except (DutyNotFound, DutyConflict, LearningNotFound, LearningConflict, InvalidLearning):
        return None


@router.get("", openapi_extra=_META)
async def assignments(
    request: Request, response: Response, principal: BrowserPrincipal
) -> dict[str, UUID | None]:
    response.headers["Cache-Control"] = "no-store"
    assigned = await (await services(request)).tasks.assignments(principal.tenant())
    return {name: assigned.get(name) for name in (*DUTIES, DIAGNOSE)}


@router.put("/assignments/{duty}", openapi_extra=_META)
async def assign(
    duty: str, body: Assignment, request: Request, principal: BrowserPrincipal
) -> Assignment:
    api = await services(request)
    ctx = principal.tenant()
    with _errors():
        if duty not in DUTIES and duty != DIAGNOSE:
            raise DutyNotFound
        if body.bot_id is not None:
            bot = await api.bots.get(ctx, body.bot_id)
            if bot is None:
                raise DutyNotFound
            if bot.status != "active":
                raise DutyConflict
        await api.tasks.assign(ctx, duty, body.bot_id, api.clock.now())
    return body


@router.post(
    "/tasks", status_code=201, openapi_extra=_META, responses={429: {"model": ErrorEnvelope}}
)
async def submit(body: Submission, request: Request, principal: BrowserPrincipal) -> Reply:
    api = await services(request)
    ctx = principal.tenant()
    with _errors():
        if body.model_fields_set.intersection({"expected_revision", "block_idx", "bot_id"}):
            data: JsonObject = body.model_dump(
                mode="json", exclude_unset=True, exclude={"duty", "target_id"}
            )
            validate_input(body.duty, {"section_id": str(body.target_id)}, data)
        else:
            data = {
                "instruction": body.instruction,
                "source_ids": [str(i) for i in body.source_ids],
            }
        bot = await api.bot(ctx, body.duty, body.bot_id)
        await _rewrite_quota(request, api, ctx, body.duty)
        return _reply(await api.submit(ctx, body.duty, body.target_id, bot, data))


@router.get("/tasks/{task_id}", openapi_extra=_META)
async def detail(
    task_id: UUID, request: Request, response: Response, principal: BrowserPrincipal
) -> Reply:
    response.headers["Cache-Control"] = "no-store"
    with _errors():
        return _reply(await (await services(request)).tasks.get(principal.tenant(), task_id))


@router.post("/tasks/{task_id}/feedback", openapi_extra=_META)
async def feedback(
    task_id: UUID, body: Feedback, request: Request, principal: BrowserPrincipal
) -> Reply:
    with _errors():
        return _reply(await (await services(request)).review(principal.tenant(), task_id, body))


@router.post(
    "/tasks/{task_id}/redo",
    status_code=201,
    openapi_extra=_META,
    responses={429: {"model": ErrorEnvelope}},
)
async def redo(task_id: UUID, body: Redo, request: Request, principal: BrowserPrincipal) -> Reply:
    """Send a finished draft back: the words are kept as feedback and a new task makes the change."""
    api, ctx = await services(request), principal.tenant()
    with _errors():
        await _rewrite_quota(request, api, ctx, "learning.rewrite")
        return _reply(await api.redo(ctx, task_id, body.note))


@router.get("/tasks/{task_id}/reference", openapi_extra=_META)
async def reference(
    task_id: UUID, request: Request, response: Response, principal: BrowserPrincipal
) -> dict[str, str]:
    """Prepare an unsent quotation for the same bot. No room, message or run is created."""
    response.headers["Cache-Control"] = "no-store"
    with _errors():
        task = await (await services(request)).tasks.get(principal.tenant(), task_id)
        if task.status != "done":
            raise DutyConflict
        quote = json.dumps(
            {"target": task.subject, "draft": _reply(task).draft}, ensure_ascii=False
        )
        return {"bot_id": str(task.bot_id), "text": f"引用 {task.duty} · {task.id}\n{quote[:3600]}"}
