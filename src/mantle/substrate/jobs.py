"""Invoke the queue's definer functions as the application role."""

from datetime import datetime

from .database import Database
from .jobs_protocol import Job, JobDraft, JobHealth, Lane, validate_claim, validate_error


class PostgresJobQueue:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def enqueue(self, draft: JobDraft, now: datetime) -> int:
        async with self._database.unscoped_transaction() as connection:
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

    async def claim(self, lane: Lane, limit: int, lease_seconds: int, now: datetime) -> list[Job]:
        validate_claim(lane, limit, lease_seconds)
        async with self._database.unscoped_transaction() as connection:
            rows = await connection.fetch(
                "SELECT * FROM admin.claim_jobs($1, $2, $3, $4)", lane, limit, lease_seconds, now
            )
        return [Job(**dict(row)) for row in rows]

    async def complete(self, job: Job, now: datetime) -> bool:
        async with self._database.unscoped_transaction() as connection:
            return bool(
                await connection.fetchval(
                    "SELECT admin.complete_job($1, $2, $3)", job.id, job.attempts, now
                )
            )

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
