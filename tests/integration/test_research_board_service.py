"""Use a real project, baseline and metric stream through the comparison service."""

from itertools import count

import pytest
from research_fixtures import ME, RUN, SCOPE, SECOND, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db
from test_research_boards_store import BASE
from test_research_boards_store import board_db as board_db

from mantle.core.fakes import FakeClock
from mantle.research.archive import Archive
from mantle.research.boards import Boards
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_boards import PostgresBoardStore
from mantle.substrate.research_boards_protocol import Board
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_runs import PostgresRunInfoStore


@pytest.mark.integration
async def test_postgres_refresh_and_freeze_preserve_exact_source(board_db):
    counter = count(901)

    def ids():
        return uid(next(counter))

    clock = FakeClock()
    store = PostgresBoardStore(board_db)
    service = Boards(
        store,
        Archive(PostgresResearchStore(board_db), ids, clock.now),
        PostgresRunInfoStore(board_db),
        PostgresFindingStore(board_db),
        PostgresExperimentStore(board_db),
        ids,
        clock,
    )
    definition = {
        "widgets": [
            {
                "type": "tile",
                "metric": "m",
                "run": {"run": str(RUN), "pick": "step:2"},
                "delta_vs": "board_baseline",
            },
            {"type": "line", "metric": "m", "runs": [{"variant": "tail/v1"}]},
        ]
    }
    board = await service.save(ME, Board(ids(), SCOPE, "Tail", definition, BASE))
    output = await service.refresh(ME, await store.get_board(ME, board.id))
    tile, line = output["widgets"]
    assert tile["delta"] == -1
    assert "reported_with_unfinished" in tile["warnings"]
    assert line["cells"][0]["run_id"] == str(SECOND)
    spec = {
        "rows": [{"kind": "run", "id": str(RUN), "label": "CNN", "pick": "step:2"}],
        "metrics": [{"key": "m", "label": "mIoU"}],
    }
    for kind in ("figure", "table"):
        snap = await service.freeze(ME, SCOPE, kind, spec)
        persisted = await store.get_snapshot(ME, snap.id)
        (cell,) = persisted.cells
        assert cell["value"] == 2 and cell["source"]["step"] == 2
        if kind == "figure":
            assert cell["points"] == [[1, 1.0], [2, 2.0]]
        assert await service.status(ME, persisted) == {"stale": False, "changes": []}
        new = await service.freeze(ME, SCOPE, kind, spec, previous=persisted)
        assert new.input_hash == snap.input_hash and new.version_no == 2
