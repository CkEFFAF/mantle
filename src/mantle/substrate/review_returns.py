"""The new version of what a review council sent back, noted in the write that saves it (0018 §8)."""

from datetime import datetime
from uuid import UUID

from .database import Database, DatabaseUnitOfWork
from .inbox_delivery import schedule_notice

# A returned draft goes on in a task that continues the finished one, so its topic is followed up.
# Among several councils of one topic the draft with the same title comes first.
_ARRIVED = """
    WITH RECURSIVE topic(id,up,depth) AS (
        SELECT id,created_by->>'continues',0 FROM public.tasks WHERE owner_id=$1 AND id=$2
        UNION ALL
        SELECT t.id,t.created_by->>'continues',topic.depth+1
        FROM public.tasks t JOIN topic ON t.id=topic.up::uuid
        WHERE t.owner_id=$1 AND topic.depth<50
    )
    UPDATE public.review_councils SET redone_id=$3,redo_failed=$3::uuid IS NULL
    WHERE owner_id=$1 AND id=(
        SELECT c.id FROM public.review_councils c
        WHERE c.owner_id=$1 AND c.redo_id IN (SELECT id FROM topic) AND c.status='adopted'
          AND c.redone_id IS NULL AND NOT c.redo_failed
        ORDER BY (c.title IS NOT DISTINCT FROM $4) DESC,c.updated_at DESC,c.id LIMIT 1
        FOR NO KEY UPDATE
    ) RETURNING id
"""


async def arrived(
    db: Database,
    unit: DatabaseUnitOfWork,
    task_id: UUID,
    subject_id: UUID | None,
    now: datetime,
    *,
    title: str | None = None,
) -> None:
    """``subject_id``: the new version; without one the redo failed. The owner is told either way."""
    ctx = unit.tenant
    if ctx is None:
        raise ValueError("A review requires an owner")
    council_id = await unit.connection_for(db, ctx).fetchval(
        _ARRIVED, ctx.user_id, task_id, subject_id, None if title is None else title[:300]
    )
    if council_id is not None:
        await schedule_notice(
            db,
            unit,
            now,
            "redone",
            task_id,
            status="failed" if subject_id is None else "done",
            review=council_id,
        )
