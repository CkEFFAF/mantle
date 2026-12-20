"""Dispatch private duty jobs separately from low-latency chat routing."""

import asyncio
from datetime import timedelta
from uuid import UUID

from fastapi import FastAPI

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.duties import DUTIES, validate_output
from mantle.ops.jobs import Worker
from mantle.research import duties as diagnostic
from mantle.research import reminders
from mantle.runtime.duties import DutyRunner, Plan
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import (
    DIAGNOSE,
    DUTY_RUN,
    DutyConflict,
    DutyNotFound,
    DutyTask,
    check_project,
    diagnosis_request,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job, JobDraft
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.reminders_protocol import REMIND, REMINDER_TOKENS, REMINDER_WAKE
from mantle.substrate.research_audit import research_actor
from mantle.substrate.workspaces import PostgresWorkspaceStore

from .learning_duties import LearningDuties
from .model_router import RouterCaller, process_router
from .skills import duty_guidance


def duty_worker(app: FastAPI, database: Database) -> Worker:
    clock: Clock = app.state.supervision_clock
    ids: IdSource = app.state.supervision_ids
    events = PostgresEventLog(database, clock)
    jobs = PostgresJobQueue(database, kinds=(DUTY_RUN, REMINDER_WAKE))
    store = PostgresDutyStore(database, events)
    worker = Worker(jobs, clock, execution_seconds=630)

    async def device(ctx: TenantContext, bot: Bot, task: DutyTask, prompt: str) -> JsonObject:
        from .duty_acp import run_acp

        return await run_acp(app, database, clock, ctx, bot, task, prompt)

    @worker.job_handler(REMINDER_WAKE)
    async def wake(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Reminder requires an owner")
        ctx = background_principal(job.owner_id).tenant()
        try:
            with research_actor(clock, "system"):
                await PostgresReminderStore(database, events).wake(
                    ctx, UUID(job.payload["reminder_id"]), ids(), clock.now()
                )
        except DutyNotFound:
            # The owner, Bot or project was removed while this job was scheduled.
            return

    @worker.job_handler(DUTY_RUN)
    async def run(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Duty requires an owner")
        ctx = background_principal(job.owner_id).tenant()
        task_id = UUID(job.payload["task_id"])
        try:
            task = await store.get(ctx, task_id)
            if task.status in ("cancelled", "done", "failed"):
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
                            ctx, task.duty, task.subject, task.input, output, author
                        )

                    plan = Plan(
                        spec.version,
                        spec.instruction,
                        spec.schema,
                        lambda raw: validate_output(task.duty, task.subject, task.input, raw),
                        write,
                        guidance=duty_guidance(task.duty),
                    )
                runner = DutyRunner(
                    store,
                    PostgresBotStore(database, events),
                    PostgresMemoryStore(database, events, ids=ids),
                    clock,
                    ids,
                    RouterCaller(process_router(app, database)),
                    device,
                    workspaces=PostgresWorkspaceStore(database),
                )
                async with asyncio.timeout(600):
                    result = await runner.execute(ctx, task, plan)
                if result.status != "waiting":
                    return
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
