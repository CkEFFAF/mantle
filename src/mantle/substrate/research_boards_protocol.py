"""Project boards, immutable snapshots and exact metric lookup (m32 §2.6)."""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .research_protocol import InvalidResearch, check_scope

type SnapshotKind = Literal["table", "figure"]


class BoardNotFound(LookupError):
    pass


class BoardConflict(ValueError):
    def __init__(self, current: int) -> None:
        self.current = current
        super().__init__("Board or snapshot changed")


class InvalidBoard(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Board:
    id: UUID
    scope_id: str
    name: str
    definition: JsonObject
    baseline_id: UUID | None = None
    designed_by: JsonObject = field(default_factory=dict)
    revision: int = 1
    version: int = 1
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Snapshot:
    id: UUID
    scope_id: str
    code: str
    kind: SnapshotKind
    spec: JsonObject
    cells: tuple[JsonObject, ...]
    input_hash: str
    created_by: JsonObject = field(default_factory=dict)
    series_ref: UUID | None = None
    version_no: int = 1
    created_at: datetime | None = None


def _scope(ctx: TenantContext, scope_id: str) -> None:
    try:
        check_scope(ctx, scope_id)
    except InvalidResearch:
        raise BoardNotFound from None


def check_board(ctx: TenantContext, board: Board) -> None:
    _scope(ctx, board.scope_id)
    if not board.name.strip() or len(board.name) > 120 or not isinstance(board.designed_by, dict):
        raise InvalidBoard("name")
    try:
        size = len(json.dumps(board.definition, ensure_ascii=False, allow_nan=False).encode())
    except (ValueError, TypeError, RecursionError):
        raise InvalidBoard("definition") from None
    if not isinstance(board.definition, dict) or size > 65536:
        raise InvalidBoard("definition")


def check_snapshot(ctx: TenantContext, snapshot: Snapshot) -> None:
    _scope(ctx, snapshot.scope_id)
    if (
        snapshot.kind not in ("table", "figure")
        or not re.fullmatch(r"[TG]-[0-9]{1,10}", snapshot.code)
        or (snapshot.kind == "table") != snapshot.code.startswith("T-")
        or (snapshot.kind == "table" and snapshot.series_ref is not None)
    ):
        raise InvalidBoard("kind")
    if not re.fullmatch(r"[a-f0-9]{64}", snapshot.input_hash):
        raise InvalidBoard("input_hash")
    if (
        not isinstance(snapshot.created_by, dict)
        or not isinstance(snapshot.spec, dict)
        or not all(isinstance(cell, dict) for cell in snapshot.cells)
    ):
        raise InvalidBoard("spec")


def check_metric_request(keys: list[str], step: int | None) -> None:
    if step is not None and not 0 <= step < 2**63:
        raise InvalidBoard("step")
    if any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,127}", key) for key in keys):
        raise InvalidBoard("metric")


class BoardStore(Protocol):
    async def boards(self, ctx: TenantContext, scope_id: str) -> list[Board]: ...
    async def get_board(self, ctx: TenantContext, board_id: UUID) -> Board: ...
    async def save_board(
        self, ctx: TenantContext, board: Board, now: datetime, *, expected: int | None = None
    ) -> Board: ...
    async def delete_board(self, ctx: TenantContext, board_id: UUID, expected: int) -> None: ...
    async def snapshots(self, ctx: TenantContext, scope_id: str) -> list[Snapshot]: ...
    async def get_snapshot(self, ctx: TenantContext, snapshot_id: UUID) -> Snapshot: ...
    async def save_snapshot(
        self,
        ctx: TenantContext,
        snapshot: Snapshot,
        now: datetime,
        *,
        previous_id: UUID | None = None,
    ) -> Snapshot: ...
    async def latest_run(
        self, ctx: TenantContext, scope_id: str, variant_id: UUID
    ) -> UUID | None: ...
    async def metric_values(
        self, ctx: TenantContext, scope_id: str, run_id: UUID, keys: list[str], step: int | None
    ) -> dict[str, tuple[int, float]]: ...
