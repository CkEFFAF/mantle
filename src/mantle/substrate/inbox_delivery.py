"""Enqueue private identifier-only inbox work alongside the original write."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from .database import Database, DatabaseUnitOfWork
from .inbox_protocol import DELIVER
from .jobs import PostgresJobQueue
from .jobs_protocol import JobDraft


async def schedule_notice(
    db: Database,
    unit: DatabaseUnitOfWork,
    now: datetime,
    source: Literal[
        "message",
        "task",
        "approval",
        "memory",
        "trigger",
        "workflow",
        "research",
        "connector",
        "learning",
        "review",
        "redone",
        "plan",
    ],
    target: UUID,
    event_id: int | None = None,
    *,
    closed: bool = False,
    run_after: datetime | None = None,
    status: str | None = None,
    waiting_on: str | None = None,
    transition_version: int | None = None,
    review: UUID | None = None,
) -> None:
    # A notify node is an explicit durable delivery request. Keep it queued
    # while the inbox consumer is offline, just like other pending work.
    if not db.inbox_enabled and source != "workflow":
        return
    tenant = unit.tenant
    if tenant is None:
        raise ValueError("Notifications require an owner")
    payload = {"source": source, "target": str(target)}
    if event_id is not None:
        payload["event_id"] = str(event_id)
    if status:
        payload["status"] = status
    if transition_version is not None:
        payload["transition_version"] = str(transition_version)
    if waiting_on:
        payload["waiting_on"] = waiting_on
    if review:
        payload["review"] = str(review)
    if closed:
        payload["closed"] = "yes"
    key = f"notice:{tenant.user_id}:{source}:{target}:{event_id or 0}:{int(closed)}"
    if review:
        key += f":{review}"
    if run_after:
        key += ":expiry"
    await PostgresJobQueue(db).enqueue(
        JobDraft("interactive", DELIVER, run_after or now, key, tenant.user_id, payload),
        now,
        work=unit,
    )
