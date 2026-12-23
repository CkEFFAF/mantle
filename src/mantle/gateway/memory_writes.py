"""Connect the background memory writer to the local-first model router."""

from datetime import timedelta
from uuid import UUID

from fastapi import FastAPI

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel
from mantle.memory.writer import MemoryWriter
from mantle.ops.jobs import JobHandled, Worker
from mantle.runtime.model import LocalModelUnavailable, Message, ModelCall, ModelUnavailable
from mantle.substrate.database import Database
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.episodes_protocol import Episode
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_policy import PostgresMemoryPolicyStore
from mantle.substrate.memory_protocol import Embedding
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.memory_writer_protocol import WRITE_MEMORY

from .model_router import RouterCaller, process_router, query_embedding


def memory_writer_store(app: FastAPI, database: Database) -> PostgresMemoryWriterStore:
    clock: Clock = app.state.conversation_clock
    ids: IdSource = app.state.conversation_ids
    return PostgresMemoryWriterStore(
        database,
        PostgresEventLog(database, clock),
        ids,
        embedding_model=app.state.embedding_model,
    )


def register_memory_writer(app: FastAPI, database: Database, worker: Worker, clock: Clock) -> None:
    events = PostgresEventLog(database, clock)
    store = memory_writer_store(app, database)
    policies = PostgresMemoryPolicyStore(database)
    router = process_router(app, database)
    caller = RouterCaller(router)

    async def distill(
        ctx: TenantContext, episode: Episode, instructions: str, payload: str
    ) -> tuple[str, TrustLevel]:
        call = ModelCall(
            profile="distill",
            messages=(Message("system", instructions), Message("user", payload)),
            scope_id=episode.scope_id,
            background=True,
            response_format="json_object",
            max_output_tokens=4096,
        )
        async for piece in caller.stream(ctx, call):
            if piece.reply is not None:
                return piece.reply.content, piece.reply.trust
        raise ModelUnavailable

    async def embed(ctx: TenantContext, summary: str) -> Embedding | None:
        if app.state.embedding_model is None:
            return None
        return await query_embedding(router, ctx, summary)

    writer = MemoryWriter(
        PostgresEpisodeStore(database, events),
        PostgresMemoryStore(database, events),
        store,
        distill,
        clock,
        embed,
    )

    @worker.job_handler(WRITE_MEMORY)
    async def write_memory(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Memory writer jobs require an owner")
        ctx = background_principal(job.owner_id).tenant()
        if not (await policies.get(ctx)).automatic_extraction:
            return
        episode_id = UUID(job.payload["episode_id"])
        try:
            handled = await writer.run(ctx, job, episode_id)
        except LocalModelUnavailable:
            now = clock.now()
            await store.postpone(ctx, job, episode_id, now, now + timedelta(minutes=1))
            raise JobHandled from None
        if handled:
            raise JobHandled
