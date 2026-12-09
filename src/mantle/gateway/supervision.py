"""Compose the supervisor, the agent runtime and the task service for this process."""

import json
from uuid import UUID

from fastapi import FastAPI, Request, Response

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent import AgentRuntime
from mantle.runtime.core_tools import build_core_tools
from mantle.runtime.supervisor import Supervisor, conversation_history
from mantle.runtime.tasks import TaskService
from mantle.runtime.tools import ToolRegistry
from mantle.substrate.bots import PostgresBotStore, PostgresTemplateStore
from mantle.substrate.bots_protocol import Bot, TemplateNotFound
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import Task, TaskFilter

from .authentication import identity_database
from .model_router import RouterCaller, model_router

HISTORY = 20


async def supervisor(request: Request) -> Supervisor:
    """The app's supervisor; its background runs live as long as the process."""
    found: Supervisor | None = getattr(request.app.state, "supervisor", None)
    if found is not None:
        return found
    database = await identity_database(request)
    clock: Clock = request.app.state.supervision_clock
    ids: IdSource = request.app.state.supervision_ids
    events = PostgresEventLog(database, clock)
    tasks = PostgresTaskStore(database, events)
    conversations = PostgresConversationStore(database, events)
    templates = PostgresTemplateStore(database)
    service = TaskService(tasks, clock, ids, user_limit=request.app.state.task_user_limit)
    registry = ToolRegistry(
        build_core_tools(
            memory=PostgresMemoryStore(database, events),
            records=PostgresRecordStore(database, events),
            refs=PostgresRefStore(database, events),
            tasks=tasks,
            clock=clock,
            ids=ids,
        )
    )

    history = conversation_history(conversations, HISTORY)

    async def steering_text(ctx: TenantContext, message_id: UUID) -> str | None:
        message = await conversations.get_message(ctx, message_id)
        return None if message is None or message.status == "redacted" else message.text

    async def siblings(ctx: TenantContext, task: Task) -> list[str]:
        others = await tasks.list_tasks(ctx, TaskFilter(bot_id=task.bot_id), limit=20)
        return [
            f"{other.title} ({other.status}; {other.progress.get('stage', 'no stage')})"
            for other in others
            if other.id != task.id and other.status in ("running", "waiting")
        ]

    async def instructions(bot: Bot) -> str:
        template_id, _, version = bot.role.partition("@")
        try:
            return (await templates.template(template_id, int(version))).instructions
        except (TemplateNotFound, ValueError):
            return ""

    caller = RouterCaller(await model_router(request))
    runtime = AgentRuntime(
        model=caller,
        tasks=tasks,
        service=service,
        registry=registry,
        clock=clock,
        history=history,
        steering_text=steering_text,
        siblings=siblings,
    )
    found = Supervisor(
        clock=clock,
        ids=ids,
        tasks=tasks,
        service=service,
        bots=PostgresBotStore(database, events),
        conversations=conversations,
        runtime=runtime,
        model=caller,
        instructions=instructions,
        execute=getattr(request.app.state, "run_bots", True),
    )
    request.app.state.supervisor = found
    request.app.state.supervised_service = service
    return found


async def route_user_message(
    request: Request, tenant: TenantContext, conversation_id: UUID, response: Response
) -> None:
    """After a new (not replayed) user message, let the supervisor route it."""
    if response.headers.get("Idempotent-Replayed") == "true":
        return
    found = await supervisor(request)
    body = json.loads(bytes(response.body))
    message_id = UUID(body["id"])
    conversations = PostgresConversationStore(
        await identity_database(request),
        PostgresEventLog(await identity_database(request), request.app.state.supervision_clock),
    )
    conversation = await conversations.get(tenant, conversation_id)
    message = await conversations.get_message(tenant, message_id)
    if conversation is not None and message is not None:
        await found.handle(tenant, conversation, message)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.supervision_clock = clock
    app.state.supervision_ids = ids
    app.state.on_user_message = route_user_message
