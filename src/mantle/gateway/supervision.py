"""Compose the supervisor, the agent runtime and the task service for this process."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from uuid import UUID

from fastapi import FastAPI, Request

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.ops.jobs import Worker
from mantle.runtime.agent import AgentRuntime
from mantle.runtime.agent_tools import AgentToolCalls
from mantle.runtime.core_tools import build_core_tools
from mantle.runtime.devices import build_device_tools
from mantle.runtime.experiment_tools import build_experiment_tools
from mantle.runtime.external import ExternalRuntime, RuntimeSelector
from mantle.runtime.model import Message
from mantle.runtime.supervisor import Supervisor, conversation_history, model_message
from mantle.runtime.tasks import TaskService
from mantle.runtime.tools import ToolRegistry
from mantle.substrate.bots import PostgresBotStore, PostgresTemplateStore
from mantle.substrate.bots_protocol import Bot, TemplateNotFound
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import StreamEvent
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import Embedding
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.tasks import PostgresSupervisionWork, PostgresTaskStore
from mantle.substrate.tasks_protocol import Task, TaskFilter

from .authentication import identity_database
from .device_work import LinkBridge
from .model_router import RouterCaller, process_router, query_embedding
from .readiness import DatabaseProvider

HISTORY = 20
ROUTE_MESSAGE = "conversation.route"
POLL_INTERVAL = 0.25
_LOGGER = logging.getLogger(__name__)


async def supervisor(request: Request) -> Supervisor:
    """The app's supervisor; its background runs live as long as the process."""
    return _supervisor(request.app, await identity_database(request))


def _supervisor(app: FastAPI, database: Database) -> Supervisor:
    found: Supervisor | None = getattr(app.state, "supervisor", None)
    if found is not None:
        return found
    clock: Clock = app.state.supervision_clock
    ids: IdSource = app.state.supervision_ids
    events = PostgresEventLog(database, clock)
    tasks = PostgresTaskStore(database, events, close_episodes=app.state.local_background_models)
    conversations = PostgresConversationStore(database, events)
    templates = PostgresTemplateStore(database)
    execute = getattr(app.state, "run_bots", True)
    service = TaskService(
        tasks, clock, ids, user_limit=app.state.task_user_limit, eager_start=not execute
    )
    access = PostgresDeviceAccessStore(database)
    devices = LinkBridge(lambda: getattr(app.state, "device_links", None), database, clock)
    router = process_router(app, database)

    async def embed_query(ctx: TenantContext, text: str) -> Embedding | None:
        return await query_embedding(router, ctx, text)

    registry = ToolRegistry(
        [
            *build_core_tools(
                memory=PostgresMemoryStore(
                    database, events, embedding_model=app.state.embedding_model
                ),
                records=PostgresRecordStore(database, events),
                refs=PostgresRefStore(database, events),
                tasks=tasks,
                clock=clock,
                ids=ids,
                embed_query=None if app.state.embedder is None else embed_query,
            ),
            *build_device_tools(bridge=devices, access=access, clock=clock, ids=ids),
            *build_experiment_tools(PostgresExperimentStore(database)),
        ]
    )

    app.state.agent_tool_calls = AgentToolCalls(
        registry, tasks, PostgresBotStore(database, events), clock, database.unit_of_work
    )
    history = conversation_history(conversations, HISTORY)

    async def steering_message(ctx: TenantContext, message_id: UUID) -> Message | None:
        message = await conversations.get_message(ctx, message_id)
        return (
            None if message is None or message.status == "redacted" else model_message(ctx, message)
        )

    async def siblings(ctx: TenantContext, task: Task) -> list[Message]:
        others = await tasks.list_tasks(ctx, TaskFilter(bot_id=task.bot_id), limit=20)
        return [
            Message(
                "assistant",
                f"{other.title} ({other.status}; {other.progress.get('stage', 'no stage')})",
                # Mutable progress and titles do not have a source label.
                trust="untrusted",
                references=(f"task:{other.id}",),
            )
            for other in others
            if other.id != task.id and other.status in ("running", "waiting")
        ]

    async def instructions(bot: Bot) -> str:
        template_id, _, version = bot.role.partition("@")
        try:
            return (await templates.template(template_id, int(version))).instructions
        except (TemplateNotFound, ValueError):
            return ""

    caller = RouterCaller(router)
    runtime = AgentRuntime(
        model=caller,
        tasks=tasks,
        service=service,
        registry=registry,
        clock=clock,
        history=history,
        steering_message=steering_message,
        siblings=siblings,
    )
    external = ExternalRuntime(
        bridge=devices,
        access=access,
        tasks=tasks,
        service=service,
        clock=clock,
        ids=ids,
        history=history,
    )
    found = Supervisor(
        clock=clock,
        ids=ids,
        tasks=tasks,
        service=service,
        bots=PostgresBotStore(database, events),
        conversations=conversations,
        runtime=RuntimeSelector(runtime, external),
        model=caller,
        instructions=instructions,
        execute=execute,
        transaction=lambda ctx: database.unit_of_work(ctx, None),
        access=access,
    )
    app.state.supervisor = found
    app.state.supervised_service = service
    return found


def _routing_worker(app: FastAPI, database: Database) -> Worker:
    clock: Clock = app.state.supervision_clock
    conversations = PostgresConversationStore(database, PostgresEventLog(database, clock))
    worker = Worker(PostgresJobQueue(database, kinds=(ROUTE_MESSAGE,)), clock)

    @worker.job_handler(ROUTE_MESSAGE)
    async def route_message(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Routing jobs require a tenant")
        ctx = background_principal(job.owner_id).tenant()
        message_id = UUID(job.payload["message_id"])
        message = await conversations.get_message(ctx, message_id)
        if message is None or message.author_kind != "user" or message.status != "complete":
            return
        conversation = await conversations.get(ctx, message.conversation_id)
        if conversation is None or conversation.archived_at is not None:
            return
        found = _supervisor(app, database)
        decision = await found.route(ctx, conversation, message)
        async with database.unit_of_work(ctx, None) as work:
            if not await conversations.claim_routing(ctx, message_id, clock.now(), work=work):
                return
            await found.apply(ctx, conversation, message, decision, work=work)
        if not getattr(app.state, "run_bots", True):
            await found.start_after_route(ctx, decision)
        app.state.supervision_run_wake.set()

    return worker


def on_event(app: FastAPI, stream: StreamEvent) -> None:
    event = stream.event
    if event.type in ("task.created", "task.updated", "run.ended"):
        app.state.supervision_run_wake.set()
    if event.type == "run.ended" and event.payload.get("status") in ("cancelled", "paused", "lost"):
        found: Supervisor | None = getattr(app.state, "supervisor", None)
        run_id = event.payload.get("run_id")
        if found is not None and isinstance(run_id, str):
            with suppress(ValueError):
                found.stop(UUID(run_id))


@asynccontextmanager
async def run_supervision(app: FastAPI, config: Settings) -> AsyncIterator[None]:
    if "m2" not in config.features or config.database_url is None:
        yield
        return
    provider: DatabaseProvider = app.state.databases
    wake: asyncio.Event = app.state.supervision_wake
    run_wake: asyncio.Event = app.state.supervision_run_wake
    clock: Clock = app.state.supervision_clock

    async def follow_routes() -> None:
        worker: Worker | None = None
        while True:
            wake.clear()
            try:
                database = await provider.get()
                if worker is None and database is not None and await database.schema_ready():
                    worker = _routing_worker(app, database)
                if worker is not None and await worker.run_once():
                    continue
            except* CONNECTION_ERRORS:
                _LOGGER.warning("Routing worker waiting for PostgreSQL")
            with suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), POLL_INTERVAL)

    async def follow_runs() -> None:
        work: PostgresSupervisionWork | None = None
        while True:
            run_wake.clear()
            did_work = False
            try:
                if getattr(app.state, "run_bots", True):
                    database = await provider.get()
                    if work is None and database is not None and await database.schema_ready():
                        work = PostgresSupervisionWork(database)
                    if database is not None and work is not None:
                        due = await work.due_runs(clock.now())
                        queued = await work.queued_bots(app.state.task_user_limit)
                        if due or queued:
                            active = _supervisor(app, database)
                            for owner, run_id in due:
                                await active.recover(background_principal(owner).tenant(), run_id)
                            for owner, bot_id in queued:
                                started = await active.start_queued(
                                    background_principal(owner).tenant(), bot_id
                                )
                                did_work |= started
            except CONNECTION_ERRORS:
                _LOGGER.warning("Supervisor waiting for PostgreSQL")
            if not did_work:
                with suppress(TimeoutError):
                    await asyncio.wait_for(run_wake.wait(), POLL_INTERVAL)

    routes = asyncio.create_task(follow_routes(), name="mantle-routing")
    runs = asyncio.create_task(follow_runs(), name="mantle-supervision")
    try:
        yield
    finally:
        routes.cancel()
        runs.cancel()
        await asyncio.gather(routes, runs, return_exceptions=True)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.supervision_clock = clock
    app.state.supervision_ids = ids
    app.state.supervision_wake = asyncio.Event()
    app.state.supervision_run_wake = asyncio.Event()
