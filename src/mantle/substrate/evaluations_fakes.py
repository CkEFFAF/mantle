"""Personal evaluation contract implementation for in-process tests."""

from dataclasses import replace
from datetime import date, datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .evaluations_protocol import (
    BATCH_SIZE,
    EvaluationCase,
    EvaluationMetrics,
    EvaluationPage,
    EvaluationRun,
    EvaluationSignals,
    Trigger,
    WeeklyScore,
    evaluation_job,
    nightly_job,
)
from .jobs_fakes import InMemoryJobQueue
from .jobs_protocol import Job
from .memory_protocol import MemoryStore
from .protocol import Owner, UnitOfWork


class InMemoryEvaluationStore:
    def __init__(self, memory: MemoryStore, jobs: InMemoryJobQueue) -> None:
        self._memory = memory
        self._jobs = jobs
        self._cases: dict[tuple[UUID, UUID], EvaluationCase] = {}
        self._runs: dict[tuple[UUID, UUID], tuple[EvaluationRun, UUID | None]] = {}
        self.online: dict[UUID, EvaluationSignals] = {}

    async def signals(self, ctx: TenantContext, now: datetime) -> EvaluationSignals:
        return self.online.get(ctx.user_id, EvaluationSignals(0, 0, 0, 0, 0, None, None))

    async def cases(
        self, ctx: TenantContext, *, before: UUID | None = None, limit: int = 100
    ) -> list[EvaluationCase]:
        matches = []
        for (owner, identifier), case in self._cases.items():
            if owner != ctx.user_id or before is not None and identifier >= before:
                continue
            if await self._memory.get(ctx, case.memory_id) is not None:
                matches.append(case)
        return sorted(matches, key=lambda row: row.id, reverse=True)[: max(1, min(limit, 201))]

    async def add(
        self,
        ctx: TenantContext,
        case_id: UUID,
        memory_id: UUID,
        query: str,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        if not query.strip() or len(query) > 2000 or "\x00" in query:
            raise ValueError("Invalid evaluation query")
        item = await self._memory.get(ctx, memory_id)
        key = ctx.user_id, case_id
        if (
            key in self._cases
            or item is None
            or item.owner != Owner.user(ctx.user_id)
            or item.status != "active"
            or item.valid_until is not None
            and item.valid_until <= now
        ):
            return False
        self._cases[key] = EvaluationCase(
            case_id, memory_id, item.scope_id, query.strip(), "user", now
        )
        await self._jobs.enqueue(nightly_job(ctx.user_id, now), now)
        return True

    async def remove(self, ctx: TenantContext, case_id: UUID) -> bool:
        return self._cases.pop((ctx.user_id, case_id), None) is not None

    async def start(
        self,
        ctx: TenantContext,
        run_id: UUID,
        now: datetime,
        *,
        trigger: Trigger = "manual",
        work: UnitOfWork | None = None,
    ) -> bool:
        key = ctx.user_id, run_id
        if key in self._runs or not await self.cases(ctx, limit=1):
            return False
        self._runs[key] = EvaluationRun(run_id, trigger, EvaluationMetrics(), now, None), None
        await self._jobs.enqueue(evaluation_job(ctx.user_id, run_id, now), now)
        await self._jobs.enqueue(nightly_job(ctx.user_id, now), now)
        return True

    async def runs(self, ctx: TenantContext) -> list[EvaluationRun]:
        found = [run for (owner, _), (run, _) in self._runs.items() if owner == ctx.user_id]
        return sorted(found, key=lambda run: (run.started_at, run.id), reverse=True)[:20]

    async def page(
        self, ctx: TenantContext, run_id: UUID, cursor: UUID | None
    ) -> EvaluationPage | None:
        current = self._runs.get((ctx.user_id, run_id))
        if current is None or current[1] != cursor or current[0].ended_at is not None:
            return None
        run = current[0]
        found = []
        for (owner, _), case in self._cases.items():
            if owner != ctx.user_id or case.created_at > run.started_at:
                continue
            item = await self._memory.get(ctx, case.memory_id)
            if (
                item is not None
                and item.status == "active"
                and (item.valid_until is None or item.valid_until > run.started_at)
            ):
                found.append(case)
        found.sort(key=lambda row: row.id, reverse=True)
        independent: dict[str, UUID] = {}
        for case in found:
            if case.created_from == "user":
                independent.setdefault(" ".join(case.query.lower().split()), case.id)
        ids = frozenset(independent.values())
        batch = [case for case in found if cursor is None or case.id < cursor]
        return EvaluationPage(
            run,
            cursor,
            tuple(batch[:BATCH_SIZE]),
            len(batch) > BATCH_SIZE,
            frozenset(case.id for case in batch[:BATCH_SIZE] if case.id in ids),
        )

    async def advance(
        self, ctx: TenantContext, page: EvaluationPage, metrics: EvaluationMetrics, now: datetime
    ) -> bool:
        key = ctx.user_id, page.run.id
        current = self._runs.get(key)
        if current is None or current[1] != page.cursor or current[0].ended_at is not None:
            return False
        cursor = page.cases[-1].id if page.more else None
        self._runs[key] = (
            replace(current[0], metrics=metrics, ended_at=None if page.more else now),
            cursor,
        )
        if cursor is not None:
            await self._jobs.enqueue(evaluation_job(ctx.user_id, page.run.id, now, cursor), now)
        return True


class InMemoryWeeklyStore:
    def __init__(self, queue: InMemoryJobQueue) -> None:
        self.queue = queue
        self.results: dict[date, WeeklyScore] = {}

    async def record(self, job: Job, result: WeeklyScore) -> bool:
        current = self.queue._jobs.get(job.id)
        if (
            current is None
            or current.attempts != job.attempts
            or not result.matches(current)
            or not result.matches(job)
            or current.locked_until is None
            or current.locked_until <= result.ended_at
            or current.completed_at is not None
        ):
            return False
        self.results.setdefault(result.week, result)
        return True
