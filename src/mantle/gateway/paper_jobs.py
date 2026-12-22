"""Translate a paper or propose its key points, without granting the bot any tools (m33 §4.2, §5).

The model only returns text. ``research.papers`` checks every quote and formula against the stored
paper before anything is saved, so instructions hidden in a paper have nothing to act with.
"""

import asyncio
import logging
from collections.abc import Callable
from typing import cast
from uuid import UUID

from fastapi import FastAPI

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.ops.jobs import Worker
from mantle.research.papers import AssistFailed
from mantle.runtime.model import Message, ModelCall, ModelCaller, ModelUnavailable, UsageLimitHit
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.papers_protocol import ASSIST_PAPER, AssistTask, PaperNotFound
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import bot_workspace_domains

from .readiness import DatabaseProvider
from .routes.papers import RESPONDERS, build_papers

_LOGGER = logging.getLogger(__name__)


def may_write(bot: Bot, clock: Clock) -> bool:
    """Asking for the work approves these writes; a rule that denies record writes still holds."""
    action = ActionRequest(bot.id, None, "record.write", bot.scope_id)
    return bot.status == "active" and evaluate(bot, action, clock.now()).result != "deny"


async def complete(
    caller: ModelCaller, bot: Bot, ctx: TenantContext, scope: str | None, prompt: str, data: str
) -> str:
    call = ModelCall(
        profile="chat",
        messages=(
            Message("system", bot.instructions + "\n\n" + prompt),
            Message("user", data, trust="untrusted"),
        ),
        bot_id=bot.id,
        bot_profiles=bot.model_profiles,
        scope_id=scope,
        max_output_tokens=8192,
        response_format="json_object",
    )
    try:
        async with asyncio.timeout(180):
            async for piece in caller.stream(ctx, call):
                if piece.kind == "done" and piece.reply:
                    return piece.reply.content
    except UsageLimitHit:
        raise AssistFailed("usage_limit") from None
    except (ModelUnavailable, TimeoutError):
        pass
    raise AssistFailed("model_unavailable")


def worker_for(
    app: FastAPI, database: Database, caller: Callable[[Database], ModelCaller]
) -> Worker:
    clock: Clock = app.state.papers_clock
    worker = Worker(PostgresJobQueue(database, kinds=(ASSIST_PAPER,)), clock, execution_seconds=900)
    service = build_papers(database, clock, app.state.papers_ids)
    bots = PostgresBotStore(database, PostgresEventLog(database, clock))

    async def reader(ctx: TenantContext) -> Bot | None:
        found = {b.slug: b for b in await bots.list_bots(ctx) if may_write(b, clock)}
        spaces = PostgresWorkspaceStore(database)
        for slug in RESPONDERS:
            bot = found.get(slug)
            if bot and "research" in await bot_workspace_domains(spaces, ctx, bot):
                return bot
        return None

    @worker.job_handler(ASSIST_PAPER)
    async def handle(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Paper jobs need a tenant")
        user = await PostgresAuthStore(database).user_by_id(job.owner_id)
        if user is None or user.status != "active":
            return
        ctx = background_principal(job.owner_id).tenant()
        key, task = UUID(job.payload["paper"]), cast(AssistTask, job.payload["task"])
        try:
            paper = await service.store.get(ctx, key)
            state = cast(JsonObject, paper.assist.get(task) or {})
            if state.get("bot_id"):
                bot = await bots.get(ctx, UUID(str(state["bot_id"])))
            else:  # Started by the parser, so nobody chose.
                bot = await reader(ctx)
                if bot is not None:
                    state = {**state, "bot": bot.name[:80], "bot_id": str(bot.id)}
                    await service.store.assist(ctx, key, task, state, clock.now())

            async def ask(ctx: TenantContext, prompt: str, data: str) -> str:
                if bot is None or not may_write(bot, clock):
                    raise AssistFailed("bot_unavailable")
                return await complete(caller(database), bot, ctx, paper.scope_id, prompt, data)

            await service.assist(ctx, key, task, ask)
        except (PaperNotFound, KeyError):  # Deleted while it waited.
            return

    return worker


async def follow_papers(app: FastAPI, caller: Callable[[Database], ModelCaller]) -> None:
    databases: DatabaseProvider = app.state.databases
    worker: Worker | None = None
    while True:
        try:
            database = await databases.get()
            if worker is None and database and await database.schema_ready():
                worker = worker_for(app, database, caller)
            if worker and getattr(app.state, "run_bots", True) and await worker.run_once():
                continue
        except* CONNECTION_ERRORS:
            _LOGGER.warning("Paper assistant waiting for PostgreSQL")
        await asyncio.sleep(1)
