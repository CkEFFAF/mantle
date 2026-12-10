"""An in-memory job queue with the same claim and fencing rules as PostgreSQL."""

from asyncio import Lock
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import count
from uuid import UUID

from .jobs_protocol import Job, JobDraft, JobHealth, Lane, validate_claim, validate_error

_CLAIM_WINDOW = 1000


def _locked(job: Job, now: datetime) -> bool:
    return job.locked_until is not None and job.locked_until > now


class InMemoryJobQueue:
    def __init__(self) -> None:
        self._guard = Lock()
        self._ids = count(1)
        self._jobs: dict[int, Job] = {}
        self._keys: dict[str, int] = {}

    async def enqueue(self, draft: JobDraft, now: datetime) -> int:
        async with self._guard:
            if (existing := self._keys.get(draft.idempotency_key)) is not None:
                return existing
            job_id = next(self._ids)
            self._jobs[job_id] = Job(
                job_id,
                draft.lane,
                draft.kind,
                draft.owner_id,
                dict(draft.payload),
                draft.priority,
                draft.run_after,
                0,
                draft.max_attempts,
                draft.idempotency_key,
                None,
                None,
                now,
                None,
            )
            self._keys[draft.idempotency_key] = job_id
            return job_id

    async def claim(self, lane: Lane, limit: int, lease_seconds: int, now: datetime) -> list[Job]:
        validate_claim(lane, limit, lease_seconds)
        async with self._guard:
            due: list[Job] = []
            for row in self._jobs.values():
                if (
                    row.lane != lane
                    or row.kind in ("conversation.route", "conversation.summarize")
                    or row.completed_at is not None
                    or _locked(row, now)
                ):
                    continue
                if row.attempts >= row.max_attempts:
                    if row.locked_until is not None:
                        self._jobs[row.id] = replace(
                            row, locked_until=None, last_error_code="lease_expired"
                        )
                elif row.run_after <= now:
                    due.append(row)
            due.sort(key=lambda row: (row.run_after, -row.priority, row.id))
            candidates = due[:_CLAIM_WINDOW]
            candidates.sort(key=lambda row: (-row.priority, row.run_after, row.id))
            turns: defaultdict[UUID | None, int] = defaultdict(int)
            fair_order: list[tuple[int, int, Job]] = []
            for index, row in enumerate(candidates):
                turns[row.owner_id] += 1
                fair_order.append((turns[row.owner_id], index, row))
            fair_order.sort()
            claimed: list[Job] = []
            for _, _, row in fair_order[:limit]:
                updated = replace(
                    row,
                    attempts=row.attempts + 1,
                    locked_until=now + timedelta(seconds=lease_seconds),
                    last_error_code="lease_expired" if row.locked_until else row.last_error_code,
                )
                self._jobs[row.id] = updated
                claimed.append(replace(updated, payload=dict(updated.payload)))
            return claimed

    async def complete(self, job: Job, now: datetime) -> bool:
        async with self._guard:
            row = self._jobs.get(job.id)
            if row is None or row.attempts != job.attempts or not _locked(row, now):
                return False
            self._jobs[row.id] = replace(
                row, completed_at=now, locked_until=None, last_error_code=None
            )
            return True

    async def fail(self, job: Job, code: str, retry_at: datetime, now: datetime) -> bool:
        validate_error(code)
        async with self._guard:
            row = self._jobs.get(job.id)
            if row is None or row.attempts != job.attempts or not _locked(row, now):
                return False
            self._jobs[row.id] = replace(
                row, locked_until=None, last_error_code=code, run_after=max(retry_at, now)
            )
            return True

    async def health(self, now: datetime) -> JobHealth:
        async with self._guard:
            rows = [row for row in self._jobs.values() if row.completed_at is None]
            return JobHealth(
                queued=sum(
                    not _locked(row, now) and row.attempts < row.max_attempts for row in rows
                ),
                running=sum(_locked(row, now) for row in rows),
                dead_letters=sum(
                    not _locked(row, now) and row.attempts == row.max_attempts for row in rows
                ),
            )

    async def purge_completed(self, now: datetime) -> None:
        cutoff = now - timedelta(days=7)
        async with self._guard:
            expired = [
                row
                for row in self._jobs.values()
                if row.completed_at is not None and row.completed_at < cutoff
            ]
            for row in expired:
                del self._keys[row.idempotency_key]
                del self._jobs[row.id]
