"""PostgreSQL groups: reads under row-level security, changes through checked functions."""

from dataclasses import replace
from datetime import datetime
from typing import cast
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .events import PostgresEventLog
from .groups_protocol import (
    MAX_MEMBERSHIPS,
    Group,
    GroupLimitReached,
    GroupMember,
    GroupNotFound,
    GroupRole,
    GroupUserNotFound,
    LastGroupOwner,
    MemberChange,
    Membership,
    group_event,
)
from .protocol import UnitOfWork
from .registry import tenant_query

_MEMBERSHIPS = "SELECT group_id, role FROM public.mantle_memberships($1)"
_CREATE = "SELECT outcome FROM public.mantle_create_group($1, $2, $3)"
_RENAME = "SELECT outcome FROM public.mantle_rename_group($1, $2, $3)"
_SET_MEMBER = (
    "SELECT outcome, member_id, member_role FROM public.mantle_set_group_member($1, $2, $3, $4)"
)
_REMOVE_MEMBER = (
    "SELECT outcome, member_id, member_role FROM public.mantle_remove_group_member($1, $2, $3)"
)
_MEMBERS = """
    SELECT user_id, username, role, added_by, created_at, updated_at
    FROM public.mantle_group_members($1)
"""
_GROUPS = """
    SELECT g.id, g.name, g.created_by, g.created_at, g.updated_at, m.role
    FROM public.groups AS g
    JOIN public.group_members AS m ON m.owner_id = g.id AND m.user_id = $1
    ORDER BY g.name, g.id
    LIMIT $2
"""
_GROUP = """
    SELECT g.id, g.name, g.created_by, g.created_at, g.updated_at, m.role
    FROM public.groups AS g
    JOIN public.group_members AS m ON m.owner_id = g.id AND m.user_id = $1
    WHERE g.id = $2
"""
_NOTIFY = "SELECT pg_catalog.pg_notify('mantle_cache', $1)"


def _group(row: object) -> Group:
    record = cast("dict[str, object]", row)
    return Group(
        id=cast(UUID, record["id"]),
        name=cast(str, record["name"]),
        created_by=cast(UUID, record["created_by"]),
        created_at=cast(datetime, record["created_at"]),
        updated_at=cast(datetime, record["updated_at"]),
        role=cast(GroupRole, record["role"]),
    )


def membership_key(user_id: UUID) -> str:
    return f"membership:{user_id}"


class PostgresGroupStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    async def memberships(self, user_id: UUID) -> tuple[Membership, ...]:
        async with self._database.unscoped_transaction() as conn:
            rows = await conn.fetch(_MEMBERSHIPS, user_id)
        return tuple(Membership(row["group_id"], row["role"]) for row in rows)

    @staticmethod
    async def _visible(conn: Connection, ctx: TenantContext, group_id: UUID) -> Group:
        row = await conn.fetchrow(_GROUP, ctx.user_id, group_id)
        if row is None:
            raise GroupNotFound
        return _group(dict(row))

    @staticmethod
    async def _changed(conn: Connection, *users: UUID) -> None:
        for user in users:
            await conn.fetchval(_NOTIFY, membership_key(user))

    @tenant_query
    async def create(
        self,
        ctx: TenantContext,
        group_id: UUID,
        name: str,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Group:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            outcome = await conn.fetchval(_CREATE, group_id, name, now)
            if outcome == "limit":
                raise GroupLimitReached
            if outcome != "created":
                raise GroupNotFound
            await self._changed(conn, ctx.user_id)
            await self._events.append(
                ctx, group_event(ctx.user_id, "group.created", group_id), uow=unit
            )
            return Group(group_id, name, ctx.user_id, now, now, "owner")

    @tenant_query
    async def list_groups(self, ctx: TenantContext) -> list[Group]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_GROUPS, ctx.user_id, MAX_MEMBERSHIPS)
        return [_group(dict(row)) for row in rows]

    @tenant_query
    async def get(self, ctx: TenantContext, group_id: UUID) -> Group | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GROUP, ctx.user_id, group_id)
        return None if row is None else _group(dict(row))

    @tenant_query
    async def rename(
        self,
        ctx: TenantContext,
        group_id: UUID,
        name: str,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Group:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            group = await self._visible(conn, ctx, group_id)
            if await conn.fetchval(_RENAME, group_id, name, now) != "renamed":
                raise GroupNotFound
            await self._events.append(
                ctx, group_event(ctx.user_id, "group.renamed", group_id), uow=unit
            )
            return replace(group, name=name, updated_at=now)

    @tenant_query
    async def list_members(self, ctx: TenantContext, group_id: UUID) -> list[GroupMember]:
        async with self._database.tenant_transaction(ctx) as conn:
            await self._visible(conn, ctx, group_id)
            rows = await conn.fetch(_MEMBERS, group_id)
        return [
            GroupMember(
                row["user_id"],
                row["username"],
                row["role"],
                row["added_by"],
                row["created_at"],
                row["updated_at"],
            )
            for row in rows
        ]

    @tenant_query
    async def set_member(
        self,
        ctx: TenantContext,
        group_id: UUID,
        username: str,
        role: GroupRole,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemberChange:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            await self._visible(conn, ctx, group_id)
            row = await conn.fetchrow(_SET_MEMBER, group_id, username, role, now)
            outcome = None if row is None else row["outcome"]
            if outcome == "no_user":
                raise GroupUserNotFound
            if outcome == "last_owner":
                raise LastGroupOwner
            if outcome == "limit":
                raise GroupLimitReached
            if row is None or outcome not in ("added", "changed", "unchanged"):
                raise GroupNotFound
            member: UUID = row["member_id"]
            if outcome == "unchanged":
                return MemberChange(member, role, changed=False)
            await self._changed(conn, member)
            event = "group.member_added" if outcome == "added" else "group.member_role_changed"
            await self._events.append(
                ctx,
                group_event(ctx.user_id, event, group_id, member_id=str(member), role=role),
                uow=unit,
            )
            return MemberChange(member, role, changed=True)

    @tenant_query
    async def remove_member(
        self,
        ctx: TenantContext,
        group_id: UUID,
        user_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemberChange:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            await self._visible(conn, ctx, group_id)
            row = await conn.fetchrow(_REMOVE_MEMBER, group_id, user_id, now)
            outcome = None if row is None else row["outcome"]
            if outcome == "last_owner":
                raise LastGroupOwner
            if row is None or outcome != "removed":
                raise GroupNotFound
            role: GroupRole = row["member_role"]
            await self._changed(conn, user_id)
            await self._events.append(
                ctx,
                group_event(
                    ctx.user_id, "group.member_removed", group_id, member_id=str(user_id), role=role
                ),
                uow=unit,
            )
            return MemberChange(user_id, role, changed=True)
