"""Read-only pre-authentication lookup and short-lived automation leadership."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal
from uuid import UUID

from .database import Connection, Database
from .events_protocol import EventPosition


async def hook_identity(db: Database, key: UUID) -> tuple[UUID, bytes] | None:
    async with db.unscoped_transaction() as conn:
        row = await conn.fetchrow("SELECT * FROM public.mantle_hook_identity($1)", key)
    return (row["owner_id"], row["digest"]) if row else None


class TriggerLeader:
    def __init__(self, conn: Connection) -> None:
        self.conn = conn

    async def due(self, now: datetime, limit: int = 100) -> list[tuple[UUID, UUID]]:
        rows = await self.conn.fetch("SELECT * FROM public.mantle_due_triggers($1,$2)", now, limit)
        return [(r["owner_id"], r["trigger_id"]) for r in rows]

    async def recover_workflows(self, now: datetime) -> int:
        return int(await self.conn.fetchval("SELECT admin.recover_workflow_wakes($1)", now))

    async def position(self) -> EventPosition:
        row = await self.conn.fetchrow("SELECT * FROM admin.trigger_position()")
        assert row
        return EventPosition(int(row["xid"]), row["event_id"])

    async def advance(self, position: EventPosition) -> None:
        await self.conn.execute(
            "SELECT admin.advance_trigger_position($1,$2)", str(position.xid), position.id
        )


@asynccontextmanager
async def leader(db: Database, key: Literal[10, 11, 12]) -> AsyncIterator[TriggerLeader | None]:
    """The lease lives on a separate connection from the per-owner transactions."""
    async with db.unscoped_transaction() as conn:
        acquired = await conn.fetchval(
            "SELECT pg_catalog.pg_try_advisory_xact_lock(473241,$1)", key
        )
        yield TriggerLeader(conn) if acquired else None
