"""Deterministic in-memory board and snapshot repository."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_boards_protocol import (
    Board,
    BoardConflict,
    BoardNotFound,
    Snapshot,
    check_board,
    check_metric_request,
    check_snapshot,
)


class InMemoryBoardStore:
    def __init__(self) -> None:
        self._boards: dict[tuple[UUID, UUID], Board] = {}
        self._snapshots: dict[tuple[UUID, UUID], Snapshot] = {}
        self._latest: dict[tuple[UUID, str, str], Snapshot] = {}
        self.baselines: dict[tuple[UUID, UUID], str] = {}
        self.series: set[tuple[UUID, str, UUID]] = set()
        self.latest: dict[tuple[UUID, str, UUID], UUID] = {}
        self.metrics: dict[tuple[UUID, str, UUID], dict[str, dict[int, float]]] = {}

    async def boards(self, ctx: TenantContext, scope_id: str) -> list[Board]:
        rows = sorted(
            (
                b
                for (owner, _), b in self._boards.items()
                if owner == ctx.user_id and b.scope_id == scope_id
            ),
            key=lambda b: b.id,
        )
        rows.sort(key=lambda b: b.updated_at.timestamp() if b.updated_at else 0, reverse=True)
        return deepcopy(rows[:100])

    async def get_board(self, ctx: TenantContext, board_id: UUID) -> Board:
        try:
            return deepcopy(self._boards[(ctx.user_id, board_id)])
        except KeyError:
            raise BoardNotFound from None

    async def save_board(
        self, ctx: TenantContext, board: Board, now: datetime, *, expected: int | None = None
    ) -> Board:
        check_board(ctx, board)
        if (
            board.baseline_id is not None
            and self.baselines.get((ctx.user_id, board.baseline_id)) != board.scope_id
        ):
            raise BoardNotFound
        key = ctx.user_id, board.id
        old = self._boards.get(key)
        if old is None:
            if expected is not None:
                raise BoardNotFound
            saved = replace(board, version=1, revision=1, updated_at=now)
        else:
            if board.scope_id != old.scope_id:
                raise BoardNotFound
            if old.version != expected:
                raise BoardConflict(old.version)
            saved = replace(
                board, version=old.version + 1, revision=old.revision + 1, updated_at=now
            )
        self._boards[key] = deepcopy(saved)
        return saved

    async def delete_board(self, ctx: TenantContext, board_id: UUID, expected: int) -> None:
        old = await self.get_board(ctx, board_id)
        if old.version != expected:
            raise BoardConflict(old.version)
        del self._boards[(ctx.user_id, board_id)]

    async def snapshots(self, ctx: TenantContext, scope_id: str) -> list[Snapshot]:
        rows = sorted(
            (
                s
                for (owner, scope, _), s in self._latest.items()
                if owner == ctx.user_id and scope == scope_id
            ),
            key=lambda s: s.id,
        )
        rows.sort(key=lambda s: s.created_at.timestamp() if s.created_at else 0, reverse=True)
        return deepcopy(rows[:100])

    async def get_snapshot(self, ctx: TenantContext, snapshot_id: UUID) -> Snapshot:
        try:
            return deepcopy(self._snapshots[(ctx.user_id, snapshot_id)])
        except KeyError:
            raise BoardNotFound from None

    async def save_snapshot(
        self,
        ctx: TenantContext,
        snapshot: Snapshot,
        now: datetime,
        *,
        previous_id: UUID | None = None,
    ) -> Snapshot:
        check_snapshot(ctx, snapshot)
        key = ctx.user_id, snapshot.scope_id, snapshot.code
        if previous_id is not None:
            prev = await self.get_snapshot(ctx, previous_id)
            if (prev.scope_id, prev.code) != key[1:]:
                raise BoardNotFound
        latest = self._latest.get(key)
        current = latest.version_no if latest else 0
        if latest is not None and latest.id != previous_id:
            raise BoardConflict(current)
        if (
            snapshot.series_ref is not None
            and (ctx.user_id, snapshot.scope_id, snapshot.series_ref) not in self.series
        ):
            raise BoardNotFound
        if (ctx.user_id, snapshot.id) in self._snapshots:
            raise BoardConflict(current)
        saved = replace(snapshot, version_no=current + 1, created_at=now)
        self._snapshots[(ctx.user_id, snapshot.id)] = self._latest[key] = deepcopy(saved)
        return saved

    async def latest_run(self, ctx: TenantContext, scope_id: str, variant_id: UUID) -> UUID | None:
        return self.latest.get((ctx.user_id, scope_id, variant_id))

    async def metric_values(
        self, ctx: TenantContext, scope_id: str, run_id: UUID, keys: list[str], step: int | None
    ) -> dict[str, tuple[int, float]]:
        check_metric_request(keys, step)
        data = self.metrics.get((ctx.user_id, scope_id, run_id))
        if data is None:
            raise BoardNotFound
        result: dict[str, tuple[int, float]] = {}
        for key in keys:
            series = data.get(key)
            if series:
                target = step if step is not None else max(series)
                if target in series:
                    result[key] = target, series[target]
        return result
