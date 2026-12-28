"""Research boards, versioned comparisons and read-only exports."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.research.archive import Archive
from mantle.research.boards import Boards, warnings
from mantle.research.exports import export_table
from mantle.substrate.database import Database
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_boards import PostgresBoardStore
from mantle.substrate.research_boards_protocol import Board, BoardConflict, SnapshotKind
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_results import PostgresResultStore
from mantle.substrate.research_runs import PostgresRunInfoStore

from ..authentication import identity_database
from .research import SdkReader, SdkWriter, check_scope_owner

router = APIRouter(
    prefix="/v1/research",
    tags=["research"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422)},
)
_META = {"x-mantle-idempotent": False}
Scope = Annotated[str, Query(min_length=1, max_length=1024)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, allow_inf_nan=False)


class BoardBody(_Body):
    name: str = Field(min_length=1, max_length=120)
    definition: JsonObject
    baseline_id: UUID | None = None


class NewBoard(BoardBody):
    scope: str = Field(min_length=1, max_length=1024)


class ChangeBoard(BoardBody):
    version: int = Field(ge=1)


class Comparison(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    spec: JsonObject


class QueryBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    query: JsonObject


class Freeze(Comparison):
    kind: SnapshotKind = "table"


class Export(Comparison):
    format: Literal["markdown", "csv", "latex"]
    options: JsonObject = Field(default_factory=dict)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except BoardConflict as error:
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "Board or snapshot changed",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    except LookupError:
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None
    except ValueError:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid comparison", status_code=422
        ) from None


async def boards(request: Request) -> Boards:
    db = await identity_database(request)
    ids: IdSource = request.app.state.research_ids
    clock: Clock = request.app.state.research_clock
    return build_boards(db, ids, clock)


def build_boards(db: Database, ids: IdSource, clock: Clock) -> Boards:
    return Boards(
        PostgresBoardStore(db),
        Archive(PostgresResearchStore(db), ids, clock.now),
        PostgresRunInfoStore(db),
        PostgresFindingStore(db),
        PostgresExperimentStore(db),
        ids,
        clock,
        PostgresResultStore(db),
    )


Service = Annotated[Boards, Depends(boards)]


@router.get("/boards")
async def list_boards(principal: SdkReader, service: Service, scope: Scope) -> list[dict[str, Any]]:
    check_scope_owner(principal, scope)
    with _errors():
        return [asdict(b) for b in await service.store.boards(principal.tenant(), scope)]


@router.post("/boards", status_code=201, openapi_extra=_META)
async def create_board(body: NewBoard, principal: SdkWriter, service: Service) -> dict[str, Any]:
    check_scope_owner(principal, body.scope)
    with _errors():
        new = Board(
            service.ids(),
            body.scope,
            body.name,
            body.definition,
            body.baseline_id,
            {"kind": "user", "id": str(principal.user_id)},
        )
        return asdict(await service.save(principal.tenant(), new))


@router.get("/boards/{board_id}")
async def get_board(board_id: UUID, principal: SdkReader, service: Service) -> dict[str, Any]:
    with _errors():
        return asdict(await service.store.get_board(principal.tenant(), board_id))


@router.put("/boards/{board_id}", openapi_extra=_META)
async def update_board(
    board_id: UUID, body: ChangeBoard, principal: SdkWriter, service: Service
) -> dict[str, Any]:
    with _errors():
        ctx = principal.tenant()
        current = await service.store.get_board(ctx, board_id)
        changed = replace(
            current, name=body.name, definition=body.definition, baseline_id=body.baseline_id
        )
        return asdict(await service.save(ctx, changed, body.version))


@router.delete("/boards/{board_id}", status_code=204, openapi_extra=_META)
async def delete_board(
    board_id: UUID,
    principal: SdkWriter,
    service: Service,
    version: Annotated[int, Query(ge=1, le=2_147_483_647)],
) -> Response:
    """Remove a board. The runs it shows and the frozen snapshots stay."""
    with _errors():
        await service.store.delete_board(principal.tenant(), board_id, version)
    return Response(status_code=204)


@router.post("/board-query", openapi_extra=_META)
async def preview_query(body: QueryBody, principal: SdkReader, service: Service) -> JsonObject:
    """Evaluate one composable query (m32 §4.20) without saving it: the editor's live preview."""
    from mantle.research.board_query import run_query

    check_scope_owner(principal, body.scope)
    with _errors():
        return await run_query(
            service, service.results, principal.tenant(), body.scope, dict(body.query)
        )


@router.get("/board-catalog")
async def board_catalog(principal: SdkReader, service: Service, scope: Scope) -> JsonObject:
    """Scalar keys, axis candidates and structured result keys a board can use."""
    from mantle.research.board_query import catalog

    check_scope_owner(principal, scope)
    with _errors():
        return await catalog(service, service.results, principal.tenant(), scope)


@router.post("/boards/{board_id}/refresh", openapi_extra=_META)
async def refresh(board_id: UUID, principal: SdkReader, service: Service) -> JsonObject:
    with _errors():
        ctx = principal.tenant()
        return await service.refresh(ctx, await service.store.get_board(ctx, board_id))


@router.get("/snapshots")
async def snapshots(principal: SdkReader, service: Service, scope: Scope) -> list[dict[str, Any]]:
    check_scope_owner(principal, scope)
    with _errors():
        return [asdict(s) for s in await service.store.snapshots(principal.tenant(), scope)]


@router.post("/snapshots", status_code=201, openapi_extra=_META)
async def freeze(body: Freeze, principal: SdkWriter, service: Service) -> dict[str, Any]:
    check_scope_owner(principal, body.scope)
    with _errors():
        return asdict(await service.freeze(principal.tenant(), body.scope, body.kind, body.spec))


@router.get("/snapshots/{snapshot_id}")
async def snapshot(snapshot_id: UUID, principal: SdkReader, service: Service) -> dict[str, Any]:
    with _errors():
        return asdict(await service.store.get_snapshot(principal.tenant(), snapshot_id))


@router.get("/snapshots/{snapshot_id}/status")
async def snapshot_status(snapshot_id: UUID, principal: SdkReader, service: Service) -> JsonObject:
    with _errors():
        ctx = principal.tenant()
        return await service.status(ctx, await service.store.get_snapshot(ctx, snapshot_id))


@router.post("/snapshots/{snapshot_id}/versions", status_code=201, openapi_extra=_META)
async def new_version(snapshot_id: UUID, principal: SdkWriter, service: Service) -> dict[str, Any]:
    with _errors():
        ctx = principal.tenant()
        prev = await service.store.get_snapshot(ctx, snapshot_id)
        return asdict(await service.freeze(ctx, prev.scope_id, prev.kind, prev.spec, previous=prev))


@router.post("/exports/table", openapi_extra=_META)
async def export(body: Export, principal: SdkReader, service: Service) -> JsonObject:
    check_scope_owner(principal, body.scope)
    with _errors():
        cells = await service.cells(principal.tenant(), body.scope, body.spec)
        return {
            "text": export_table(body.spec, cells, body.format, body.options),
            "warnings": list(warnings(cells)),
            # What the text shows, for a picture of the same table.
            "cells": [
                {k: cell[k] for k in ("row", "col", "value", "unfinished")} for cell in cells
            ],
        }
