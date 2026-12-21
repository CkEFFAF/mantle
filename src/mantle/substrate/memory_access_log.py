"""W-08 access ledger, using the operation's transaction when one is available."""

from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .memory_access_log_protocol import (
    AccessActor,
    AccessContext,
    AccessCursor,
    AccessEntry,
    AccessFilter,
    AccessForbidden,
    AccessGroupNotFound,
    validate_page,
)
from .protocol import Owner, UnitOfWork, require_tenant
from .registry import tenant_query

_APPEND = """
    INSERT INTO public.memory_access_log
      (id, owner_kind, owner_id, at, actor, op, memory_ids, scope_id, context, decision, reason)
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
"""
_PAGE = """
    SELECT id, owner_kind, owner_id, at, actor, op, memory_ids, scope_id, context, decision, reason
    FROM public.memory_access_log
    WHERE owner_kind=$1 AND owner_id=$2
      AND ($3::text IS NULL OR actor->>'id'=$3 OR actor->>'user_id'=$3)
      AND ($4::text IS NULL OR op=$4)
      AND ($5::uuid[] IS NULL OR memory_ids @> $5)
      AND ($6::timestamptz IS NULL OR at >= $6)
      AND ($7::timestamptz IS NULL OR at < $7)
      AND ($8::timestamptz IS NULL OR (at,id) < ($8,$9::uuid))
    ORDER BY at DESC, id DESC
    LIMIT $10
"""


def _entry(row: asyncpg.Record) -> AccessEntry:
    actor, context = row["actor"], row["context"]
    return AccessEntry(
        row["id"],
        Owner(row["owner_kind"], row["owner_id"]),
        row["at"],
        AccessActor(
            actor["kind"], UUID(actor["id"]), UUID(actor["user_id"]) if "user_id" in actor else None
        ),
        row["op"],
        tuple(row["memory_ids"]),
        row["scope_id"],
        AccessContext(context["kind"], UUID(context["id"])) if context is not None else None,
        row["decision"],
        row["reason"],
    )


async def append_access_entry(connection: Connection, entry: AccessEntry) -> None:
    """Append inside a bound tenant transaction. Use a savepoint to recover from errors."""
    actor = {"kind": entry.actor.kind, "id": str(entry.actor.id)}
    if entry.actor.user_id is not None:
        actor["user_id"] = str(entry.actor.user_id)
    context = (
        {"kind": entry.context.kind, "id": str(entry.context.id)}
        if entry.context is not None
        else None
    )
    try:
        status = await connection.execute(
            _APPEND,
            entry.id,
            entry.owner.kind,
            entry.owner.id,
            entry.at,
            actor,
            entry.op,
            entry.memory_ids,
            entry.scope_id,
            context,
            entry.decision,
            entry.reason,
        )
        if status != "INSERT 0 1":
            raise AccessForbidden
    except asyncpg.InsufficientPrivilegeError as error:
        raise AccessForbidden from error


class PostgresMemoryAccessLog:
    def __init__(self, database: Database) -> None:
        self._database = database

    @tenant_query
    async def append(
        self, ctx: TenantContext, entry: AccessEntry, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._database.unit_of_work(ctx, work) as unit:
            await append_access_entry(unit.connection_for(self._database, ctx), entry)

    @tenant_query
    async def page(
        self,
        ctx: TenantContext,
        filters: AccessFilter,
        *,
        before: AccessCursor | None = None,
        limit: int = 101,
        work: UnitOfWork | None = None,
    ) -> list[AccessEntry]:
        ctx = require_tenant(ctx)
        validate_page(filters, before, limit)
        group = filters.group_id
        async with self._database.unit_of_work(ctx, work) as unit:
            connection = unit.connection_for(self._database, ctx)
            if group is not None and (
                group not in ctx.group_ids
                or not await connection.fetchval(
                    "SELECT public.mantle_memory_space_role($1)", group
                )
            ):
                raise AccessGroupNotFound
            rows = await connection.fetch(
                _PAGE,
                "user" if group is None else "group",
                ctx.user_id if group is None else group,
                str(filters.actor) if filters.actor else None,
                filters.op,
                [filters.memory_id] if filters.memory_id else None,
                filters.start,
                filters.end,
                *(before or (None, None)),
                limit,
            )
        return [_entry(row) for row in rows]
