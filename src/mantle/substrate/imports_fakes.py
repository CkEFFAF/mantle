"""Executable import state machine for contract and service tests."""

from datetime import datetime
from uuid import UUID

from mantle.core.ids import UUID7Source
from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext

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
from .jobs_fakes import InMemoryJobQueue


class InMemoryImportStore:
    def __init__(self, queue: InMemoryJobQueue, ids: IdSource | None = None):
        self._ids = ids or UUID7Source()
        self._preferences: dict[tuple[UUID, str, str], set[UUID]] = {}
        self._review: dict[tuple[UUID, UUID], list[ReviewMemory]] = {}
        self._jobs: dict[tuple[UUID, UUID], Checkpoint] = {}
        self._queue = queue
        self.projects: set[tuple[UUID, str]] = set()
        self.output: dict[tuple[UUID, UUID], list[Prepared]] = {}

    async def _put(
        self, ctx: TenantContext, old: Checkpoint, job: ImportJob, offset: int | None = None
    ) -> None:
        self._jobs[ctx.user_id, job.id] = Checkpoint(
            job, old.digest, old.offset if offset is None else offset
        )
        if draft := scheduled(ctx.user_id, job, job.updated_at):
            await self._queue.enqueue(draft, job.updated_at)

    async def get(self, ctx: TenantContext, job_id: UUID) -> Checkpoint:
        try:
            return self._jobs[ctx.user_id, job_id]
        except KeyError:
            raise ImportNotFound from None

    async def _check(self, ctx: TenantContext, job_id: UUID, version: int) -> Checkpoint:
        old = await self.get(ctx, job_id)
        if old.job.version != version:
            raise InvalidTransition
        return old

    async def review(
        self, ctx: TenantContext, job_id: UUID, request: ReviewRequest, now: datetime
    ) -> list[ReviewMemory]:
        keys = request.for_job(await self.get(ctx, job_id))
        found = [
            entry
            for entry in self._review.get((ctx.user_id, job_id), [])
            if entry.original_id in keys
        ]
        if len({entry.original_id for entry in found}) != len(found):
            raise InvalidTransition
        return sorted(
            (entry for entry in found if entry.matches(keys)), key=lambda x: x.original_id
        )

    async def recent(self, ctx: TenantContext) -> list[ImportJob]:
        found = [x.job for (owner, _), x in self._jobs.items() if owner == ctx.user_id]
        return sorted(found, key=lambda x: (x.updated_at, x.id), reverse=True)[:20]

    async def create(
        self, ctx: TenantContext, job_id: UUID, digest: str, now: datetime
    ) -> ImportJob:
        for (owner, _), value in self._jobs.items():
            if owner == ctx.user_id and value.digest == digest and value.job.status != "undone":
                return value.job
        if (ctx.user_id, job_id) in self._jobs:
            raise ImportNotFound
        job = ImportJob(id=job_id, version=1, status="uploaded", created_at=now, updated_at=now)
        await self._put(ctx, Checkpoint(job, digest), job)
        return job

    async def change(
        self,
        ctx: TenantContext,
        job_id: UUID,
        version: int,
        action: ImportAction,
        options: MappingOptions | None,
        now: datetime,
    ) -> ImportJob:
        old = await self._check(ctx, job_id, version)
        job = next_step(old.job, version, action, options, now)
        if job.options and any(
            (ctx.user_id, scope) not in self.projects for scope in job.options.projects.values()
        ):
            raise ImportNotFound
        await self._put(ctx, old, job)
        return job

    async def parsed(
        self, ctx: TenantContext, job_id: UUID, version: int, preview: Preview, now: datetime
    ) -> None:
        old = await self._check(ctx, job_id, version)
        await self._put(ctx, old, parsed_job(old.job, preview, now))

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
        old = await self._check(ctx, job_id, version)
        if (
            offset < old.offset
            or (offset == old.offset and (items or not finished))
            or sum(len(i.entity.messages) for i in items) > BATCH
        ):
            raise InvalidTransition
        if old.job.options and any(
            (ctx.user_id, scope) not in self.projects for scope in old.job.options.projects.values()
        ):
            await self.fail(ctx, job_id, version, "invalid_project", now)
            return
        if old.job.status not in ("importing", "sampling") or old.job.options is None:
            raise InvalidTransition
        created = 0
        root = f"user:{ctx.user_id}"
        rows = self._review.setdefault((ctx.user_id, job_id), [])
        for item in items:
            scope = old.job.options.projects.get(item.entity.project or "", root)
            for fact in item.facts:
                if fact.kind == "preference" and not fact.expired:
                    sources = self._preferences.setdefault(
                        (ctx.user_id, scope, fact.text.lower()), set()
                    )
                    existing = bool(sources)
                    sources.add(job_id)
                    if existing:
                        continue
                created += 1
                if item.entity.kind == "memory" and scope == root and not fact.expired:
                    rows.append(
                        ReviewMemory(
                            original_id=fact.original_id,
                            memory_id=self._ids(),
                            content=fact.text,
                            version=1,
                        )
                    )
        job = applied_job(old.job, items, created, finished, now)
        self.output.setdefault((ctx.user_id, job_id), []).extend(items)
        await self._put(ctx, old, job, offset)

    async def fail(
        self, ctx: TenantContext, job_id: UUID, version: int, code: str, now: datetime
    ) -> None:
        old = await self._check(ctx, job_id, version)
        if old.job.status not in ("uploaded", "parsing", "importing", "sampling", "undoing"):
            raise InvalidTransition
        new = old.job.model_copy(
            update={
                "status": "failed",
                "error_code": code,
                "version": version + 1,
                "updated_at": now,
                "options": None,
                "preview": None,
            }
        )
        await self._put(ctx, old, new)

    async def undo_batch(
        self, ctx: TenantContext, job_id: UUID, version: int, now: datetime
    ) -> None:
        old = await self._check(ctx, job_id, version)
        if old.job.status != "undoing":
            raise InvalidTransition
        self.output.pop((ctx.user_id, job_id), None)
        self._review.pop((ctx.user_id, job_id), None)
        for key, sources in list(self._preferences.items()):
            if key[0] == ctx.user_id:
                sources.discard(job_id)
                if not sources:
                    del self._preferences[key]
        job = old.job.model_copy(
            update={
                "status": "undone",
                "updated_at": now,
                "version": version + 1,
                "error_code": None,
            }
        )
        await self._put(ctx, old, job)
