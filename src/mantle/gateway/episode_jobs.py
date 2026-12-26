"""Discover idle conversation ranges and close episodes through the model router."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
from typing import cast
from uuid import UUID

from fastapi import FastAPI

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel
from mantle.memory.episodes import IDLE_FOR, SYSTEM_PROMPT, EpisodeCutter
from mantle.models.gateway import CHOSEN_SECONDS
from mantle.ops.jobs import JobRescheduled, Worker
from mantle.runtime.model import LocalModelUnavailable, Message, ModelCall, ModelUnavailable
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.episodes import PostgresEpisodeDiscovery, PostgresEpisodeStore
from mantle.substrate.episodes_protocol import (
    CLOSE_EPISODE,
    EpisodeBatch,
    EpisodeKind,
    EpisodeNotIdle,
    EpisodeTarget,
    close_episode_job,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.memory_writer_protocol import WRITE_MEMORY

from .memory_writes import register_memory_writer
from .model_router import RouterCaller, process_router
from .readiness import DatabaseProvider

_LOGGER = logging.getLogger(__name__)
_SCAN_INTERVAL = timedelta(seconds=30)
_SCAN_LIMIT = 32
_POLL = 1


def episode_target(job: Job) -> EpisodeTarget:
    source = job.payload["source_kind"]
    if source not in ("conversation", "run", "agent_session", "import"):
        raise ValueError("Unknown episode source")
    after = job.payload.get("after_id", "start")
    return EpisodeTarget(
        cast(EpisodeKind, source),
        UUID(job.payload["source_id"]),
        int(job.payload["revision"]) if "revision" in job.payload else None,
        None if after == "start" else UUID(after),
        UUID(job.payload["through_id"]) if "through_id" in job.payload else None,
    )


def register_episode_closer(
    app: FastAPI,
    database: Database,
    queue: PostgresJobQueue,
    clock: Clock,
) -> Worker:
    ids: IdSource = app.state.conversation_ids
    store = PostgresEpisodeStore(database, PostgresEventLog(database, clock))
    router = RouterCaller(process_router(app, database))
    worker = Worker(queue, clock, execution_seconds=CHOSEN_SECONDS)

    async def generate(
        ctx: TenantContext, batch: EpisodeBatch, transcript: str
    ) -> tuple[str, TrustLevel]:
        call = ModelCall(
            profile="summarize",
            messages=(Message("system", SYSTEM_PROMPT), Message("user", transcript)),
            scope_id=batch.scope_id,
            conversation_id=batch.conversation_id,
            max_output_tokens=4096,
            background=True,
            response_format="json_object",
        )
        async for piece in router.stream(ctx, call):
            if piece.reply is not None:
                return piece.reply.content, piece.reply.trust
        raise ModelUnavailable

    cutter = EpisodeCutter(store, generate, clock, ids)

    @worker.job_handler(CLOSE_EPISODE)
    async def close(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Episode jobs require an owner")
        ctx = background_principal(job.owner_id).tenant()
        try:
            await cutter.close(ctx, episode_target(job))
        except (LocalModelUnavailable, EpisodeNotIdle):
            now = clock.now()
            if await queue.defer_episode_job(ctx, job, now, now + timedelta(minutes=1)):
                raise JobRescheduled from None
            raise

    return worker


@asynccontextmanager
async def run_episodes(app: FastAPI, config: Settings) -> AsyncIterator[None]:
    if not {"m1", "m2", "m3"}.issubset(config.features) or config.database_url is None:
        yield
        return
    provider: DatabaseProvider = app.state.databases
    clock: Clock = app.state.conversation_clock

    async def follow() -> None:
        queue: PostgresJobQueue | None = None
        discovery: PostgresEpisodeDiscovery | None = None
        worker: Worker | None = None
        next_scan = clock.now()
        while True:
            try:
                database = await provider.get()
                if worker is None and database is not None and await database.schema_ready():
                    queue = PostgresJobQueue(database, kinds=(CLOSE_EPISODE, WRITE_MEMORY))
                    discovery = PostgresEpisodeDiscovery(database)
                    worker = register_episode_closer(app, database, queue, clock)
                    register_memory_writer(app, database, worker, clock)
                if queue is not None and discovery is not None and worker is not None:
                    now = clock.now()
                    if now >= next_scan:
                        due = await discovery.due(now - IDLE_FOR, _SCAN_LIMIT)
                        for owner_id, target in due:
                            await queue.enqueue(close_episode_job(owner_id, target, now), now)
                        if len(due) < _SCAN_LIMIT:
                            next_scan = now + _SCAN_INTERVAL
                    if await worker.run_once():
                        continue
            except* CONNECTION_ERRORS:
                _LOGGER.warning("Episode worker waiting for PostgreSQL")
            await asyncio.sleep(_POLL)

    worker_task = asyncio.create_task(follow(), name="mantle-episodes")
    try:
        yield
    finally:
        worker_task.cancel()
        with suppress(asyncio.CancelledError):
            await worker_task
