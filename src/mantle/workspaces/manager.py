"""Versioned configuration commands for personal workspaces (m35 §4.1)."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from uuid import UUID

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.scopes_protocol import ScopeStore, user_root
from mantle.substrate.workspaces_protocol import (
    BUILTINS,
    MAX_CUSTOM,
    InvalidSetting,
    LimitExceeded,
    NotFound,
    VersionConflict,
    Workspace,
    WorkspaceBot,
    WorkspaceStore,
    validate_workspace,
)

from .service import WorkspaceBootstrap, WorkspaceState

type CheckSettings = Callable[[TenantContext, JsonObject], Awaitable[JsonObject]]
type Transaction = Callable[[TenantContext], AbstractAsyncContextManager[UnitOfWork]]


def _title(value: str) -> str:
    if not value.strip() or any(not c.isprintable() for c in value):
        raise InvalidSetting
    return value.strip()


class WorkspaceManager:
    def __init__(
        self,
        store: WorkspaceStore,
        scopes: ScopeStore,
        bootstrap: WorkspaceBootstrap,
        clock: Clock,
        ids: IdSource,
        transaction: Transaction,
        check_settings: CheckSettings,
    ) -> None:
        self.store = store
        self.bootstrap = bootstrap
        self._scopes, self._clock, self._ids = scopes, clock, ids
        self._transaction, self._check_settings = transaction, check_settings

    async def find(self, ctx: TenantContext, workspace_id: UUID) -> Workspace:
        for row in await self.store.list_workspaces(ctx):
            if row.id == workspace_id:
                return row
        raise NotFound

    async def create(
        self,
        ctx: TenantContext,
        *,
        key: str,
        title: str,
        icon: str,
        idx: int | None,
        hidden: bool,
        settings: JsonObject,
    ) -> WorkspaceState:
        if key in BUILTINS:
            raise InvalidSetting
        root = user_root(ctx.user_id)
        item = Workspace(
            self._ids(),
            key,
            f"{root}/domain:{key}",
            _title(title),
            icon,
            idx if idx is not None else 0,
            hidden,
            await self._check_settings(ctx, settings),
            1,
        )
        validate_workspace(ctx.user_id, item)
        rows = await self.store.list_workspaces(ctx)
        if not rows:
            rows = [s.workspace for s in await self.bootstrap.ensure(ctx, create=False)]
        if any(r.key == key for r in rows):
            raise VersionConflict
        if len(rows) >= MAX_CUSTOM + len(BUILTINS):
            raise LimitExceeded
        if idx is None:
            item = replace(item, idx=min(10000, max(r.idx for r in rows) + 1))
        hub = item.scope_id + "/project:hub"
        # A deleted configuration leaves the owner's projects and history intact.
        domain_scope = await self._scopes.get(ctx, item.scope_id)
        hub_scope = await self._scopes.get(ctx, hub)
        if any(s and s.status != "active" for s in (domain_scope, hub_scope)):
            raise InvalidSetting
        at = self._clock.now()
        async with self._transaction(ctx) as work:
            if domain_scope is None:
                await self._scopes.create(ctx, root, "domain", key, item.title, at, work=work)
            if hub_scope is None:
                await self._scopes.create(
                    ctx, item.scope_id, "project", "hub", item.title + "群聊", at, work=work
                )
            saved = await self.store.create(ctx, item, at, work=work)
        return WorkspaceState(saved, hub, None, ())

    async def patch(
        self,
        ctx: TenantContext,
        workspace_id: UUID,
        if_version: int,
        *,
        title: str | None = None,
        icon: str | None = None,
        idx: int | None = None,
        hidden: bool | None = None,
        settings: JsonObject | None = None,
    ) -> WorkspaceState:
        row = await self.find(ctx, workspace_id)
        if row.version != if_version:
            raise VersionConflict
        # PATCH a single override without clobbering settings from other modules.
        merged = dict(row.settings)
        if settings is not None:
            merged.update(await self._check_settings(ctx, settings))
            merged = {k: v for k, v in merged.items() if v is not None}
        item = replace(
            row,
            title=_title(title) if title is not None else row.title,
            icon=icon if icon is not None else row.icon,
            idx=idx if idx is not None else row.idx,
            hidden=hidden if hidden is not None else row.hidden,
            settings=merged,
        )
        validate_workspace(ctx.user_id, item)
        saved = await self.store.update(ctx, item, self._clock.now())
        return await self.bootstrap.state(ctx, saved)

    async def members(
        self,
        ctx: TenantContext,
        workspace_id: UUID,
        if_version: int,
        bots: tuple[WorkspaceBot, ...],
    ) -> WorkspaceState:
        before = await self.bootstrap.state(ctx, await self.find(ctx, workspace_id))
        saved = await self.store.replace_bots(
            ctx, workspace_id, if_version, bots, self._clock.now()
        )
        if before.group_id is not None:
            await self.bootstrap.move_bots(
                ctx,
                before.group_id,
                {b.bot_id for b in before.workspace.bots},
                tuple(b.bot_id for b in saved.bots),
            )
        return await self.bootstrap.state(ctx, saved, create=True)

    async def delete(self, ctx: TenantContext, workspace_id: UUID, if_version: int) -> None:
        row = await self.find(ctx, workspace_id)
        if row.key in BUILTINS:
            raise InvalidSetting
        await self.store.delete(ctx, workspace_id, if_version)
