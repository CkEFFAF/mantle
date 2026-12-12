"""Run bounded, read-only recall probes without refreshing the usage history."""

from uuid import UUID, uuid5

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.evaluations_protocol import EvaluationStore
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.memory_protocol import MemoryStore, RecallQuery


async def run_personal(
    evaluations: EvaluationStore, memory: MemoryStore, job: Job, ctx: TenantContext, clock: Clock
) -> None:
    if job.owner_id != ctx.user_id:
        raise ValueError("Personal evaluations need a tenant")
    if day := job.payload.get("nightly"):
        await evaluations.start(
            ctx, uuid5(ctx.user_id, f"eval:nightly:{day}"), clock.now(), trigger="nightly"
        )
        return
    position = job.payload["cursor"]
    cursor = None if position == "start" else UUID(position)
    page = await evaluations.page(ctx, UUID(job.payload["run_id"]), cursor)
    if page is None:
        return
    metrics = page.run.metrics
    for case in page.cases:
        query = RecallQuery((case.scope_id,), case.query, descendants=False, limit=5, touch=False)
        hits = await memory.recall(ctx, query, page.run.started_at)
        metrics = metrics.observe(
            case,
            any(hit.item.id == case.memory_id for hit in hits),
            independent=case.id in page.independent_ids,
        )
    await evaluations.advance(ctx, page, metrics, clock.now())
