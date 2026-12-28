"""Board refresh and snapshot provenance through the authenticated HTTP routes."""

from mantle.gateway.routes import research_boards
from mantle.research.boards import Boards
from mantle.substrate.experiments_protocol import ExperimentDraft, MetricPoint
from mantle.substrate.research_boards_fakes import InMemoryBoardStore
from mantle.substrate.research_runs_protocol import RunInfo
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, RUN, SCOPE


async def setup_board(api):
    lab = api.lab
    var = await lab.variant()
    lab.run_store.experiments.add((ME.user_id, RUN))
    lab.run_store.variants.add((ME.user_id, var.id))
    now = lab.clock.now()
    await lab.run_store.save(ME, RunInfo(RUN, var.id), now)
    await lab.experiments.create(ME, ExperimentDraft(RUN, "vision", "cnn"), now)
    await lab.experiments.log(
        ME, RUN, [MetricPoint("acc", 1, 0.6, now), MetricPoint("acc", 2, 0.7, now)], now
    )
    store = InMemoryBoardStore()
    store.latest[ME.user_id, SCOPE, var.id] = RUN
    store.metrics[ME.user_id, SCOPE, RUN] = {"acc": {1: 0.6, 2: 0.7}}
    service = Boards(
        store,
        lab.archive,
        lab.run_store,
        lab.finding_store,
        lab.experiments,
        lab.next_id,
        lab.clock,
    )
    api.app.dependency_overrides[research_boards.boards] = lambda: service
    api.browser()
    spec = {
        "rows": [{"kind": "variant", "id": str(var.id), "label": "V"}],
        "metrics": [{"key": "acc", "label": "ACC", "goal": "max"}],
        "eval_set": "val",
    }
    return store, spec


async def test_refresh_widgets_are_deterministic_and_writes_are_versioned(api):
    await setup_board(api)
    ref = {"variant": "cnn/v1"}
    definition = {
        "widgets": [
            {"type": "tile", "metric": "acc", "run": ref, "delta_vs": "board_baseline"},
            {"type": "line", "metric": "acc", "runs": [ref], "baseline_curve": True},
            {"type": "bars", "metric_prefix": "val/", "keys": ["loss"], "runs": [ref]},
            {"type": "table", "rows": [ref], "metrics": ["acc"]},
        ]
    }
    body = {"name": "Tracking", "definition": definition}
    r = await api.client.post("boards", json=dict(body, scope=SCOPE))
    assert r.status_code == 201, r.text
    path = "boards/" + r.json()["id"]
    assert (await api.client.get("boards", params={"scope": SCOPE})).json() == [r.json()]
    first = (await api.client.post(path + "/refresh")).json()
    assert first == (await api.client.post(path + "/refresh")).json()
    tile, line, bars, table = first["widgets"]
    assert tile["cells"][0]["value"] == 0.7
    assert "missing_baseline" in tile["warnings"]
    assert line["cells"][0]["points"] == [[1, 0.6], [2, 0.7]]
    assert "missing_value" in bars["warnings"]
    assert table["cells"] == tile["cells"]
    update = dict(body, version=1)
    assert (await api.client.put(path, json=update)).json()["version"] == 2
    assert (await api.client.put(path, json=update)).status_code == 409
    api.browser(OTHER)
    assert (await api.client.get(path)).status_code == 404
    assert (await api.client.post(path + "/refresh")).status_code == 404
    assert (await api.client.delete(path, params={"version": 2})).status_code == 404
    api.browser(ME)
    assert (await api.client.delete(path)).status_code == 422
    assert (await api.client.delete(path, params={"version": 1})).status_code == 409
    assert (await api.client.delete(path, params={"version": 2})).status_code == 204
    assert (await api.client.get(path)).status_code == 404


async def test_new_step_same_value_still_stales_snapshot_and_retains_previous_version(api):
    store, spec = await setup_board(api)
    body = {"scope": SCOPE, "spec": spec}
    first = await api.client.post("snapshots", json=body)
    assert first.status_code == 201, first.text
    original = first.json()
    path = "snapshots/" + original["id"]
    assert (await api.client.get(path + "/status")).json() == {"stale": False, "changes": []}
    store.metrics[ME.user_id, SCOPE, RUN]["acc"][3] = 0.7
    result = (await api.client.get(path + "/status")).json()
    assert result["stale"]
    (change,) = result["changes"]
    assert change["old"]["step"] == 2 and change["new"]["step"] == 3
    version = (await api.client.post(path + "/versions")).json()
    assert version["input_hash"] != original["input_hash"]
    assert version["code"] == original["code"] and version["version_no"] == 2
    assert (await api.client.post(path + "/versions")).status_code == 409
    assert (await api.client.get(path)).json() == original
    api.browser(OTHER)
    assert (await api.client.get(path + "/status")).status_code == 404
    assert (await api.client.post(path + "/versions")).status_code == 404
    assert (await api.client.post("snapshots", json=body)).status_code == 404


async def test_export_is_read_only_and_does_not_invent_best_or_test_values(api):
    _, spec = await setup_board(api)
    row = spec["rows"][0]
    row["pick"] = "step:1"
    body = {"scope": SCOPE, "spec": spec}
    fig = (await api.client.post("snapshots", json=dict(body, kind="figure"))).json()
    assert fig["cells"][0]["points"] == [[1, 0.6]]
    api.token("experiments.read")
    assert (await api.client.post("snapshots", json=body)).status_code == 403
    for fmt in ("markdown", "latex", "csv"):
        result = await api.client.post("exports/table", json=dict(body, format=fmt))
        assert result.status_code == 200, result.text
        assert "0.6" in result.json()["text"]
        assert "unfinished_run" in result.json()["warnings"]
    row["pick"] = "best_val"
    for evaluation in ("val", "test"):
        spec["eval_set"] = evaluation
        result = await api.client.post("exports/table", json=dict(body, format="csv"))
        assert "missing_value" in result.json()["warnings"]
    row["pick"] = "invalid-private-input"
    result = await api.client.post("exports/table", json=dict(body, format="csv"))
    assert result.status_code == 422 and "invalid-private-input" not in result.text
    row["pick"] = "latest"
    body["scope"] = SCOPE + "2"
    assert (
        await api.client.post("exports/table", json=dict(body, format="csv"))
    ).status_code == 404


async def test_a_table_can_show_the_mean_of_the_late_evaluations(api):
    _, spec = await setup_board(api)
    table = {"scope": SCOPE, "format": "csv"}
    spec["rows"][0]["pick"] = "mean:1-2"
    got = (await api.client.post("exports/table", json={**table, "spec": spec})).json()
    assert [round(cell["value"], 6) for cell in got["cells"]] == [0.65]
    spec["rows"][0]["pick"] = "mean:7-9"
    got = (await api.client.post("exports/table", json={**table, "spec": spec})).json()
    assert got["cells"][0]["value"] is None
    spec["rows"][0]["pick"] = "mean:2"
    assert (await api.client.post("exports/table", json={**table, "spec": spec})).status_code == 422
