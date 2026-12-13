"""Isolated layout snapshots for tests without a PostgreSQL transaction."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .layouts_protocol import (
    Layout,
    LayoutConflict,
    LayoutDraft,
    LayoutExists,
    LayoutUnavailable,
    validate_layout,
)
from .protocol import InvalidUnitOfWork, UnitOfWork


class InMemoryLayoutStore:
    def __init__(self) -> None:
        self.scopes: set[tuple[UUID, str]] = set()
        self.chats: set[tuple[UUID, str | None, UUID]] = set()
        self.devices: set[tuple[UUID, UUID]] = set()
        self.records: dict[tuple[UUID, str, UUID], str] = {}
        self._rows: dict[tuple[UUID, UUID], Layout] = {}

    def _scope(self, owner: UUID, scope_id: str | None) -> None:
        if scope_id is not None and (owner, scope_id) not in self.scopes:
            raise LayoutUnavailable

    async def list_layouts(
        self,
        ctx: TenantContext,
        scope_id: str | None,
        *,
        after: UUID | None = None,
        limit: int = 50,
    ) -> list[Layout]:
        self._scope(ctx.user_id, scope_id)
        rows = [
            row
            for (user, key), row in self._rows.items()
            if user == ctx.user_id and row.scope_id == scope_id and (after is None or key > after)
        ]
        return deepcopy(sorted(rows, key=lambda row: row.id)[: max(1, min(limit, 201))])

    async def get(self, ctx: TenantContext, layout_id: UUID) -> Layout:
        try:
            return deepcopy(self._rows[ctx.user_id, layout_id])
        except KeyError:
            raise LayoutUnavailable from None

    def check_targets(self, user: UUID, draft: LayoutDraft) -> None:
        targets = validate_layout(draft)
        self._scope(user, draft.scope_id)
        if any((user, draft.scope_id, chat) not in self.chats for chat in targets.chats):
            raise LayoutUnavailable
        if any((user, device) not in self.devices for device in targets.devices):
            raise LayoutUnavailable
        for record in targets.records:
            kind = self.records.get((user, draft.scope_id or f"user:{user}", record))
            if kind is None or (record in targets.documents and kind != "note"):
                raise LayoutUnavailable

    async def save(
        self,
        ctx: TenantContext,
        layout_id: UUID,
        draft: LayoutDraft,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Layout:
        if work is not None:
            raise InvalidUnitOfWork
        user = ctx.user_id
        if expected is not None:
            old = await self.get(ctx, layout_id)
            if old.version != expected or old.scope_id != draft.scope_id:
                raise LayoutConflict
        self.check_targets(user, draft)
        siblings = [
            row
            for (owner, key), row in self._rows.items()
            if owner == user and key != layout_id and row.scope_id == draft.scope_id
        ]
        if (expected is None and (user, layout_id) in self._rows) or any(
            row.name.casefold() == draft.name.casefold() for row in siblings
        ):
            raise LayoutExists
        if draft.is_default:
            for sibling in siblings:
                if sibling.is_default:
                    self._rows[user, sibling.id] = replace(
                        sibling, is_default=False, version=sibling.version + 1, updated_at=now
                    )
        saved = Layout(
            draft.scope_id,
            draft.name,
            deepcopy(draft.tree),
            draft.is_default,
            layout_id,
            (expected or 0) + 1,
            now,
        )
        self._rows[user, layout_id] = saved
        return deepcopy(saved)

    async def delete(
        self, ctx: TenantContext, layout_id: UUID, expected: int, *, work: UnitOfWork | None = None
    ) -> None:
        if work is not None:
            raise InvalidUnitOfWork
        if (await self.get(ctx, layout_id)).version != expected:
            raise LayoutConflict
        del self._rows[ctx.user_id, layout_id]
