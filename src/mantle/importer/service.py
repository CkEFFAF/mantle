"""Consume immutable import checkpoints. External parsing and model work stay outside transactions."""

import asyncio
from pathlib import Path
from uuid import UUID

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.imports_protocol import (
    PARSE,
    UNDO,
    WRITE,
    ImportErrorCode,
    ImportNotFound,
    ImportStore,
    InvalidTransition,
)
from mantle.substrate.jobs_protocol import Job

from .analysis import Generate, analyze
from .files import cleanup, prepare, read_batch, spool


class ImportService:
    def __init__(
        self,
        store: ImportStore,
        storage: Path,
        clock: Clock,
        ids: IdSource,
        generate: Generate | None = None,
    ):
        self._store = store
        self._storage = storage
        self._clock = clock
        self._ids = ids
        self._generate = generate

    async def run(self, ctx: TenantContext, task: Job) -> None:
        if task.owner_id != ctx.user_id:
            raise ValueError("Import owner mismatch")
        job_id = UUID(task.payload["import_id"])
        version = int(task.payload["version"])
        try:
            current = await self._store.get(ctx, job_id)
            job = current.job
            if job.version != version:
                # A crash can occur after committing the preview but before unlinking.
                if task.kind == PARSE and job.status not in ("uploaded", "parsing"):
                    spool(self._storage, job_id).unlink(missing_ok=True)
                return
            if task.kind == PARSE and job.status in ("uploaded", "parsing"):
                preview = await asyncio.to_thread(
                    prepare,
                    self._storage,
                    job_id,
                    current.digest,
                    job.created_at,
                    self._ids(),
                    self._generate is not None,
                )
                await self._store.parsed(ctx, job_id, version, preview, self._clock.now())
                spool(self._storage, job_id).unlink(missing_ok=True)
            elif task.kind == WRITE and job.status in ("sampling", "importing"):
                batch, offset, done = await asyncio.to_thread(
                    read_batch, self._storage, current, self._generate is not None
                )
                items = [await analyze(item, self._clock.now(), self._generate) for item in batch]
                await self._store.apply(
                    ctx, job_id, version, items, offset, done, self._clock.now()
                )
            elif task.kind == UNDO:
                if job.status == "undoing":
                    await self._store.undo_batch(ctx, job_id, version, self._clock.now())
                elif job.status in ("cancelled", "failed", "done", "undone"):
                    await asyncio.to_thread(cleanup, self._storage, job_id)
        except (ImportNotFound, InvalidTransition):
            # Cancellation or a competing lease won the version check.
            try:
                fresh = await self._store.get(ctx, job_id)
            except ImportNotFound:
                return
            if fresh.job.status in ("cancelled", "failed", "done", "undone", "undoing"):
                await asyncio.to_thread(cleanup, self._storage, job_id)
        except ImportErrorCode as exc:
            await self._store.fail(ctx, job_id, version, str(exc), self._clock.now())
        except Exception as exc:
            if task.kind == PARSE and isinstance(exc, ValueError):
                await self._store.fail(ctx, job_id, version, "invalid_archive", self._clock.now())
                return
            if task.attempts >= task.max_attempts:
                # Make a failed batch resumable through the public undo operation.
                # Cleanup-only jobs must not turn completed imports into failures.
                fresh = await self._store.get(ctx, job_id)
                if fresh.job.version == version and fresh.job.status in (
                    "uploaded",
                    "parsing",
                    "sampling",
                    "importing",
                    "undoing",
                ):
                    code = "undo_failed" if task.kind == UNDO else "worker_failed"
                    await self._store.fail(ctx, job_id, version, code, self._clock.now())
            raise
