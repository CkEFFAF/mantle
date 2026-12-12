"""PostgreSQL checkpoints, transactionally coupled import output and background jobs."""

from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext

from .database import Connection, Database, DatabaseUnitOfWork
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .import_rows import ImportRows
from .imports_protocol import (
    BATCH,
    Checkpoint,
    ImportAction,
    ImportJob,
    ImportNotFound,
    InvalidTransition,
    MappingOptions,
    Prepared,
    Preview,
    ReviewMemory,
    ReviewRequest,
    applied_job,
    next_step,
    parsed_job,
    scheduled,
)
from .jobs import PostgresJobQueue
from .protocol import Owner
from .registry import tenant_query

_CREATE = """
    INSERT INTO public.import_jobs
       (owner_kind,owner_id,id,source_path,source_sha256,status,created_at,updated_at)
    VALUES ('user',$1,$2,$3,$4,'uploaded',$5,$5)
    ON CONFLICT DO NOTHING RETURNING *
"""
_EXISTING = """
    SELECT * FROM public.import_jobs WHERE owner_kind='user' AND owner_id=$1 AND source_sha256=$2
        AND status <> 'undone' FOR SHARE
"""
_GET = "SELECT * FROM public.import_jobs WHERE owner_kind='user' AND owner_id=$1 AND id=$2"
_LOCK = _GET + " FOR UPDATE"
_REVIEW_LOCK = _GET + " FOR SHARE"
_REVIEW = """
    SELECT s.original_id,m.id AS memory_id,m.content,m.version
    FROM public.import_memory_sources s
    JOIN public.memory_items m ON m.owner_id=s.owner_id AND m.owner_kind=s.owner_kind
        AND m.id=s.memory_id
    WHERE s.owner_id=$1 AND s.owner_kind='user' AND s.job_id=$2 AND s.episode_id IS NULL
        AND s.message_id IS NULL AND s.original_id=ANY($3::text[])
        AND m.status='active' AND m.tier='tentative' AND m.trust='untrusted'
        AND m.provenance->>'kind'='import' AND m.provenance ? 'import_job_id'
        AND m.provenance->>'import_job_id'=s.job_id::text
        AND m.provenance->>'original_id'=s.original_id AND m.version=1
        AND m.scope_id='user:' || s.owner_id::text
        AND (m.valid_until IS NULL OR m.valid_until>$4)
    ORDER BY s.original_id LIMIT 21
"""
_SAVE = """
    UPDATE public.import_jobs SET status=$3, version=$4, updated_at=$5, progress=$6, stats=$7,
        options=$8,preview=$9,recipe=coalesce($10,recipe),error_code=$11
    WHERE owner_kind='user' AND owner_id=$1 AND id=$2
"""
_SCOPE = """
    SELECT id FROM public.scopes WHERE owner_id=$1 AND owner_kind='user' AND kind='project'
        AND status='active' AND id=ANY($2::text[]) FOR SHARE
"""
_RECENT = """
    SELECT * FROM public.import_jobs WHERE owner_kind='user' AND owner_id=$1
      ORDER BY updated_at DESC,id DESC LIMIT 20
"""


def _checkpoint(row: asyncpg.Record | None) -> Checkpoint:
    if row is None:
        raise ImportNotFound
    job = ImportJob.model_validate({key: row[key] for key in ImportJob.model_fields})
    return Checkpoint(job, row["source_sha256"], int(row["progress"].get("offset", 0)))


class PostgresImportStore:
    def __init__(
        self,
        database: Database,
        events: PostgresEventLog,
        ids: IdSource,
        embedding_model: str | None = None,
    ):
        self._db = database
        self._events = events
        self._queue = PostgresJobQueue(database)
        self._rows = ImportRows(database, events, ids, embedding_model)

    async def _notify(
        self, ctx: TenantContext, unit: DatabaseUnitOfWork, job: ImportJob, *, changed: bool
    ) -> None:
        task = scheduled(ctx.user_id, job, job.updated_at)
        if task:
            await self._queue.enqueue(task, job.updated_at, work=unit)
        if changed:
            created = job.status == "uploaded"
            await self._events.append(
                ctx,
                EventDraft(
                    Owner.user(ctx.user_id),
                    EventActor("user", ctx.user_id, "session")
                    if created
                    else EventActor("system", None, "internal"),
                    "import.created" if created else "import.status_changed",
                    {"import_id": str(job.id), "status": job.status},
                ),
                uow=unit,
            )

    async def _lock(
        self, ctx: TenantContext, unit: DatabaseUnitOfWork, job_id: UUID, version: int
    ) -> Checkpoint:
        current = _checkpoint(
            await unit.connection_for(self._db, ctx).fetchrow(_LOCK, ctx.user_id, job_id)
        )
        if current.job.version != version:
            raise InvalidTransition
        return current

    async def _save(
        self,
        ctx: TenantContext,
        unit: DatabaseUnitOfWork,
        current: Checkpoint,
        new: ImportJob,
        offset: int | None = None,
    ) -> None:
        conn = unit.connection_for(self._db, ctx)
        await conn.execute(
            _SAVE,
            ctx.user_id,
            new.id,
            new.status,
            new.version,
            new.updated_at,
            {"offset": current.offset if offset is None else offset},
            new.stats.model_dump(mode="json"),
            new.options.model_dump(mode="json") if new.options else None,
            new.preview.model_dump(mode="json") if new.preview else None,
            new.preview.recipe if new.preview else None,
            new.error_code,
        )
        await self._notify(ctx, unit, new, changed=current.job.status != new.status)

    @tenant_query
    async def create(
        self, ctx: TenantContext, job_id: UUID, digest: str, now: datetime
    ) -> ImportJob:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            row = await conn.fetchrow(_CREATE, ctx.user_id, job_id, f"{job_id}.upload", digest, now)
            if row is None:
                return _checkpoint(await conn.fetchrow(_EXISTING, ctx.user_id, digest)).job
            result = _checkpoint(row).job
            await self._notify(ctx, unit, result, changed=True)
            return result

    @tenant_query
    async def get(self, ctx: TenantContext, job_id: UUID) -> Checkpoint:
        async with self._db.tenant_transaction(ctx) as conn:
            return _checkpoint(await conn.fetchrow(_GET, ctx.user_id, job_id))

    @tenant_query
    async def review(
        self, ctx: TenantContext, job_id: UUID, request: ReviewRequest, now: datetime
    ) -> list[ReviewMemory]:
        async with self._db.tenant_transaction(ctx) as conn:
            current = _checkpoint(await conn.fetchrow(_REVIEW_LOCK, ctx.user_id, job_id))
            keys = request.for_job(current)
            if not keys:
                return []
            rows = await conn.fetch(_REVIEW, ctx.user_id, job_id, list(keys), now)
            if len({row["original_id"] for row in rows}) != len(rows):
                raise InvalidTransition
            items = (ReviewMemory(**dict(row)) for row in rows)
            return [item for item in items if item.matches(keys)]

    @tenant_query
    async def recent(self, ctx: TenantContext) -> list[ImportJob]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_checkpoint(row).job for row in await conn.fetch(_RECENT, ctx.user_id)]

    @staticmethod
    async def _verify(conn: Connection, ctx: TenantContext, options: MappingOptions | None) -> None:
        if options and options.projects:
            ids = set(options.projects.values())
            rows = await conn.fetch(_SCOPE, ctx.user_id, sorted(ids))
            if {row["id"] for row in rows} != ids:
                raise ImportNotFound

    @tenant_query
    async def change(
        self,
        ctx: TenantContext,
        job_id: UUID,
        version: int,
        action: ImportAction,
        options: MappingOptions | None,
        now: datetime,
    ) -> ImportJob:
        async with self._db.unit_of_work(ctx) as unit:
            old = await self._lock(ctx, unit, job_id, version)
            result = next_step(old.job, version, action, options, now)
            await self._verify(unit.connection_for(self._db, ctx), ctx, result.options)
            await self._save(ctx, unit, old, result)
            return result

    @tenant_query
    async def parsed(
        self, ctx: TenantContext, job_id: UUID, version: int, preview: Preview, now: datetime
    ) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            old = await self._lock(ctx, unit, job_id, version)
            await self._save(ctx, unit, old, parsed_job(old.job, preview, now))

    @tenant_query
    async def apply(
        self,
        ctx: TenantContext,
        job_id: UUID,
        version: int,
        items: list[Prepared],
        offset: int,
        finished: bool,
        now: datetime,
    ) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            old = await self._lock(ctx, unit, job_id, version)
            if (
                old.job.status not in ("importing", "sampling")
                or offset < old.offset
                or (offset == old.offset and (not finished or items))
                or sum(len(x.entity.messages) for x in items) > BATCH
            ):
                raise InvalidTransition
            try:
                await self._verify(unit.connection_for(self._db, ctx), ctx, old.job.options)
            except ImportNotFound:
                await self._save(ctx, unit, old, _failed(old.job, "invalid_project", now))
                return
            created = await self._rows.write(ctx, unit, old.job, items, now)
            await self._save(
                ctx, unit, old, applied_job(old.job, items, created, finished, now), offset
            )

    @tenant_query
    async def fail(
        self, ctx: TenantContext, job_id: UUID, version: int, code: str, now: datetime
    ) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            old = await self._lock(ctx, unit, job_id, version)
            if old.job.status not in ("uploaded", "parsing", "importing", "sampling", "undoing"):
                raise InvalidTransition
            await self._save(ctx, unit, old, _failed(old.job, code, now))

    @tenant_query
    async def undo_batch(
        self, ctx: TenantContext, job_id: UUID, version: int, now: datetime
    ) -> None:
        async with self._db.unit_of_work(ctx) as unit:
            old = await self._lock(ctx, unit, job_id, version)
            if old.job.status != "undoing":
                raise InvalidTransition
            complete = await self._rows.undo(ctx, unit, job_id, now)
            new = old.job.model_copy(
                update={
                    "status": "undone" if complete else "undoing",
                    "version": version + 1,
                    "updated_at": now,
                    "error_code": None,
                }
            )
            await self._save(ctx, unit, old, new)


def _failed(job: ImportJob, code: str, now: datetime) -> ImportJob:
    return job.model_copy(
        update={
            "status": "failed",
            "version": job.version + 1,
            "updated_at": now,
            "preview": None,
            "options": None,
            "error_code": code,
        }
    )
