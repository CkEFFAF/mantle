"""Composition root for the Mantle worker executable."""

import asyncio
import logging
import signal
import sys
from collections.abc import Callable
from contextlib import suppress
from datetime import timedelta
from uuid import UUID

import httpx2
from mantle_protocol.model_completion import LocalCompletionRequest, LocalMessage

from mantle.attention.delivery import DeliveryService, Dispatcher
from mantle.attention.service import Attention
from mantle.auth.credential_cipher import CredentialCipher
from mantle.auth.mail import MailMessage, SmtpMailer
from mantle.auth.principal import background_principal, background_tenant, with_memberships
from mantle.automation.service import TriggerEngine
from mantle.automation.workflows import WorkflowEngine
from mantle.core.clock import SystemClock
from mantle.core.ids import UUID7Source
from mantle.core.protocol import Clock
from mantle.core.secrets import SecretError, load_data_key
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.evals.longmem import run_weekly
from mantle.evals.personal import run_personal
from mantle.evaluate import rank_sessions
from mantle.files.account_purge import purge_accounts
from mantle.files.documents import Documents
from mantle.files.objects import Staging, backend
from mantle.files.office_preview import convert
from mantle.files.service import Library
from mantle.files.spread import library_backend
from mantle.gateway.hosted_embeddings import OwnerEmbeddings, can_embed
from mantle.gateway.routes.papers import worker_papers
from mantle.importer.service import ImportService
from mantle.memory.nightly import maintain, schedule_nights
from mantle.models.embedding import (
    EmbeddingGateway,
    EmbeddingNotConfigured,
    EmbeddingUnavailable,
    LocalEmbedder,
)
from mantle.models.local_completion import LocalCandidate, LocalCompletion
from mantle.models.protocol import ProviderUnavailable
from mantle.ops.jobs import JobHandled, JobRescheduled, Worker
from mantle.ops.timers import MAINTAIN_EVENTS, PURGE_AUTH, PURGE_CONTEXT, Timers
from mantle.ops.worker import run_worker, wait_for_work
from mantle.substrate.auth import (
    PostgresAccountClosure,
    PostgresAuthStore,
    PostgresNightSchedule,
)
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.channels import PostgresChannelStore
from mantle.substrate.channels_protocol import MORNING, SEND
from mantle.substrate.context_traces import PostgresContextRetention
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.evaluations import PostgresEvaluationStore, PostgresWeeklyStore
from mantle.substrate.evaluations_protocol import EVAL_RUN
from mantle.substrate.events import PostgresEventLog, PostgresOutbox
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.imports import PostgresImportStore
from mantle.substrate.imports_protocol import PARSE, UNDO, WRITE
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.inbox_protocol import DELIVER
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_copies import PostgresLibraryCopies
from mantle.substrate.library_protocol import (
    COMPACT,
    CONVERT,
    EXTRACT,
    GC,
    LIBRARY_JOBS,
    PREVIEW,
    PURGE,
    REVISE,
    REVISION_DELAY,
    SNAPSHOT,
    Missing,
    revision_job,
)
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import (
    EMBED_MEMORY,
    Embedding,
    MemoryForbidden,
    MemoryNotFound,
)
from mantle.substrate.nightly import PostgresNightStore
from mantle.substrate.nightly_protocol import EXPIRE_QUESTIONS, NIGHTLY, SCHEDULE
from mantle.substrate.papers_protocol import PARSE_PAPER, PaperNotFound
from mantle.substrate.protocol import Owner
from mantle.substrate.providers import PostgresProviderStore, embedding_accounts_exist
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.scopes_protocol import can_write
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.trigger_work import TriggerLeader, leader
from mantle.substrate.triggers import PostgresTriggerStore
from mantle.substrate.triggers_protocol import Trigger
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.workflows import PostgresWorkflowStore
from mantle.substrate.workflows_protocol import EXHAUSTED, WAKE
from mantle.substrate.workspaces import PostgresWorkspaceStore

_LOGGER = logging.getLogger(__name__)


def register_memory_embeddings(
    worker: Worker,
    database: Database,
    embedding: EmbeddingGateway,
    clock: Clock,
    on_unavailable: Callable[[], None] = lambda: None,
) -> None:
    events = PostgresEventLog(database, clock)
    groups = PostgresGroupStore(database, events)
    memory = PostgresMemoryStore(database, events)
    episodes = PostgresEpisodeStore(database, events)
    queue = PostgresJobQueue(database)

    async def embed(ctx: TenantContext, job: Job, text: str, scope_id: str) -> Embedding | None:
        """Without a model the job waits; it never spends its attempts on an outage."""
        try:
            (vector,) = await embedding.embed(ctx, [text], scope_id=scope_id)
        except EmbeddingUnavailable as error:
            wait = timedelta(minutes=1)
            if isinstance(error, EmbeddingNotConfigured):
                wait = timedelta(minutes=10)
            else:
                on_unavailable()
            now = clock.now()
            if await queue.defer_episode_job(ctx, job, now, now + wait):
                raise JobRescheduled from None
            return None
        return vector

    @worker.job_handler(EMBED_MEMORY)
    async def embed_memory(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Embedding jobs require a tenant")
        owner = background_principal(job.owner_id)
        ctx = with_memberships(owner, await groups.memberships(job.owner_id)).tenant()
        if raw_id := job.payload.get("episode_id"):
            episode_id = UUID(raw_id)
            episode = await episodes.get(ctx, episode_id, include_archived=True)
            if episode is None or episode.owner != Owner.user(job.owner_id):
                return
            text = f"{episode.title}\n{episode.summary}"
            vector = await embed(ctx, job, text, episode.scope_id)
            if vector is None:
                return
            await episodes.store_embedding(ctx, episode_id, vector, clock.now())
            return
        memory_id = UUID(job.payload["memory_id"])
        item = await memory.get(ctx, memory_id)
        if (
            item is None
            or item.status not in ("active", "archived")
            or not can_write(ctx, item.owner)
        ):
            return
        vector = await embed(ctx, job, item.content, item.scope_id)
        if vector is None:
            return
        ctx = with_memberships(owner, await groups.memberships(job.owner_id)).tenant()
        with suppress(MemoryNotFound, MemoryForbidden):
            await memory.store_embedding(
                ctx, memory_id, vector, clock.now(), expected_content=item.content
            )


async def run_embeddings(
    database: Database,
    config: Settings,
    clock: Clock,
    stop: asyncio.Event,
    encoder: LocalEmbedder | None,
) -> None:
    """Index memories and episodes once some model can: a local one or an owner's account."""
    events = PostgresEventLog(database, clock)
    providers = PostgresProviderStore(database, events)
    pause = False

    def rest() -> None:
        nonlocal pause
        pause = True

    try:
        cipher = CredentialCipher(load_data_key(config.secrets_dir))
    except SecretError:
        # This worker was not given the key, so it can only use the local process.
        cipher = None
    async with httpx2.AsyncClient(trust_env=False) as client:
        hosted = (
            None
            if cipher is None
            else OwnerEmbeddings(providers, cipher, clock, config.embedding_model, client)
        )
        gateway = EmbeddingGateway(encoder, PostgresUsageStore(database, events), clock, hosted)
        worker = Worker(PostgresJobQueue(database, kinds=(EMBED_MEMORY,)), clock)
        register_memory_embeddings(worker, database, gateway, clock, rest)
        while not stop.is_set():
            if encoder is None and (hosted is None or not await embedding_accounts_exist(database)):
                await wait_for_work(stop, 30)
                continue
            worked = await worker.run_once()
            if pause:
                # An outage or a spent daily allowance: ask again in a minute, not per job.
                pause = False
                await wait_for_work(stop, 60)
            elif not worked:
                await wait_for_work(stop, 1)


def library_worker(database: Database, config: Settings, clock: Clock) -> Worker:
    kinds = tuple(k for k in LIBRARY_JOBS if k != CONVERT or config.office_preview_enabled)
    queue = PostgresJobQueue(database, kinds=kinds)
    worker = Worker(queue, clock, execution_seconds=900)

    async def copies() -> PostgresLibraryCopies:
        return PostgresLibraryCopies(database)

    # Only the server process reaches devices. Ask it for the file and wait a little.
    objects = library_backend(config, copies, clock, background_tenant, wait_s=60)
    staging = Staging(config.storage_path)
    store = PostgresLibraryStore(database, clock)
    ids = UUID7Source(clock)

    @worker.job_handler(REVISE)
    async def revise(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Revision jobs need a tenant")
        ctx = background_principal(job.owner_id).tenant()
        key = UUID(job.payload["item"])
        async with database.unit_of_work(ctx) as unit:
            async with store.transaction(ctx, write=True, work=unit) as tx:
                try:
                    row = await tx.document(key)
                except Missing:
                    return
                now = clock.now()
                if now < row.updated_at + REVISION_DELAY:
                    await tx.enqueue(revision_job(ctx.user_id, row, followup=True), now)
                    return
                rules = PostgresRuleStore(database, store.events)
                with research_actor(clock, "system"):
                    await rules.bump_revision(ctx, key, now, changed_at=row.updated_at, work=unit)

    @worker.job_handler(CONVERT)
    @worker.job_handler(SNAPSHOT)
    @worker.job_handler(COMPACT)
    @worker.job_handler(EXTRACT)
    @worker.job_handler(PREVIEW)
    @worker.job_handler(PURGE)
    @worker.job_handler(GC)
    async def handle(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Library jobs need a tenant")
        library = Library(
            store,
            objects,
            staging,
            background_principal(job.owner_id).tenant(),
            clock,
            ids,
            config.library_quota_bytes,
        )
        if job.kind == CONVERT:
            await convert(
                library,
                UUID(job.payload["item"]),
                UUID(job.payload["version"]),
                UUID(job.payload["attempt"]),
            )
        elif job.kind == SNAPSHOT:
            with suppress(Missing):
                await Documents(library).retry_snapshot(
                    UUID(job.payload["item"]), int(job.payload["seq"])
                )
        elif job.kind == COMPACT:
            with suppress(Missing):
                await Documents(library).compact(
                    UUID(job.payload["item"]), int(job.payload["start"])
                )
        elif job.kind in (EXTRACT, PREVIEW):
            await library.derive(
                UUID(job.payload["item"]), UUID(job.payload["version"]), preview=job.kind == PREVIEW
            )
        else:
            await library.maintain(purge=job.kind == PURGE)

    return worker


def paper_worker(database: Database, config: Settings, clock: Clock) -> Worker:
    """Parse papers in a bounded child process (m33 §4.1)."""
    worker = Worker(PostgresJobQueue(database, kinds=(PARSE_PAPER,)), clock, execution_seconds=420)
    service = worker_papers(database, config, clock, UUID7Source(clock))

    @worker.job_handler(PARSE_PAPER)
    async def parse(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Paper jobs need a tenant")
        with suppress(PaperNotFound):  # Deleted while it waited.
            ctx, paper = background_principal(job.owner_id).tenant(), UUID(job.payload["paper"])
            await service.parse(ctx, paper)
            await service.prepare(ctx, paper)

    return worker


def import_worker(database: Database, config: Settings, clock: Clock) -> Worker:
    queue = PostgresJobQueue(database, kinds=(PARSE, WRITE, UNDO))
    worker = Worker(queue, clock, execution_seconds=1800)
    ids = UUID7Source(clock)
    store = PostgresImportStore(
        database, PostgresEventLog(database, clock), ids, config.embedding_model
    )

    async def no_devices(_ctx: TenantContext, _run: UUID | None) -> list[LocalCandidate]:
        return []

    local = LocalCompletion(
        no_devices, cpu_url=config.local_model_url, cpu_model=config.local_model
    )

    @worker.job_handler(PARSE)
    @worker.job_handler(WRITE)
    @worker.job_handler(UNDO)
    async def handle(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Import jobs require an owner")
        ctx = background_principal(job.owner_id).tenant()
        candidates = await local.candidates(ctx, None)

        async def generate(prompt: str, transcript: str) -> str:
            request = LocalCompletionRequest(
                messages=[
                    LocalMessage(role="system", content=prompt),
                    LocalMessage(role="user", content=transcript),
                ],
                response_format="json_object",
                max_output_tokens=2048,
            )
            try:
                return (await candidates[0].invoke(request)).content
            except ProviderUnavailable:
                raise ValueError("Local model unavailable") from None

        service = ImportService(
            store, config.storage_path, clock, ids, generate if candidates else None
        )
        await service.run(ctx, job)

    return worker


def evaluation_worker(database: Database, config: Settings, clock: Clock) -> Worker:
    queue = PostgresJobQueue(database, kinds=(EVAL_RUN,))
    worker = Worker(queue, clock, execution_seconds=300)
    evaluations = PostgresEvaluationStore(database)
    reader = PostgresMemoryStore(database, PostgresEventLog(database, clock))
    public = PostgresWeeklyStore(database)

    @worker.job_handler(EVAL_RUN)
    async def evaluate(job: Job) -> None:
        if job.owner_id is None:
            if config.longmemeval_path is None:
                raise ValueError("Public benchmark is not configured")
            await run_weekly(public, job, config.longmemeval_path, rank_sessions, clock)
            return
        owner = background_principal(job.owner_id)
        await run_personal(evaluations, reader, job, owner.tenant(), clock)

    return worker


def channel_worker(
    database: Database, clock: Clock, config: Settings, *, dispatcher: Dispatcher | None = None
) -> Worker:
    worker = Worker(PostgresJobQueue(database, kinds=(SEND, MORNING)), clock)
    if not dispatcher:
        assert database.action_keys
        smtp = SmtpMailer(config) if config.smtp_host else None

        async def mail(address: str, text: str) -> None:
            assert smtp
            await smtp.send(MailMessage(address, "Mantle", text))

        dispatcher = Dispatcher(
            database.action_keys,
            config.public_url or "",
            config.notification_webhook_hosts,
            mail if smtp else None,
        )
    directory = PostgresNightSchedule(database)
    service = DeliveryService(
        PostgresChannelStore(database, PostgresEventLog(database, clock)),
        dispatcher,
        clock,
        UUID7Source(clock),
    )

    @worker.job_handler(SEND)
    @worker.job_handler(MORNING)
    async def send(job: Job) -> None:
        if job.owner_id and await directory.active(job.owner_id):
            await service.consume(background_principal(job.owner_id).tenant(), job)

    return worker


def inbox_worker(database: Database, clock: Clock) -> Worker:
    worker = Worker(PostgresJobQueue(database, kinds=(DELIVER,)), clock)
    events = PostgresEventLog(database, clock)
    service = Attention(
        PostgresInboxStore(database, events),
        clock,
        UUID7Source(clock),
        external=database.channels_enabled,
    )
    tasks = PostgresTaskStore(database, events)
    bots = PostgresBotStore(database, events)
    messages = PostgresConversationStore(database, events)
    access = PostgresDeviceAccessStore(database)

    @worker.job_handler(DELIVER)
    async def deliver(job: Job) -> None:
        if not job.owner_id:
            raise ValueError("Missing delivery owner")
        ctx = background_principal(job.owner_id).tenant()
        text = (
            await PostgresWorkflowStore(database, events).notice(ctx, UUID(job.payload["target"]))
            if job.payload.get("source") == "workflow"
            else None
        )
        if await service.consume(
            ctx,
            job,
            workflow_text=text,
            tasks=tasks,
            bots=bots,
            conversations=messages,
            access=access,
        ):
            raise JobHandled

    return worker


def night_worker(database: Database, config: Settings, clock: Clock) -> Worker:
    queue = PostgresJobQueue(database, kinds=(SCHEDULE, NIGHTLY, EXPIRE_QUESTIONS))
    worker = Worker(queue, clock, execution_seconds=900)
    directory = PostgresNightSchedule(database)
    events = PostgresEventLog(database, clock)
    store = PostgresNightStore(database, events, UUID7Source(clock))
    providers = PostgresProviderStore(database, events)

    @worker.job_handler(SCHEDULE)
    async def schedule(job: Job) -> None:
        await schedule_nights(directory, queue, job, clock)

    @worker.job_handler(NIGHTLY)
    @worker.job_handler(EXPIRE_QUESTIONS)
    async def run(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Memory maintenance requires a tenant")
        if await directory.active(job.owner_id):
            ctx = background_principal(job.owner_id).tenant()
            model = config.embedding_model if config.embedding_socket else None
            if job.kind == NIGHTLY and model is None:
                if any(map(can_embed, await providers.list_accounts(ctx))):
                    model = config.embedding_model
            await maintain(store, ctx, job, clock, model)

    return worker


async def _timer_batch(active: TriggerLeader, engine: TriggerEngine) -> int:
    """Interleave owners, and keep polling while an earlier owner is stalled."""
    slots = asyncio.Semaphore(8)
    running: dict[UUID, asyncio.Task[None]] = {}
    started: set[UUID] = set()

    async def issue(user: UUID, keys: list[UUID]) -> None:
        ctx = background_principal(user).tenant()
        for key in keys:
            async with slots:
                await engine.tick(ctx, key)

    # One ordered queue per owner. Don't relinquish the advisory lock while a
    # child transaction is still live, even on cancellation or a failed batch.
    async with asyncio.TaskGroup() as group:
        while True:
            queues: dict[UUID, list[UUID]] = {}
            for user, key in await active.due(engine.clock.now()):
                if user in running or key in started:
                    continue
                queues.setdefault(user, []).append(key)
                started.add(key)
            for user, keys in queues.items():
                running[user] = group.create_task(issue(user, keys))
            if not running:
                break
            await asyncio.wait(running.values(), timeout=0.15)
            running = {user: task for user, task in running.items() if not task.done()}
            if not running:
                break
    return len(started)


async def trigger_batch(
    locks: Database, db: Database, engine: TriggerEngine, *, timers: bool
) -> int:
    """Advance only after every owner transaction committed. Replay is safe after a crash."""
    async with leader(locks, 11 if timers else 10) as active:
        if active is None:
            return 0
        if timers:
            return await _timer_batch(active, engine)
        page = await PostgresOutbox(db).events_since(await active.position(), limit=250)
        grouped: dict[tuple[UUID, str], list[Trigger]] = {}
        for stream in page:
            event = stream.event
            if event.owner.kind != "user" or event.type.startswith(("notification.", "trigger.")):
                continue
            ctx = background_principal(event.owner.id).tenant()
            group = (event.owner.id, event.type)
            if group not in grouped:
                grouped[group] = await engine.subscriptions(ctx, event.type)
            if grouped[group] or (
                event.type == "task.updated"
                and event.payload.get("status") in ("done", "failed", "cancelled")
            ):
                await engine.on_event(ctx, event, subscriptions=grouped[group])
        if page:
            await active.advance(page[-1].position)
        return len(page)


def workflow_worker(db: Database, clock: Clock) -> Worker:
    worker = Worker(PostgresJobQueue(db, kinds=(WAKE, EXHAUSTED)), clock)
    events = PostgresEventLog(db, clock)
    engine = WorkflowEngine(
        PostgresWorkflowStore(db, events),
        PostgresTaskStore(db, events),
        PostgresBotStore(db, events),
        clock,
        UUID7Source(clock),
    )

    @worker.job_handler(EXHAUSTED)
    @worker.job_handler(WAKE)
    async def advance(job: Job) -> None:
        if not job.owner_id:
            raise ValueError("Workflow wake requires an owner")
        await engine.advance(
            background_principal(job.owner_id).tenant(),
            UUID(job.payload["run_id"]),
            int(job.payload["revision"]),
            exhausted=job.kind == EXHAUSTED,
        )

    return worker


async def run_triggers(db: Database, dsn: str, clock: Clock, stop: asyncio.Event) -> None:
    events = PostgresEventLog(db, clock)
    engine = TriggerEngine(
        PostgresTriggerStore(db, events),
        PostgresTaskStore(db, events),
        PostgresBotStore(db, events),
        clock,
        UUID7Source(clock),
        workspaces=PostgresWorkspaceStore(db),
    )
    # Never consume a connection from the owner's pool to hold a leader lock,
    # even when the application is configured with only one connection.
    locks = await Database.open(dsn, min_size=0, max_size=3)
    workflows = workflow_worker(db, clock)

    async def wake_workflows() -> None:
        while not stop.is_set():
            async with leader(locks, 12) as held:
                processed = 0
                if held:
                    processed = await workflows.run_once()
                    processed += await held.recover_workflows(clock.now())
            if not processed:
                await wait_for_work(stop, 0.25)

    async def follow(timers: bool) -> None:
        while not stop.is_set():
            try:
                processed = await trigger_batch(locks, db, engine, timers=timers)
            except CONNECTION_ERRORS:
                raise
            except Exception as error:  # noqa: BLE001 - don't terminate unrelated workers.
                _LOGGER.warning("Trigger batch interrupted (%s)", type(error).__name__)
                await wait_for_work(stop, 1)
                continue
            if not processed:
                await wait_for_work(stop, 0.5 if timers else 0.15)

    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(follow(False))
            group.create_task(follow(True))
            group.create_task(wake_workflows())
    finally:
        await locks.close()


async def _background(worker: Worker, stop: asyncio.Event) -> None:
    while not stop.is_set():
        if not await worker.run_once():
            await wait_for_work(stop, 1)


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
            if context_enabled:
                kinds.append(PURGE_CONTEXT)
            queue = PostgresJobQueue(database, kinds=tuple(kinds))
            auth = PostgresAuthStore(database)
            closure = PostgresAccountClosure(database, PostgresEventLog(database, clock))
            worker = Worker(queue, clock)

            @worker.job_handler(PURGE_AUTH)
            async def purge_auth(_job: Job) -> None:
                await auth.purge_expired(clock.now())
                await purge_accounts(closure, backend(config), clock)

            @worker.job_handler(MAINTAIN_EVENTS)
            async def maintain_events(_job: Job) -> None:
                now = clock.now()
                await queue.maintain_event_partitions(now)
                await queue.maintain_memory_access_partitions()
                await queue.purge_completed(now)

            if context_enabled:
                retention = PostgresContextRetention(database)

                @worker.job_handler(PURGE_CONTEXT)
                async def purge_context(_job: Job) -> None:
                    await retention.purge(clock.now())

            try:
                async with asyncio.TaskGroup() as group:
                    if {"m2", "m5"} <= config.features:
                        database.action_keys = load_data_key(config.secrets_dir)
                        group.create_task(
                            run_triggers(database, dsn.get_secret_value(), clock, stop)
                        )
                    if "m2" in config.features:
                        group.create_task(_background(paper_worker(database, config, clock), stop))
                    if {"m2", "m4"} <= config.features:
                        database.inbox_enabled = True
                        if "m5" in config.features:
                            database.channels_enabled = True
                            group.create_task(
                                _background(channel_worker(database, clock, config), stop)
                            )
                        database.action_ids = UUID7Source(clock)
                        group.create_task(_background(inbox_worker(database, clock), stop))
                        group.create_task(
                            _background(library_worker(database, config, clock), stop)
                        )
                    if context_enabled:
                        group.create_task(run_embeddings(database, config, clock, stop, encoder))
                        group.create_task(_background(import_worker(database, config, clock), stop))
                        group.create_task(_background(night_worker(database, config, clock), stop))
                        group.create_task(
                            _background(evaluation_worker(database, config, clock), stop)
                        )
                    group.create_task(
                        run_worker(
                            worker,
                            Timers(
                                queue,
                                clock,
                                context_enabled=context_enabled,
                                public_evaluations=config.longmemeval_path is not None,
                            ),
                            stop,
                        )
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
