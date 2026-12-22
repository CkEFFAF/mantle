"""Research boards, immutable versions and non-sampled metrics against both stores."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import LATER, ME, NOW, RUN, SCOPE, SECOND, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.substrate.database import Database
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import MetricPoint
from mantle.substrate.research_boards import PostgresBoardStore
from mantle.substrate.research_boards_fakes import InMemoryBoardStore
from mantle.substrate.research_boards_protocol import (
    Board,
    BoardConflict,
    BoardNotFound,
    BoardStore,
    InvalidBoard,
    Snapshot,
)
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_findings_protocol import Baseline
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo

BASE = uid(173)
BOARD = Board(uid(174), SCOPE, "Tail metrics", {"widgets": []}, BASE)
SNAP = Snapshot(uid(175), SCOPE, "T-01", "table", {"rows": []}, ({"value": 0.45},), "a" * 64)
OTHER = SCOPE + "-other"


@pytest.fixture
async def board_db(
    research_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        await PostgresFindingStore(research_db).save_baseline(
            ME,
            Baseline(
                BASE,
                SCOPE,
                "B-01",
                "Baseline",
                "reported",
                "fold",
                "val",
                metrics={"m": 3},
                citation="Paper",
            ),
            NOW,
        )
        runs = PostgresRunInfoStore(research_db)
        # Equal experiment creation times. A later metadata write must not move the older run first.
        await runs.save(ME, RunInfo(SECOND, VARIANT), NOW)
        await runs.save(ME, RunInfo(RUN, VARIANT), LATER)
        await PostgresExperimentStore(research_db).log(
            ME,
            RUN,
            [MetricPoint("m", step, float(step), NOW) for step in (1, 2, 2000)]
            + [MetricPoint("loss", 2, 0.3, NOW)],
            NOW,
        )
        yield research_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.research_boards WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_snapshots WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(sql, ([ME.user_id, THEM.user_id],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> BoardStore:
    if request.param == "postgres":
        return PostgresBoardStore(request.getfixturevalue("board_db"))
    fake = InMemoryBoardStore()
    fake.baselines[(ME.user_id, BASE)] = SCOPE
    fake.metrics[(ME.user_id, SCOPE, RUN)] = {"m": {1: 1.0, 2: 2.0, 2000: 2000.0}, "loss": {2: 0.3}}
    fake.metrics[(ME.user_id, SCOPE, SECOND)] = {}
    fake.latest[(ME.user_id, SCOPE, VARIANT)] = SECOND
    return fake


async def test_owner_and_project_are_checked_on_every_query(store: BoardStore) -> None:
    await store.save_board(ME, BOARD, NOW)
    await store.save_snapshot(ME, SNAP, NOW)
    for ctx, scope in ((ME, OTHER), (THEM, SCOPE)):
        assert await store.boards(ctx, scope) == []
        assert await store.snapshots(ctx, scope) == []
        assert await store.latest_run(ctx, scope, VARIANT) is None
        with pytest.raises(BoardNotFound):
            await store.metric_values(ctx, scope, RUN, ["m"], 2)
        with pytest.raises(BoardNotFound):
            await store.save_board(ctx, replace(BOARD, id=uid(178), scope_id=scope), NOW)
        with pytest.raises(BoardNotFound):
            await store.save_snapshot(
                ctx, replace(SNAP, id=uid(179), scope_id=scope), NOW, previous_id=SNAP.id
            )
    with pytest.raises(BoardNotFound):
        await store.get_board(THEM, BOARD.id)
    with pytest.raises(BoardNotFound):
        await store.delete_board(THEM, BOARD.id, 1)
    with pytest.raises(BoardNotFound):
        await store.get_snapshot(THEM, SNAP.id)
    with pytest.raises(BoardNotFound):
        await store.save_board(
            THEM,
            replace(BOARD, scope_id=f"user:{THEM.user_id}/project:research", baseline_id=None),
            NOW,
            expected=1,
        )


async def test_a_board_is_removed_only_at_the_version_seen(store: BoardStore) -> None:
    await store.save_board(ME, BOARD, NOW)
    with pytest.raises(BoardConflict):
        await store.delete_board(ME, BOARD.id, 2)
    await store.delete_board(ME, BOARD.id, 1)
    assert await store.boards(ME, SCOPE) == []
    with pytest.raises(BoardNotFound):
        await store.delete_board(ME, BOARD.id, 1)


async def test_board_concurrent_edits_are_versioned(store: BoardStore) -> None:
    board = await store.save_board(ME, BOARD, NOW)
    assert board == replace(BOARD, updated_at=NOW)
    results = await asyncio.gather(
        *(
            store.save_board(ME, replace(board, name=name), LATER, expected=1)
            for name in ("recall", "precision")
        ),
        return_exceptions=True,
    )
    assert [r.current for r in results if isinstance(r, BoardConflict)] == [2]
    saved = await store.get_board(ME, board.id)
    assert saved in results and saved.version == saved.revision == 2
    assert await store.boards(ME, SCOPE) == [saved]
    with pytest.raises(BoardConflict):
        await store.save_board(ME, BOARD, NOW)
    with pytest.raises(InvalidBoard):
        await store.save_board(
            ME, replace(BOARD, definition={"x": "文" * 30000}), LATER, expected=2
        )
    assert await store.get_board(ME, BOARD.id) == saved


async def test_snapshot_concurrency_preserves_previous_cells_and_filters_history(
    store: BoardStore,
) -> None:
    original = await store.save_snapshot(ME, SNAP, NOW)
    results = await asyncio.gather(
        *(
            store.save_snapshot(
                ME,
                replace(original, id=uid(n), cells=({"value": n},), input_hash="b" * 64),
                LATER,
                previous_id=original.id,
            )
            for n in (181, 182)
        ),
        return_exceptions=True,
    )
    assert [r.current for r in results if isinstance(r, BoardConflict)] == [2]
    [latest] = await store.snapshots(ME, SCOPE)
    assert latest in results and latest.version_no == 2 and latest.created_at == LATER
    latest.cells[0]["value"] = "mutated"
    assert (await store.get_snapshot(ME, latest.id)).cells[0]["value"] in (181, 182)
    assert await store.get_snapshot(ME, original.id) == original == replace(SNAP, created_at=NOW)
    with pytest.raises(BoardConflict):
        await store.save_snapshot(ME, replace(original, id=uid(183)), NOW)
    with pytest.raises(BoardNotFound):
        await store.save_snapshot(
            ME, replace(original, id=uid(183), code="T-02"), NOW, previous_id=latest.id
        )


async def test_figure_and_invalid_snapshot_metadata(store: BoardStore) -> None:
    figure = replace(SNAP, code="G-1", kind="figure")
    for bad in (
        replace(SNAP, kind="figure"),
        replace(SNAP, input_hash="short"),
        replace(SNAP, series_ref=uid(195)),
    ):
        with pytest.raises(InvalidBoard):
            await store.save_snapshot(ME, bad, NOW)
    with pytest.raises(BoardNotFound):
        await store.save_snapshot(ME, replace(figure, series_ref=uid(195)), NOW)
    assert await store.save_snapshot(ME, figure, NOW) == replace(figure, created_at=NOW)


async def test_metrics_match_exact_step_or_latest_per_key_without_sampling(
    store: BoardStore,
) -> None:
    assert await store.latest_run(ME, SCOPE, VARIANT) == SECOND
    assert await store.metric_values(ME, SCOPE, RUN, ["m", "loss", "missing"], None) == {
        "m": (2000, 2000.0),
        "loss": (2, 0.3),
    }
    assert await store.metric_values(ME, SCOPE, RUN, ["m", "loss"], 2) == {
        "m": (2, 2.0),
        "loss": (2, 0.3),
    }
    assert await store.metric_values(ME, SCOPE, RUN, ["m"], 3) == {}
    assert await store.metric_values(ME, SCOPE, SECOND, ["m"], None) == {}
    with pytest.raises(InvalidBoard):
        await store.metric_values(ME, SCOPE, RUN, ["m"], -1)
    with pytest.raises(InvalidBoard):
        await store.metric_values(ME, SCOPE, RUN, ["m;bad"], None)
