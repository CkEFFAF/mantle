"""Dispatch private duty jobs separately from low-latency chat routing."""

import asyncio
import logging
from collections.abc import Coroutine
from contextlib import suppress
from dataclasses import asdict
from datetime import timedelta
from typing import Any, cast
from uuid import UUID

from fastapi import FastAPI

from mantle.auth.principal import background_principal
from mantle.core.permissions import ResearchAction
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.duties import COACH_DUTIES, DUTIES, validate_output
from mantle.learning.visual_checker import InvalidVisual, check_frames, worth_a_round
from mantle.learning.visuals import check_visual
from mantle.ops.jobs import Worker
from mantle.research import duties as diagnostic
from mantle.research import reminders
from mantle.runtime.duties import DutyRunner, Plan, Unfit
from mantle.runtime.followups import topic_at
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import MessageDraft
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import (
    DIAGNOSE,
    DUTY_RUN,
    DutyConflict,
    DutyNotFound,
    DutyStore,
    DutyTask,
    check_project,
    diagnosis_request,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job, JobDraft
from mantle.substrate.learning_exam_plans_protocol import EXAM_DUE
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.reminders_protocol import (
    REMIND,
    REMINDER_TOKENS,
    REMINDER_WAKE,
    Reminder,
    wake_text,
)
from mantle.substrate.research_audit import research_actor
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import CONTINUES, TaskDraft, TaskNotFound
from mantle.substrate.workspaces import PostgresWorkspaceStore

from .learning_duties import LearningDuties
from .learning_pipeline import Pipeline
from .model_router import RouterCaller, process_router
from .routes.duties import Duties
from .routes.learning_exam_plans import build_plans
from .skills import duty_guidance

_log = logging.getLogger(__name__)
STOP_CHECK_S = 3.0
"""How soon running work notices that the owner stopped it."""
WEB_SECONDS = 1200
"""Searching, reading several pages and planning takes an agent longer than one draft."""


def _seconds(task: DutyTask) -> int:
    if task.duty == "learning.interview":
        return 120
    searches = task.input.get("web") is True or (task.duty in DUTIES and DUTIES[task.duty].web)
    return WEB_SECONDS if searches else 600


async def inspect_visual(draft: JsonObject) -> tuple[JsonObject, ...]:
    """Draw every step of a diagram and say what is wrong with it. A bot without tools of its own
    learns only this way what a draft looks like (0012 §5)."""
    spec, about = cast(JsonObject, draft["spec"]), cast(JsonObject, draft["explanation"])
    try:
        return tuple(worth_a_round(await check_frames(*check_visual(spec, about))))
    except InvalidVisual as error:
        raise Unfit(
            {
                "issues": [cast(JsonObject, asdict(issue)) for issue in error.issues[:12]],
                "ids": list(error.ids),
            }
        ) from None


async def _unless_stopped[T](
    store: DutyStore, ctx: TenantContext, task_id: UUID, work: Coroutine[Any, Any, T]
) -> T:
    """Run ``work`` until the owner stops the task. An agent on a device is then stopped as well."""
    running = asyncio.ensure_future(work)
    try:
        while not (await asyncio.wait({running}, timeout=STOP_CHECK_S))[0]:
            try:
                stopped = (await store.get(ctx, task_id)).status == "cancelled"
            except DutyNotFound:
                stopped = True
            except Exception:  # noqa: BLE001 - one failed look must not end long work.
                _log.warning("Could not see whether a duty was stopped")
                continue
            if stopped:
                raise DutyConflict
        return running.result()
    finally:
        if not running.done():
            running.cancel()
            await asyncio.wait({running})


def duty_worker(app: FastAPI, database: Database) -> Worker:
    clock: Clock = app.state.supervision_clock
    ids: IdSource = app.state.supervision_ids
    events = PostgresEventLog(database, clock)
    jobs = PostgresJobQueue(database, kinds=(DUTY_RUN, REMINDER_WAKE, EXAM_DUE))
    store = PostgresDutyStore(database, events)
    worker = Worker(jobs, clock, execution_seconds=WEB_SECONDS + 30)

    async def device(ctx: TenantContext, bot: Bot, task: DutyTask, prompt: str) -> JsonObject:
        from .duty_acp import run_acp

        return await run_acp(app, database, clock, ctx, bot, task, prompt)

    conversations = PostgresConversationStore(database, events)
    tasks = PostgresTaskStore(database, events)
    reminder_bots = PostgresBotStore(database, events)
    pipeline = Pipeline(Duties(database, clock, ids))

    @worker.job_handler(EXAM_DUE)
    async def exam_due(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("An exam plan requires an owner")
        ctx = background_principal(job.owner_id).tenant()
        with suppress(LearningNotFound):  # The plan or its book was removed meanwhile.
            await build_plans(database, clock, ids).fire(
                ctx,
                UUID(job.payload["plan"]),
                int(job.payload["version"]),
                int(job.payload["at"]),
            )

    @worker.job_handler(REMINDER_WAKE)
    async def wake(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Reminder requires an owner")
        ctx = background_principal(job.owner_id).tenant()

        async def deliver(row: Reminder, work: UnitOfWork | None) -> bool:
            # m32 §0.4: wake the bot in the chat the reminder came from, as a normal task with
            # its usual tools, so it can continue (and set the next reminder).
            if row.conversation_id is None or row.task_id is None:
                return False
            now = clock.now()
            bot = await reminder_bots.get(ctx, row.bot_id, work=work)
            if (
                bot is None
                or evaluate(
                    bot,
                    ActionRequest(
                        bot.id,
                        None,
                        "record.write",
                        row.scope_id,
                        action=ResearchAction.ARCHIVE_WRITE,
                    ),
                    now,
                ).result
                == "deny"
            ):
                return False
            chat = await conversations.get(ctx, row.conversation_id, work=work)
            if (
                chat is None
                or chat.archived_at is not None
                or chat.scope_id != row.scope_id
                or row.bot_id not in chat.bot_ids
            ):
                return False
            message, brief = wake_text(row)
            topic = await topic_at(tasks, ctx, row.bot_id, chat.id, row.created_at)
            message_id = ids()
            try:
                # The task first: if the bot cannot take it, nothing has been written yet.
                await tasks.create(
                    ctx,
                    TaskDraft(
                        row.task_id,
                        row.bot_id,
                        "科研自提醒",
                        {
                            "kind": "user",
                            "id": str(ctx.user_id),
                            "message_id": str(message_id),
                            "source": "research.reminder",
                            "trust": "internal",
                            **({} if topic is None else {CONTINUES: str(topic.id)}),
                        },
                        brief[:20000],
                        scope_id=chat.scope_id,
                        conversation_id=chat.id,
                    ),
                    now,
                    work=work,
                )
            except TaskNotFound:
                return False
            await conversations.post(
                ctx,
                MessageDraft(
                    message_id,
                    chat.id,
                    "user",
                    ctx.user_id,
                    "user",
                    [{"type": "text", "text": message}],
                    message,
                    trust="internal",
                ),
                now,
                work=work,
            )
            await conversations.assign_task(ctx, message_id, row.task_id, work=work)
            return True

        try:
            with research_actor(clock, "system"):
                await PostgresReminderStore(database, events).wake(
                    ctx, UUID(job.payload["reminder_id"]), ids(), clock.now(), deliver
                )
        except DutyNotFound:
            # The owner, Bot or project was removed while this job was scheduled.
            return
        signal = getattr(app.state, "supervision_run_wake", None)
        if signal is not None:
            signal.set()

    @worker.job_handler(DUTY_RUN)
    async def run(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Duty requires an owner")
        ctx = background_principal(job.owner_id).tenant()
        task_id = UUID(job.payload["task_id"])

        async def interview_fallback(task: DutyTask) -> None:
            if task.duty != "learning.interview":
                return
            target, turn, text = (
                task.subject.get("interview_id"),
                task.input.get("turn"),
                task.input.get("text"),
            )
            if (
                not isinstance(target, str)
                or not isinstance(turn, int)
                or not isinstance(text, str)
            ):
                return
            try:
                await LearningDuties(database, clock, ids).exams.practice.keyword_turn(
                    ctx, UUID(target), turn=turn, answer=text
                )
            except (LearningConflict, LearningNotFound):
                return

        on_device = False
        try:
            task = await store.get(ctx, task_id)
            if task.status in ("cancelled", "done", "failed"):
                if task.status != "done":
                    await interview_fallback(task)
                else:
                    await pipeline.advance(ctx, task)  # Stopped right after the last section.
                return
            if task.status == "running":
                # Recovery after an interrupted job. A domain write may already
                # have committed. Never run it or charge the user twice.
                if task.lease_until is None:
                    raise DutyConflict
                if task.lease_until <= clock.now():
                    lease = ids()
                    await store.claim(ctx, task_id, lease, clock.now())
                    await store.finish(ctx, task_id, lease, "failed", None, clock.now())
                    return
                after = task.lease_until
            else:
                if task.duty == REMIND:
                    project = task.subject.get("project")
                    if not isinstance(project, str):
                        raise DutyNotFound
                    check_project(ctx, project)
                    plan = Plan(
                        1,
                        reminders.INSTRUCTION,
                        reminders.Advice.model_json_schema(),
                        reminders.validate,
                        reminders.draft,
                        attempts=1,
                        max_output=diagnostic.MAX_OUTPUT,
                        project=project,
                        budget=REMINDER_TOKENS,
                    )
                elif task.duty == DIAGNOSE:
                    bound = diagnosis_request(ctx, task)
                    plan = Plan(
                        1,
                        diagnostic.INSTRUCTION,
                        diagnostic.Diagnosis.model_json_schema(),
                        diagnostic.validate,
                        diagnostic.draft,
                        attempts=1,
                        max_output=diagnostic.MAX_OUTPUT,
                        project=bound.project,
                        budget=bound.tokens,
                        guidance=duty_guidance(task.duty),
                    )
                else:
                    spec = DUTIES[task.duty]
                    learning = LearningDuties(database, clock, ids)

                    async def write(output: JsonObject, author: str) -> JsonObject:
                        return await learning.write(
                            ctx,
                            task.duty,
                            task.subject,
                            task.input,
                            output,
                            author,
                            asked_at=task.created_at,
                        )

                    def validate(raw: JsonObject) -> None:
                        if raw.get("found") and not on_device:
                            # Only a session that searched can have found anything (0020 §4).
                            raise InvalidLearning("found")
                        validate_output(task.duty, task.subject, task.input, raw)

                    visual = task.duty == "learning.visual"
                    plan = Plan(
                        spec.version,
                        spec.instruction,
                        spec.schema,
                        validate,
                        write,
                        # A diagram is drawn, checked and put right, so it gets more rounds and
                        # room for the storyboard, the picture and the explanation.
                        attempts=4 if visual else 2,
                        max_output=16384 if visual else 8192,
                        inspect=inspect_visual if visual else None,
                        guidance=duty_guidance(task.duty),
                        workspace="learning" if task.duty in COACH_DUTIES else None,
                    )

                async def call(
                    ctx: TenantContext, bot: Bot, task: DutyTask, prompt: str
                ) -> JsonObject:
                    nonlocal on_device
                    raw = await device(ctx, bot, task, prompt)
                    on_device = True
                    return raw

                runner = DutyRunner(
                    store,
                    PostgresBotStore(database, events),
                    PostgresMemoryStore(database, events, ids=ids),
                    clock,
                    ids,
                    RouterCaller(process_router(app, database)),
                    call,
                    workspaces=PostgresWorkspaceStore(database),
                )
                try:
                    async with asyncio.timeout(_seconds(task)):
                        result = await _unless_stopped(
                            store, ctx, task_id, runner.execute(ctx, task, plan)
                        )
                except TimeoutError:
                    await interview_fallback(task)
                    raise
                if result.status == "failed":
                    await interview_fallback(result)
                if result.status != "waiting":
                    await pipeline.advance(ctx, result)
                    return
                await interview_fallback(result)
                after = clock.now() + timedelta(seconds=30)
            await jobs.enqueue(
                JobDraft(
                    "background",
                    DUTY_RUN,
                    after,
                    f"duty.check:{job.id}",
                    ctx.user_id,
                    {"task_id": str(task_id)},
                ),
                clock.now(),
            )
        except (DutyNotFound, DutyConflict):
            # Removed, cancelled or claimed by another worker.
            return

    return worker
