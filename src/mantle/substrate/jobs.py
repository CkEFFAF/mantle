"""Invoke the queue's definer functions as the application role."""

from datetime import datetime

from mantle.core.tenancy import TenantContext

from .database import Connection, Database, DatabaseUnitOfWork
from .jobs_protocol import Job, JobDraft, JobHealth, Lane, validate_claim, validate_error
from .protocol import InvalidUnitOfWork, UnitOfWork


class PostgresJobQueue:
    def __init__(self, database: Database, *, kinds: tuple[str, ...] | None = None) -> None:
        self._database = database
        self._kinds = kinds

    async def enqueue(
        self, draft: JobDraft, now: datetime, *, work: DatabaseUnitOfWork | None = None
    ) -> int:
        if work is not None:
            tenant = work.tenant
            if tenant is None or draft.owner_id != tenant.user_id:
                raise InvalidUnitOfWork("A tenant job must use its owner's transaction")
            return await self._enqueue(work.connection_for(self._database, tenant), draft, now)
        async with self._database.unscoped_transaction() as connection:
            return await self._enqueue(connection, draft, now)

    async def _enqueue(self, connection: Connection, draft: JobDraft, now: datetime) -> int:
        row_id = await connection.fetchval(
            "SELECT admin.enqueue($1, $2, $3, $4::jsonb, $5, $6, $7, $8, $9)",
            draft.lane,
            draft.kind,
            draft.owner_id,
            draft.payload,
            draft.priority,
            draft.run_after,
            draft.max_attempts,
            draft.idempotency_key,
            now,
        )
        return int(row_id)

    async def enqueue_summary(
        self, ctx: TenantContext, draft: JobDraft, now: datetime, *, work: UnitOfWork | None = None
    ) -> int:
        if draft.owner_id != ctx.user_id or draft.kind != "conversation.summarize":
            raise InvalidUnitOfWork("A summary job must use its owner's transaction")
        async with self._database.unit_of_work(ctx, work) as unit:
            connection = unit.connection_for(self._database, ctx)
            # A fresh job ID keeps any expired claimant from completing the replacement.
            await connection.execute(
                "SELECT admin.clear_finished_summary_job($1, $2, $3)",
                draft.idempotency_key,
                now,
                draft.payload.get("kind") == "manual",
            )
            return await self._enqueue(connection, draft, now)

    async def claim(self, lane: Lane, limit: int, lease_seconds: int, now: datetime) -> list[Job]:
        validate_claim(lane, limit, lease_seconds)
        async with self._database.unscoped_transaction() as connection:
            if self._kinds is None:
                rows = await connection.fetch(
                    "SELECT * FROM admin.claim_jobs($1, $2, $3, $4)",
                    lane,
                    limit,
                    lease_seconds,
                    now,
                )
            else:
                rows = await connection.fetch(
                    "SELECT * FROM admin.claim_jobs_for($1, $2, $3, $4, $5)",
                    lane,
                    limit,
                    lease_seconds,
                    now,
                    self._kinds,
                )
        return [Job(**dict(row)) for row in rows]

    async def complete(self, job: Job, now: datetime) -> bool:
        async with self._database.unscoped_transaction() as connection:
            return bool(
                await connection.fetchval(
                    "SELECT admin.complete_job($1, $2, $3)", job.id, job.attempts, now
                )
            )

    async def defer_summary(
        self, ctx: TenantContext, job: Job, now: datetime, run_after: datetime
    ) -> bool:
        if job.owner_id != ctx.user_id or job.kind != "conversation.summarize":
            raise InvalidUnitOfWork("A summary job must use its owner's transaction")
        async with self._database.unit_of_work(ctx, None) as unit:
            connection = unit.connection_for(self._database, ctx)
            if not await connection.fetchval(
                "SELECT admin.complete_job($1, $2, $3)", job.id, job.attempts, now
            ):
                return False
            draft = JobDraft(
                job.lane,
                job.kind,
                run_after,
                job.idempotency_key,
                ctx.user_id,
                job.payload,
                priority=job.priority,
                max_attempts=job.max_attempts - job.attempts + 1,
            )
            await self.enqueue_summary(ctx, draft, now, work=unit)
            return True

    async def fail(self, job: Job, code: str, retry_at: datetime, now: datetime) -> bool:
        validate_error(code)
        async with self._database.unscoped_transaction() as connection:
            return bool(
                await connection.fetchval(
                    "SELECT admin.fail_job($1, $2, $3, $4, $5)",
                    job.id,
                    job.attempts,
                    code,
                    retry_at,
                    now,
                )
            )

    async def defer_episode_job(
        self, ctx: TenantContext, job: Job, now: datetime, run_after: datetime
    ) -> bool:
        if job.owner_id != ctx.user_id:
            raise InvalidUnitOfWork("An episode job must use its owner's transaction")
        async with self._database.tenant_transaction(ctx) as conn:
            return bool(
                await conn.fetchval(
                    "SELECT admin.defer_episode_job($1, $2, $3, $4)",
                    job.id,
                    job.attempts,
                    now,
                    run_after,
                )
            )

    async def health(self, now: datetime) -> JobHealth:
        async with self._database.unscoped_transaction() as connection:
            row = await connection.fetchrow("SELECT * FROM admin.job_health($1)", now)
        assert row is not None
        return JobHealth(**dict(row))

    async def purge_completed(self, now: datetime) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute("SELECT admin.purge_completed_jobs($1)", now)

    async def maintain_event_partitions(self, now: datetime) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute("SELECT admin.maintain_event_partitions($1)", now)

    async def maintain_memory_access_partitions(self) -> None:
        async with self._database.unscoped_transaction() as connection:
            await connection.execute("SELECT admin.maintain_memory_access_partitions()")
