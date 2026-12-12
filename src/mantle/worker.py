"""Composition root for the Mantle worker executable."""

import asyncio
import logging
import signal
import sys
from contextlib import suppress
from datetime import timedelta
from uuid import UUID

from mantle.auth.principal import background_principal, with_memberships
from mantle.core.clock import SystemClock
from mantle.core.protocol import Clock
from mantle.core.settings import Settings
from mantle.evals.personal import run_personal
from mantle.models.embedding import EmbeddingGateway, EmbeddingUnavailable, LocalEmbedder
from mantle.ops.jobs import JobRescheduled, Worker
from mantle.ops.timers import MAINTAIN_EVENTS, PURGE_AUTH, PURGE_CONTEXT, Timers
from mantle.ops.worker import run_worker, wait_for_work
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.context_traces import PostgresContextRetention
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.evaluations import PostgresEvaluationStore
from mantle.substrate.evaluations_protocol import EVAL_RUN
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import EMBED_MEMORY, MemoryForbidden, MemoryNotFound
from mantle.substrate.protocol import Owner
from mantle.substrate.scopes_protocol import can_write
from mantle.substrate.usage import PostgresUsageStore

_LOGGER = logging.getLogger(__name__)


def register_memory_embeddings(
    worker: Worker, database: Database, embedding: EmbeddingGateway, clock: Clock
) -> None:
    events = PostgresEventLog(database, clock)
    groups = PostgresGroupStore(database, events)
    memory = PostgresMemoryStore(database, events)
    episodes = PostgresEpisodeStore(database, events)
    queue = PostgresJobQueue(database)

    @worker.job_handler(EMBED_MEMORY)
    async def embed_memory(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Embedding jobs require a tenant")
        owner = background_principal(job.owner_id)
        ctx = with_memberships(owner, await groups.memberships(job.owner_id)).tenant()
        if raw_id := job.payload.get("episode_id"):
            episode_id = UUID(raw_id)
            episode = await episodes.get(ctx, episode_id)
            if episode is None or episode.owner != Owner.user(job.owner_id):
                return
            try:
                (vector,) = await embedding.embed(
                    ctx, [f"{episode.title}\n{episode.summary}"], scope_id=episode.scope_id
                )
            except EmbeddingUnavailable:
                now = clock.now()
                if await queue.defer_episode_job(ctx, job, now, now + timedelta(minutes=1)):
                    raise JobRescheduled from None
                return
            await episodes.store_embedding(ctx, episode_id, vector, clock.now())
            return
        memory_id = UUID(job.payload["memory_id"])
        item = await memory.get(ctx, memory_id)
        if item is None or item.status != "active" or not can_write(ctx, item.owner):
            return
        (vector,) = await embedding.embed(ctx, [item.content], scope_id=item.scope_id)
        ctx = with_memberships(owner, await groups.memberships(job.owner_id)).tenant()
        with suppress(MemoryNotFound, MemoryForbidden):
            await memory.store_embedding(
                ctx, memory_id, vector, clock.now(), expected_content=item.content
            )


async def _run(config: Settings) -> None:
    dsn = config.database_url
    if dsn is None:
        raise SystemExit("MANTLE_DATABASE_URL is required by mantle-worker")
    stop = asyncio.Event()
    if sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    clock = SystemClock()
    encoder = (
        LocalEmbedder(config.embedding_socket, config.embedding_model)
        if "m3" in config.features and config.embedding_socket is not None
        else None
    )
    delay = 1
    while not stop.is_set():
        try:
            database = await Database.open(
                dsn.get_secret_value(),
                min_size=config.database_pool_min_size,
                max_size=config.database_pool_max_size,
                command_timeout=config.database_command_timeout,
            )
        except CONNECTION_ERRORS:
            _LOGGER.warning("Job worker waiting for PostgreSQL")
            await wait_for_work(stop, delay)
            delay = min(30, delay * 2)
            continue
        try:
            context_enabled = "m3" in config.features
            kinds = [PURGE_AUTH, MAINTAIN_EVENTS]
            if encoder is not None:
                kinds.append(EMBED_MEMORY)
            if context_enabled:
                kinds.extend((PURGE_CONTEXT, EVAL_RUN))
            queue = PostgresJobQueue(database, kinds=tuple(kinds))
            auth = PostgresAuthStore(database)
            worker = Worker(queue, clock)
            if encoder is not None:
                usage = PostgresUsageStore(database, PostgresEventLog(database, clock))
                register_memory_embeddings(
                    worker, database, EmbeddingGateway(encoder, usage, clock), clock
                )

            @worker.job_handler(PURGE_AUTH)
            async def purge_auth(_job: Job) -> None:
                await auth.purge_expired(clock.now())

            @worker.job_handler(MAINTAIN_EVENTS)
            async def maintain_events(_job: Job) -> None:
                now = clock.now()
                await queue.maintain_event_partitions(now)
                await queue.purge_completed(now)

            if context_enabled:
                retention = PostgresContextRetention(database)
                evaluations = PostgresEvaluationStore(database)
                reader = PostgresMemoryStore(database, PostgresEventLog(database, clock))

                @worker.job_handler(EVAL_RUN)
                async def evaluate(job: Job) -> None:
                    if job.owner_id is None:
                        raise ValueError("Personal evaluations need an owner")
                    owner = background_principal(job.owner_id)
                    await run_personal(evaluations, reader, job, owner.tenant(), clock)

                @worker.job_handler(PURGE_CONTEXT)
                async def purge_context(_job: Job) -> None:
                    await retention.purge(clock.now())

            try:
                await run_worker(
                    worker, Timers(queue, clock, context_enabled=context_enabled), stop
                )
            except* CONNECTION_ERRORS:
                _LOGGER.warning("Job worker lost the PostgreSQL connection")
        finally:
            with suppress(*CONNECTION_ERRORS):
                await database.close()
        if not stop.is_set():
            await wait_for_work(stop, delay)
            delay = min(30, delay * 2)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(_run(Settings()))
    except KeyboardInterrupt:
        pass
