"""In-memory equivalent of workspace storage. Return isolated snapshots of mutable settings."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_fakes import InMemoryEventLog
from .protocol import InvalidUnitOfWork, UnitOfWork
from .usage_protocol import UsageEntry
from .workspaces_protocol import (
    BUILTINS,
    MAX_CUSTOM,
    InvalidSetting,
    LimitExceeded,
    NotFound,
    VersionConflict,
    Workspace,
    WorkspaceBot,
    ordered_bots,
    utc_day,
    validate_defaults,
    validate_workspace,
    within_automation_budget,
)


class FakeWorkspaceStore:
    def __init__(
        self,
        bots: set[tuple[UUID, UUID]] | None = None,
        *,
        scopes: set[tuple[UUID, str]] | None = None,
        events: InMemoryEventLog | None = None,
    ) -> None:
        self.bots = bots if bots is not None else set()
        self.scopes = scopes
        self._events = events
        self.agent_scopes: dict[tuple[UUID, UUID], str] = {}
        self.usage: list[tuple[UUID, UsageEntry]] = []
        self.activity: dict[tuple[UUID, UUID], tuple[int, int, int]] = {}
        self._rows: dict[tuple[UUID, UUID], Workspace] = {}

    def _owned(self, owner: UUID) -> list[Workspace]:
        return sorted(
            (row for (user, _), row in self._rows.items() if user == owner),
            key=lambda row: (row.idx, row.key),
        )

    def _read(self, owner: UUID, item: Workspace) -> Workspace:
        bots = tuple(
            WorkspaceBot(
                b.bot_id, b.primary, b.idx, *self.activity.get((owner, b.bot_id), (0, 0, 0))
            )
            for b in item.bots
            if (owner, b.bot_id) in self.bots
        )
        return replace(item, settings=deepcopy(item.settings), bots=bots)

    def _check(self, owner: UUID, key: UUID, expected: int) -> Workspace:
        old = self._rows.get((owner, key))
        if old is None:
            raise NotFound
        if old.version != expected:
            raise VersionConflict
        return old

    def _members(self, owner: UUID, bots: tuple[WorkspaceBot, ...]) -> tuple[WorkspaceBot, ...]:
        members = ordered_bots(bots)
        if any((owner, b.bot_id) not in self.bots for b in members):
            raise NotFound
        return members

    def _new(self, owner: UUID, item: Workspace) -> Workspace:
        validate_workspace(owner, item)
        if self.scopes is not None and (owner, item.scope_id) not in self.scopes:
            raise NotFound
        return replace(
            item,
            settings=deepcopy(item.settings),
            bots=self._members(owner, item.bots),
            version=1,
        )

    async def keys_for_bot(self, ctx: TenantContext, bot_id: UUID) -> tuple[str, ...] | None:
        rows = self._owned(ctx.user_id)
        if not rows:
            return None
        if (ctx.user_id, bot_id) not in self.bots:
            return ()
        keys = [(b.primary, row.key) for row in rows for b in row.bots if b.bot_id == bot_id]
        return tuple(key for _, key in sorted(keys, key=lambda p: not p[0]))

    def _check_work(self, ctx: TenantContext, work: UnitOfWork | None) -> None:
        if work is not None:
            if self._events is None:
                raise InvalidUnitOfWork
            self._events._check_unit(ctx, work)

    async def settings_for_bot(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        scope_id: str | None = None,
        *,
        work: UnitOfWork | None = None,
    ) -> JsonObject:
        self._check_work(ctx, work)
        user = ctx.user_id
        if (user, bot_id) not in self.bots:
            return {}
        root = f"user:{user}"
        primary = (
            scope_id is None
            or scope_id == root
            or (
                scope_id.startswith(root + "/agent:")
                and scope_id == self.agent_scopes.get((user, bot_id))
            )
        )
        for row in self._owned(user):
            for member in row.bots:
                if member.bot_id == bot_id and (
                    (primary and member.primary)
                    or scope_id == row.scope_id
                    or (scope_id is not None and scope_id.startswith(row.scope_id + "/"))
                ):
                    return deepcopy(row.settings)
        return {}

    async def automation_allowed(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        at: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        self._check_work(ctx, work)
        user = ctx.user_id
        if (user, bot_id) not in self.bots:
            return False
        start, end = utc_day(at)
        for row in self._owned(user):
            ids = {b.bot_id for b in row.bots if (user, b.bot_id) in self.bots}
            if bot_id not in ids:
                continue
            spent, unknown = Decimal(0), False
            if "budget.daily_cents" in row.settings:
                for owner, entry in self.usage:
                    if not (
                        owner == user
                        and start <= entry.ts < end
                        and (
                            entry.bot_id in ids
                            or entry.scope_id == row.scope_id
                            or (
                                entry.scope_id is not None
                                and entry.scope_id.startswith(row.scope_id + "/")
                            )
                        )
                    ):
                        continue
                    if entry.cost is None or entry.currency != "usd":
                        unknown = True
                    else:
                        spent += entry.cost
            if not within_automation_budget(row.settings, spent, unknown):
                return False
        return True

    async def list_workspaces(self, ctx: TenantContext) -> list[Workspace]:
        return [self._read(ctx.user_id, row) for row in self._owned(ctx.user_id)]

    async def ensure(
        self, ctx: TenantContext, defaults: tuple[Workspace, ...], at: datetime
    ) -> None:
        validate_defaults(defaults)
        user = ctx.user_id
        if self._owned(user):
            return
        if len({w.id for w in defaults}) != len(defaults):
            raise VersionConflict
        self._rows.update({(user, w.id): self._new(user, w) for w in defaults})

    async def add_new_bots(
        self, ctx: TenantContext, key: str, bot_ids: tuple[UUID, ...], at: datetime
    ) -> None:
        user = ctx.user_id
        rows = self._owned(user)
        item = next((row for row in rows if row.key == key), None)
        if item is None:
            raise NotFound
        linked = {b.bot_id for row in rows for b in row.bots}
        new = tuple(WorkspaceBot(b, True) for b in dict.fromkeys(bot_ids) if b not in linked)
        if new:
            bots = self._members(user, item.bots + new)
            self._rows[user, item.id] = replace(item, bots=bots, version=item.version + 1)

    async def create(
        self, ctx: TenantContext, item: Workspace, at: datetime, *, work: UnitOfWork | None = None
    ) -> Workspace:
        unit = None
        if work is not None:
            if self._events is None:
                raise InvalidUnitOfWork
            unit = self._events._check_unit(ctx, work)
        if item.key in BUILTINS or item.bots:
            raise InvalidSetting
        user = ctx.user_id
        rows = self._owned(user)
        if sum(r.key not in BUILTINS for r in rows) >= MAX_CUSTOM:
            raise LimitExceeded
        row = self._new(user, item)
        if any(r.key == row.key or r.id == row.id for r in rows):
            raise VersionConflict
        self._rows[user, item.id] = row
        if unit is not None:

            def undo() -> None:
                self._rows.pop((user, row.id), None)

            unit.undo.append(undo)
        return self._read(user, row)

    async def update(self, ctx: TenantContext, item: Workspace, at: datetime) -> Workspace:
        user = ctx.user_id
        old = self._check(user, item.id, item.version)
        validate_workspace(user, item)
        if (item.key, item.scope_id) != (old.key, old.scope_id):
            raise InvalidSetting
        row = replace(
            item, settings=deepcopy(item.settings), bots=old.bots, version=old.version + 1
        )
        self._rows[user, item.id] = row
        return self._read(user, row)

    async def replace_bots(
        self,
        ctx: TenantContext,
        workspace_id: UUID,
        if_version: int,
        bots: tuple[WorkspaceBot, ...],
        at: datetime,
    ) -> Workspace:
        user = ctx.user_id
        old = self._check(user, workspace_id, if_version)
        members = self._members(user, bots)
        primary = {b.bot_id for b in members if b.primary}
        for row in self._owned(user):
            if row.id == workspace_id or not any(
                b.primary and b.bot_id in primary for b in row.bots
            ):
                continue
            others = tuple(
                replace(b, primary=False) if b.bot_id in primary else b for b in row.bots
            )
            self._rows[user, row.id] = replace(row, bots=others, version=row.version + 1)
        saved = replace(old, bots=members, version=if_version + 1)
        self._rows[user, workspace_id] = saved
        return self._read(user, saved)

    async def delete(self, ctx: TenantContext, workspace_id: UUID, if_version: int) -> None:
        old = self._check(ctx.user_id, workspace_id, if_version)
        if old.key in BUILTINS:
            raise InvalidSetting
        del self._rows[ctx.user_id, workspace_id]
