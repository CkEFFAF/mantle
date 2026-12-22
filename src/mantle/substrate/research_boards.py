"""Project-scoped boards, append-only snapshots and exact metric selection (0073)."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .registry import tenant_query
from .research_audit import audit_change
from .research_boards_protocol import (
    Board,
    BoardConflict,
    BoardNotFound,
    InvalidBoard,
    Snapshot,
    check_board,
    check_metric_request,
    check_snapshot,
)

_BOARD = "id,scope_id,name,definition,baseline_id,designed_by,revision,version,updated_at"
_BOARDS = (
    "SELECT "
    + _BOARD
    + " FROM public.research_boards WHERE owner_id=$1 AND scope_id=$2 ORDER BY updated_at DESC,id LIMIT 100"
)
_BOARD_GET = "SELECT " + _BOARD + " FROM public.research_boards WHERE owner_id=$1 AND id=$2"
_BOARD_LOCK = _BOARD_GET + " FOR UPDATE"
_BOARD_DELETE = "DELETE FROM public.research_boards WHERE owner_id=$1 AND id=$2"
_BOARD_INSERT = (
    """
    INSERT INTO public.research_boards(owner_kind,owner_id,id,scope_id,name,definition,baseline_id,designed_by,revision,version,updated_at)
    VALUES('user',$1,$2,$3,$4,$5,$6,$7,1,1,$8)
    ON CONFLICT DO NOTHING RETURNING
"""
    + _BOARD
)
_BOARD_UPDATE = (
    """
    UPDATE public.research_boards SET name=$4,definition=$5,baseline_id=$6,designed_by=$7,
        updated_at=$8,revision=revision+1,version=version+1
    WHERE owner_id=$1 AND id=$2 AND scope_id=$3 AND version=$9 RETURNING
"""
    + _BOARD
)
_BASELINE = "SELECT 1 FROM public.research_baselines WHERE owner_id=$1 AND scope_id=$2 AND id=$3"
_SNAPSHOT = (
    "id,scope_id,code,kind,spec,cells,input_hash,created_by,series_ref,version_no,created_at"
)
_SNAPSHOT_GET = (
    "SELECT " + _SNAPSHOT + " FROM public.research_snapshots WHERE owner_id=$1 AND id=$2"
)
_LATEST = """
    SELECT id,version_no FROM public.research_snapshots
    WHERE owner_id=$1 AND scope_id=$2 AND code=$3 ORDER BY version_no DESC LIMIT 1
"""
_SNAPSHOTS = (
    """
    SELECT * FROM (
        SELECT DISTINCT ON (code) """
    + _SNAPSHOT
    + """
        FROM public.research_snapshots WHERE owner_id=$1 AND scope_id=$2
        ORDER BY code,version_no DESC
    ) latest ORDER BY created_at DESC,id LIMIT 100
"""
)
_SERIES = """
    SELECT 1 FROM public.library_items WHERE owner_id=$1 AND scope_id=$2 AND id=$3
        AND kind='file' AND deleted_at IS NULL
"""
_INSERT_SNAPSHOT = (
    """
    INSERT INTO public.research_snapshots(owner_kind,owner_id,id,scope_id,code,kind,spec,cells,
        input_hash,created_by,series_ref,version_no,created_at)
    VALUES('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
    ON CONFLICT DO NOTHING RETURNING
"""
    + _SNAPSHOT
)
# The run's research scope comes from the variant's idea, not experiments.project.
_LATEST_RUN = """
    SELECT r.experiment_id FROM public.research_runs r
    JOIN public.research_variants v ON v.owner_id=r.owner_id AND v.id=r.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    JOIN public.experiments e ON e.owner_id=r.owner_id AND e.id=r.experiment_id
    WHERE r.owner_id=$1 AND i.scope_id=$2 AND r.variant_id=$3
    ORDER BY e.created_at DESC,e.id DESC LIMIT 1
"""
_METRICS = """
    SELECT p.key,p.step,p.value FROM public.research_runs AS r
    JOIN public.research_variants v ON v.owner_id=r.owner_id AND v.id=r.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    LEFT JOIN LATERAL (
        SELECT point.key,point.step,point.value FROM unnest($4::text[]) AS k(key)
        CROSS JOIN LATERAL (
            SELECT m.key,m.step,m.value FROM public.experiment_metrics m
            WHERE m.owner_id=r.owner_id AND m.experiment_id=r.experiment_id
              AND m.key=k.key AND ($5::bigint IS NULL OR m.step=$5)
            ORDER BY m.step DESC LIMIT 1
        ) point
    ) p ON true
    WHERE r.owner_id=$1 AND i.scope_id=$2 AND r.experiment_id=$3
"""


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _board(row: asyncpg.Record) -> Board:
    return Board(
        row["id"],
        row["scope_id"],
        row["name"],
        _json(row["definition"]),
        row["baseline_id"],
        _json(row["designed_by"]),
        row["revision"],
        row["version"],
        row["updated_at"],
    )


def _snapshot(row: asyncpg.Record) -> Snapshot:
    return Snapshot(
        row["id"],
        row["scope_id"],
        row["code"],
        row["kind"],
        _json(row["spec"]),
        tuple(_json(row["cells"])),
        row["input_hash"],
        _json(row["created_by"]),
        row["series_ref"],
        row["version_no"],
        row["created_at"],
    )


class PostgresBoardStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def boards(self, ctx: TenantContext, scope_id: str) -> list[Board]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_board(r) for r in await conn.fetch(_BOARDS, ctx.user_id, scope_id)]

    @tenant_query
    async def get_board(self, ctx: TenantContext, board_id: UUID) -> Board:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_BOARD_GET, ctx.user_id, board_id)
        if row is None:
            raise BoardNotFound
        return _board(row)

    @tenant_query
    async def save_board(
        self, ctx: TenantContext, board: Board, now: datetime, *, expected: int | None = None
    ) -> Board:
        check_board(ctx, board)
        args = (
            ctx.user_id,
            board.id,
            board.scope_id,
            board.name,
            board.definition,
            board.baseline_id,
            board.designed_by,
            now,
        )
        async with self._db.tenant_transaction(ctx) as conn:
            if board.baseline_id is not None and not await conn.fetchval(
                _BASELINE, ctx.user_id, board.scope_id, board.baseline_id
            ):
                raise BoardNotFound
            old = (
                await conn.fetchrow(_BOARD_LOCK, ctx.user_id, board.id)
                if expected is not None
                else None
            )
            try:
                if expected is None:
                    row = await conn.fetchrow(_BOARD_INSERT, *args)
                else:
                    row = await conn.fetchrow(_BOARD_UPDATE, *args, expected)
            except asyncpg.ForeignKeyViolationError:
                raise BoardNotFound from None
            except asyncpg.CheckViolationError:
                raise InvalidBoard("definition") from None
            if row is None:
                current = await conn.fetchrow(_BOARD_GET, ctx.user_id, board.id)
                if current is None or current["scope_id"] != board.scope_id:
                    raise BoardNotFound
                raise BoardConflict(current["version"])
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.board.update" if old else "research.board.create",
                board.id,
                board.scope_id,
                before=expected or 0,
                after=row["version"],
                inverse={
                    "private": {
                        "name": old["name"],
                        "definition": old["definition"],
                        "baseline_id": str(old["baseline_id"]) if old["baseline_id"] else None,
                    }
                }
                if old
                else None,
            )
            return _board(row)

    @tenant_query
    async def delete_board(self, ctx: TenantContext, board_id: UUID, expected: int) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            old = await conn.fetchrow(_BOARD_LOCK, ctx.user_id, board_id)
            if old is None:
                raise BoardNotFound
            if old["version"] != expected:
                raise BoardConflict(old["version"])
            await conn.execute(_BOARD_DELETE, ctx.user_id, board_id)
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.board.delete",
                board_id,
                old["scope_id"],
                before=expected,
                after=0,
            )

    @tenant_query
    async def snapshots(self, ctx: TenantContext, scope_id: str) -> list[Snapshot]:
        async with self._db.tenant_transaction(ctx) as conn:
            return [_snapshot(r) for r in await conn.fetch(_SNAPSHOTS, ctx.user_id, scope_id)]

    @tenant_query
    async def get_snapshot(self, ctx: TenantContext, snapshot_id: UUID) -> Snapshot:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_SNAPSHOT_GET, ctx.user_id, snapshot_id)
        if row is None:
            raise BoardNotFound
        return _snapshot(row)

    @tenant_query
    async def save_snapshot(
        self,
        ctx: TenantContext,
        snapshot: Snapshot,
        now: datetime,
        *,
        previous_id: UUID | None = None,
    ) -> Snapshot:
        check_snapshot(ctx, snapshot)
        key = (ctx.user_id, snapshot.scope_id, snapshot.code)
        async with self._db.tenant_transaction(ctx) as conn:
            # Row locks require UPDATE privileges. Use a transaction lock per series
            # (including before v1), keeping the underlying relation append-only.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1::text,73))",
                ":".join(map(str, key)),
            )
            if previous_id is not None:
                prev = await conn.fetchrow(_SNAPSHOT_GET, ctx.user_id, previous_id)
                if prev is None or (prev["scope_id"], prev["code"]) != key[1:]:
                    raise BoardNotFound
            latest = await conn.fetchrow(_LATEST, *key)
            current = latest["version_no"] if latest else 0
            if latest is not None and latest["id"] != previous_id:
                raise BoardConflict(current)
            if snapshot.series_ref is not None and not await conn.fetchval(
                _SERIES, ctx.user_id, snapshot.scope_id, snapshot.series_ref
            ):
                raise BoardNotFound
            try:
                row = await conn.fetchrow(
                    _INSERT_SNAPSHOT,
                    ctx.user_id,
                    snapshot.id,
                    snapshot.scope_id,
                    snapshot.code,
                    snapshot.kind,
                    snapshot.spec,
                    list(snapshot.cells),
                    snapshot.input_hash,
                    snapshot.created_by,
                    snapshot.series_ref,
                    current + 1,
                    now,
                )
            except asyncpg.ForeignKeyViolationError:
                raise BoardNotFound from None
            if row is None:
                raise BoardConflict(current)
            await audit_change(
                self._db,
                conn,
                ctx,
                "research.snapshot.create",
                snapshot.id,
                snapshot.scope_id,
                before=current,
                after=current + 1,
            )
            return _snapshot(row)

    @tenant_query
    async def latest_run(self, ctx: TenantContext, scope_id: str, variant_id: UUID) -> UUID | None:
        async with self._db.tenant_transaction(ctx) as conn:
            found: UUID | None = await conn.fetchval(_LATEST_RUN, ctx.user_id, scope_id, variant_id)
            return found

    @tenant_query
    async def metric_values(
        self, ctx: TenantContext, scope_id: str, run_id: UUID, keys: list[str], step: int | None
    ) -> dict[str, tuple[int, float]]:
        check_metric_request(keys, step)
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_METRICS, ctx.user_id, scope_id, run_id, keys, step)
        if not rows:
            raise BoardNotFound
        return {r["key"]: (r["step"], r["value"]) for r in rows if r["key"] is not None}
