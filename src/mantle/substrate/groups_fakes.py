"""In-memory groups with the same visibility and role rules as PostgreSQL."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .groups_protocol import (
    MAX_MEMBERS,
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


@dataclass(slots=True)
class _Member:
    role: GroupRole
    added_by: UUID
    created_at: datetime
    updated_at: datetime


class InMemoryGroupStore:
    def __init__(self, events: InMemoryEventLog, users: Mapping[UUID, str]) -> None:
        """``users`` maps every active account to its username."""
        self._events = events
        self._users = dict(users)
        self._groups: dict[UUID, Group] = {}
        self._members: dict[UUID, dict[UUID, _Member]] = {}

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    def _count(self, user_id: UUID) -> int:
        return sum(user_id in members for members in self._members.values())

    def _active(self, ctx: TenantContext) -> None:
        if ctx.user_id not in self._users:
            raise GroupNotFound

    def _visible(self, ctx: TenantContext, group_id: UUID) -> Group:
        group = self._groups.get(group_id)
        member = self._members.get(group_id, {}).get(ctx.user_id)
        if group is None or member is None or group_id not in ctx.group_ids:
            raise GroupNotFound
        return replace(group, role=member.role)

    def _require_owner(self, ctx: TenantContext, group_id: UUID) -> dict[UUID, _Member]:
        self._active(ctx)
        members = self._members[group_id]
        caller = members.get(ctx.user_id)
        if caller is None or caller.role != "owner":
            raise GroupNotFound
        return members

    @staticmethod
    def _last_owner(members: dict[UUID, _Member], user_id: UUID) -> bool:
        return not any(
            other != user_id and member.role == "owner" for other, member in members.items()
        )

    async def memberships(self, user_id: UUID) -> tuple[Membership, ...]:
        if user_id not in self._users:
            return ()
        found = [
            Membership(group_id, members[user_id].role)
            for group_id, members in self._members.items()
            if user_id in members
        ]
        return tuple(sorted(found, key=lambda item: item.group_id)[:MAX_MEMBERSHIPS])

    async def create(
        self,
        ctx: TenantContext,
        group_id: UUID,
        name: str,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Group:
        async with self._work(ctx, work) as unit:
            self._active(ctx)
            if self._count(ctx.user_id) >= MAX_MEMBERSHIPS:
                raise GroupLimitReached
            if group_id in self._groups:
                raise GroupNotFound
            group = Group(group_id, name, ctx.user_id, now, now, "owner")
            self._events._append(unit, group_event(ctx.user_id, "group.created", group_id))
            self._groups[group_id] = group
            self._members[group_id] = {ctx.user_id: _Member("owner", ctx.user_id, now, now)}

            def undo() -> None:
                del self._groups[group_id]
                del self._members[group_id]

            unit.undo.append(undo)
            return group

    async def list_groups(self, ctx: TenantContext) -> list[Group]:
        visible = []
        for group_id in self._groups:
            try:
                visible.append(self._visible(ctx, group_id))
            except GroupNotFound:
                continue
        return sorted(visible, key=lambda group: (group.name, group.id))[:MAX_MEMBERSHIPS]

    async def get(self, ctx: TenantContext, group_id: UUID) -> Group | None:
        try:
            return self._visible(ctx, group_id)
        except GroupNotFound:
            return None

    async def rename(
        self,
        ctx: TenantContext,
        group_id: UUID,
        name: str,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Group:
        async with self._work(ctx, work) as unit:
            visible = self._visible(ctx, group_id)
            self._require_owner(ctx, group_id)
            previous = self._groups[group_id]
            self._events._append(unit, group_event(ctx.user_id, "group.renamed", group_id))
            self._groups[group_id] = replace(previous, name=name, updated_at=now)

            def undo() -> None:
                self._groups[group_id] = previous

            unit.undo.append(undo)
            return replace(visible, name=name, updated_at=now)

    async def list_members(self, ctx: TenantContext, group_id: UUID) -> list[GroupMember]:
        self._visible(ctx, group_id)
        members = sorted(
            self._members[group_id].items(), key=lambda item: (item[1].created_at, item[0])
        )
        return [
            GroupMember(
                user_id,
                self._users.get(user_id, ""),
                member.role,
                member.added_by,
                member.created_at,
                member.updated_at,
            )
            for user_id, member in members
        ]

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
        async with self._work(ctx, work) as unit:
            self._visible(ctx, group_id)
            members = self._require_owner(ctx, group_id)
            target = next(
                (
                    user_id
                    for user_id, name in self._users.items()
                    if name.casefold() == username.casefold()
                ),
                None,
            )
            if target is None:
                raise GroupUserNotFound
            previous = members.get(target)
            if previous is None:
                if len(members) >= MAX_MEMBERS or self._count(target) >= MAX_MEMBERSHIPS:
                    raise GroupLimitReached
                event = "group.member_added"
            elif previous.role == role:
                return MemberChange(target, role, changed=False)
            elif previous.role == "owner" and self._last_owner(members, target):
                raise LastGroupOwner
            else:
                event = "group.member_role_changed"
            self._events._append(
                unit,
                group_event(ctx.user_id, event, group_id, member_id=str(target), role=role),
            )
            members[target] = (
                _Member(role, ctx.user_id, now, now)
                if previous is None
                else replace(previous, role=role, updated_at=now)
            )

            def undo() -> None:
                if previous is None:
                    del members[target]
                else:
                    members[target] = previous

            unit.undo.append(undo)
            return MemberChange(target, role, changed=True)

    async def remove_member(
        self,
        ctx: TenantContext,
        group_id: UUID,
        user_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> MemberChange:
        async with self._work(ctx, work) as unit:
            self._visible(ctx, group_id)
            self._active(ctx)
            members = self._members[group_id]
            if user_id != ctx.user_id:
                self._require_owner(ctx, group_id)
            previous = members.get(user_id)
            if previous is None:
                raise GroupNotFound
            if previous.role == "owner" and self._last_owner(members, user_id):
                raise LastGroupOwner
            self._events._append(
                unit,
                group_event(
                    ctx.user_id,
                    "group.member_removed",
                    group_id,
                    member_id=str(user_id),
                    role=previous.role,
                ),
            )
            del members[user_id]

            def undo() -> None:
                members[user_id] = previous

            unit.undo.append(undo)
            return MemberChange(user_id, previous.role, changed=True)
