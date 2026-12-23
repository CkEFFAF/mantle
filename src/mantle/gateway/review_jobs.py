"""Work of the review council: propose viewpoints, then let every seat read (0018 §5)."""

import asyncio
from datetime import timedelta
from uuid import UUID

from fastapi import FastAPI

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.ops.jobs import Worker
from mantle.review import opinions
from mantle.review.service import Reviews
from mantle.runtime.duties import DutyRunner, Plan
from mantle.runtime.model import Message, ModelCall, ModelUnavailable
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import OPINION, DutyConflict, DutyNotFound, DutyTask
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job, JobDraft
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.reviews import PostgresReviewStore
from mantle.substrate.reviews_protocol import ENDED, REVIEW_PLAN, REVIEW_RUN, ReviewNotFound

from .model_router import RouterCaller, process_router

PLAN_SECONDS = 90
SEAT_SECONDS = 600


def plan_worker(app: FastAPI, database: Database) -> Worker:
    """Its own worker: the owner is looking at the window and must not wait behind long reads."""
    clock: Clock = app.state.supervision_clock
    ids: IdSource = app.state.supervision_ids
    events = PostgresEventLog(database, clock)
    worker = Worker(
        PostgresJobQueue(database, kinds=(REVIEW_PLAN,)), clock, execution_seconds=PLAN_SECONDS + 30
    )
    reviews = Reviews(PostgresReviewStore(database), PostgresBotStore(database, events), clock, ids)
    caller = RouterCaller(process_router(app, database))

    async def ask(ctx: TenantContext, scope: str, instruction: str, question: str) -> str:
        call = ModelCall(
            "chat",
            (Message("system", instruction), Message("user", question, trust="untrusted")),
            scope_id=scope,
            response_format="json_object",
            max_output_tokens=opinions.MAX_OUTPUT,
        )
        async with asyncio.timeout(PLAN_SECONDS):
            async for piece in caller.stream(ctx, call):
                if piece.reply is not None:
                    return piece.reply.content
        raise ModelUnavailable

    @worker.job_handler(REVIEW_PLAN)
    async def plan(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("A review requires an owner")
        ctx = background_principal(job.owner_id).tenant()
        try:
            await reviews.plan(
                ctx, UUID(job.payload["council_id"]), int(job.payload["version"]), ask
            )
        except ReviewNotFound:
            return

    return worker


def review_worker(app: FastAPI, database: Database) -> Worker:
    clock: Clock = app.state.supervision_clock
    ids: IdSource = app.state.supervision_ids
    events = PostgresEventLog(database, clock)
    jobs = PostgresJobQueue(database, kinds=(REVIEW_RUN,))
    worker = Worker(jobs, clock, execution_seconds=SEAT_SECONDS + 30)
    duties = PostgresDutyStore(database, events)
    reviews = PostgresReviewStore(database)
    runner = DutyRunner(
        duties,
        PostgresBotStore(database, events),
        PostgresMemoryStore(database, events, ids=ids),
        clock,
        ids,
        RouterCaller(process_router(app, database)),
        lambda ctx, bot, task, prompt: _device(app, database, clock, ctx, bot, task, prompt),
    )

    @worker.job_handler(REVIEW_RUN)
    async def run(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("A review requires an owner")
        ctx = background_principal(job.owner_id).tenant()
        task_id = UUID(job.payload["task_id"])
        try:
            task = await duties.get(ctx, task_id)
            if task.duty != OPINION:
                return
            if task.status == "running":
                # Its worker is gone. Reading changes nothing, so the owner may simply retry.
                await reviews.settle(ctx, task_id, clock.now(), give_up=True)
                return
            if task.status not in ENDED:
                try:
                    async with asyncio.timeout(SEAT_SECONDS):
                        task = await runner.execute(ctx, task, seat_plan(task))
                except TimeoutError:
                    await reviews.settle(ctx, task_id, clock.now(), give_up=True)
                    return
            if task.status == "waiting":  # The bot's device is offline.
                now = clock.now()
                await jobs.enqueue(
                    JobDraft(
                        "interactive",
                        REVIEW_RUN,
                        now + timedelta(seconds=30),
                        f"{REVIEW_RUN}.check:{job.id}",
                        ctx.user_id,
                        {"task_id": str(task_id)},
                    ),
                    now,
                )
                return
        except (DutyNotFound, DutyConflict):
            return  # Stopped by the owner meanwhile.
        await reviews.settle(ctx, task_id, clock.now())

    return worker


def seat_plan(task: DutyTask) -> Plan:
    async def write(raw: JsonObject, author: str) -> JsonObject:
        return {"opinions": list(opinions.read(task.input, raw))}

    return Plan(
        opinions.VERSION,
        opinions.INSTRUCTION,
        opinions.SCHEMA,
        lambda raw: opinions.check(task.input, raw),
        write,
        max_output=opinions.MAX_OUTPUT,
        place=str(task.subject["project"]),
    )


async def _device(
    app: FastAPI,
    database: Database,
    clock: Clock,
    ctx: TenantContext,
    bot: Bot,
    task: DutyTask,
    prompt: str,
) -> JsonObject:
    from .duty_acp import run_acp

    return await run_acp(app, database, clock, ctx, bot, task, prompt)
