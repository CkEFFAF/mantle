"""Composable board queries (m32 §4.20) through the fakes and the HTTP preview."""

from uuid import UUID

from mantle.gateway.routes import research_boards
from mantle.research.board_query import catalog, run_query
from mantle.research.boards import Boards
from mantle.substrate.experiments_protocol import ExperimentDraft, MetricPoint
from mantle.substrate.research_boards_fakes import InMemoryBoardStore
from mantle.substrate.research_results_fakes import InMemoryResultStore
from mantle.substrate.research_results_protocol import Result
from mantle.substrate.research_runs_protocol import RunInfo
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, SCOPE

R1, R2, R3 = UUID(int=0xB1), UUID(int=0xB2), UUID(int=0xB3)
# step → (epoch, acc, loss)
CURVES = {
    R1: {1: (1, 0.50, 1.0), 2: (2, 0.60, 0.8), 3: (3, 0.62, 0.7)},
    R2: {1: (1, 0.55, 0.9), 2: (2, 0.70, 0.6), 3: (3, 0.68, 0.6)},
    R3: {1: (1, 0.57, 0.9), 2: (2, 0.72, 0.5), 3: (3, 0.74, 0.5)},
}


async def setup(api):  # noqa: ANN001
    lab = api.lab
    v1 = await lab.variant()
    v2 = await lab.archive.derive(ME, v1.idea_id, "v2", "Edge pooling", parent_id=v1.id)
    lab.queue_store.variants.add((ME.user_id, v2.id))
    store, results = InMemoryBoardStore(), InMemoryResultStore()
    now = lab.clock.now()
    for run, variant in ((R1, v1), (R2, v2), (R3, v2)):
        lab.run_store.experiments.add((ME.user_id, run))
        lab.run_store.variants.add((ME.user_id, variant.id))
        await lab.run_store.save(ME, RunInfo(run, variant.id), now)
        await lab.experiments.create(ME, ExperimentDraft(run, "vision", "cnn"), now)
        points = []
        data: dict[str, dict[int, float]] = {"epoch": {}, "val/acc": {}, "train/loss": {}}
        for step, (ep, acc, loss) in CURVES[run].items():
            points += [MetricPoint("epoch", step, ep, now), MetricPoint("val/acc", step, acc, now)]
            points.append(MetricPoint("train/loss", step, loss, now))
            data["epoch"][step], data["val/acc"][step], data["train/loss"][step] = ep, acc, loss
        await lab.experiments.log(ME, run, points, now)
        store.metrics[ME.user_id, SCOPE, run] = data
        results.runs.add((ME.user_id, run))
    store.latest[ME.user_id, SCOPE, v1.id] = R1
    store.latest[ME.user_id, SCOPE, v2.id] = R3
    for i, run in enumerate((R1, R3)):
        matrix = [[8, 2], [1, 9]] if run == R1 else [[9, 1], [3, 7]]
        payload = {
            "axes": [{"name": "true", "labels": ["a", "b"]}, {"name": "pred"}],
            "values": matrix,
        }
        await results.add(
            ME,
            [
                Result(
                    UUID(int=0xC0 + i), SCOPE, run, "val/confusion", "array", payload, {"epoch": 3}
                )
            ],
            now,
        )
    service = Boards(
        store,
        lab.archive,
        lab.run_store,
        lab.finding_store,
        lab.experiments,
        lab.next_id,
        lab.clock,
        results,
    )
    api.app.dependency_overrides[research_boards.boards] = lambda: service
    return service, results


async def test_rows_points_and_transforms_compose(api) -> None:  # noqa: ANN001
    service, results = await setup(api)
    q = {
        "select": {"idea": "cnn"},
        "metrics": ["val/*"],
        "point": {"mode": "at", "axis": "epoch", "value": 2},
        "transforms": [{"op": "delta", "ref": "parent"}],
    }
    out = await run_query(service, results, ME, SCOPE, q)
    assert out["kind"] == "frame" and out["columns"] == ["val/acc"]
    v1, v2 = out["rows"]
    assert (v1["values"]["val/acc"], v1["at"]) == (0.6, {"step": 2, "epoch": 2})
    assert v2["values"]["val/acc"] == 0.72 and abs(v2["values"]["val/acc:delta"] - 0.12) < 1e-9
    assert v2["grades"]["val/acc"]["code"].startswith("up")
    seeds = await run_query(
        service,
        results,
        ME,
        SCOPE,
        {
            "select": {"idea": "cnn", "runs": "all"},
            "metrics": ["val/acc"],
            "point": {"mode": "best", "by": "val/acc"},
            "transforms": [{"op": "aggregate"}, {"op": "sort", "by": "val/acc"}],
        },
    )
    top, base = seeds["rows"]
    assert top["label"] == "cnn/v2" and top["runs"] == 2
    assert abs(top["values"]["val/acc"] - 0.72) < 1e-9  # mean of best 0.70 and 0.74
    assert top["values"]["val/acc:n"] == 2 and top["values"]["val/acc:std"] > 0
    assert base["values"]["val/acc"] == 0.62
    lines = await run_query(
        service,
        results,
        ME,
        SCOPE,
        {
            "view": "line",
            "select": {"rows": [{"variant": "cnn/v1"}, {"run": str(R2), "label": "seed 2"}]},
            "metrics": ["train/loss"],
            "point": {"mode": "series", "axis": "epoch"},
        },
    )
    assert lines["kind"] == "series" and lines["axis"] == "epoch"
    assert lines["series"][1]["label"] == "seed 2"
    assert lines["series"][0]["points"] == [[1, 1.0], [2, 0.8], [3, 0.7]]


async def test_structured_results_and_catalog(api) -> None:  # noqa: ANN001
    service, results = await setup(api)
    out = await run_query(
        service,
        results,
        ME,
        SCOPE,
        {
            "view": "heatmap",
            "select": {"rows": [{"variant": "cnn/v1"}, {"variant": "cnn/v2"}]},
            "result": "val/confusion",
            "point": {"mode": "at", "axis": "epoch", "value": 3},
            "transforms": [{"op": "normalize", "axis": "row"}, {"op": "top_cells", "n": 1}],
        },
    )
    first, second = out["items"]
    assert first["payload"]["values"][0] == [0.8, 0.2]
    assert second["top"] == [{"value": 0.3, "index": [1, 0], "labels": ["b", "0"]}]
    diff = await run_query(
        service,
        results,
        ME,
        SCOPE,
        {
            "select": {"idea": "cnn"},
            "result": "val/confusion",
            "transforms": [{"op": "diff", "ref": 0}],
        },
    )
    assert diff["items"][1]["payload"]["values"] == [[1, -1], [2, -2]]
    found = await catalog(service, results, ME, SCOPE)
    keys = {m["key"]: m for m in found["metrics"]}
    assert keys["val/acc"]["runs"] == 3 and "epoch" in found["axes"]
    assert found["results"][0]["key"] == "val/confusion"


async def test_http_preview_and_saved_query_widgets(api) -> None:  # noqa: ANN001
    await setup(api)
    api.token("experiments.read", "experiments.write")
    q = {"select": {"rows": [{"variant": "cnn/v2"}]}, "metrics": ["val/acc"]}
    preview = await api.client.post("board-query", json={"scope": SCOPE, "query": q})
    assert preview.status_code == 200, preview.text
    assert preview.json()["rows"][0]["values"]["val/acc"] == 0.74
    bad = await api.client.post(
        "board-query", json={"scope": SCOPE, "query": {"select": {}, "metrics": ["x"]}}
    )
    assert bad.status_code == 422
    board = {"name": "Q", "scope": SCOPE, "definition": {"widgets": [{"type": "query", **q}]}}
    made = await api.client.post("boards", json=board)
    assert made.status_code == 201, made.text
    refreshed = (await api.client.post(f"boards/{made.json()['id']}/refresh")).json()
    assert refreshed["widgets"][0]["rows"][0]["values"]["val/acc"] == 0.74
    cat = await api.client.get("board-catalog", params={"scope": SCOPE})
    assert cat.status_code == 200 and cat.json()["axes"][0] == "step"
