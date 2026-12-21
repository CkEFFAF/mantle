"""Structured result endpoints (m32 §4.19): grants, project isolation, validation, success."""

from uuid import UUID

import pytest

from mantle.gateway.routes import research_results
from mantle.substrate.research_results_fakes import InMemoryResultStore
from mantle.substrate.research_results_protocol import ResultNotFound
from tests.unit.test_research_routes import Gateway
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE

RUN = UUID(int=0x77)
MATRIX = {"axes": [{"name": "t", "labels": ["a", "b"]}, {"name": "p"}], "values": [[1, 2], [3, 4]]}


@pytest.fixture
def results(api: Gateway, monkeypatch: pytest.MonkeyPatch) -> InMemoryResultStore:
    store = InMemoryResultStore()
    store.runs.add((ME.user_id, RUN))
    api.app.dependency_overrides[research_results.store] = lambda: store

    async def scope_of(request, principal, run_id):  # noqa: ANN001
        if principal.user_id != ME.user_id or run_id != RUN:
            raise ResultNotFound
        return SCOPE

    monkeypatch.setattr(research_results, "run_scope", scope_of)
    return store


async def test_write_read_and_catalog(api: Gateway, results: InMemoryResultStore) -> None:
    api.token("experiments.read", "experiments.write")
    item = {"key": "val/confusion", "kind": "array", "at": {"epoch": 3}, "payload": MATRIX}
    added = await api.client.post(f"runs/{RUN}/results", json={"items": [item]})
    assert added.status_code == 201 and added.json()["saved"] == 1
    read = await api.client.get(
        "results", params={"scope": SCOPE, "run_id": str(RUN), "key": "val/confusion"}
    )
    assert read.status_code == 200
    (row,) = read.json()
    assert row["payload"] == MATRIX and row["at"] == {"epoch": 3}
    catalog = (await api.client.get("results/catalog", params={"scope": SCOPE})).json()
    assert catalog[0]["key"] == "val/confusion" and catalog[0]["axes"][0] == {
        "name": "t",
        "size": 2,
    }


async def test_denied_invalid_and_foreign(api: Gateway, results: InMemoryResultStore) -> None:
    item = {"key": "k", "kind": "table", "payload": {"columns": ["a"], "rows": [[1]]}}
    api.token("experiments.read")
    assert (await api.client.post(f"runs/{RUN}/results", json={"items": [item]})).status_code == 403
    api.token("experiments.read", "experiments.write")
    bad = {**item, "payload": {"columns": ["a"], "rows": [[1, 2]]}}
    assert (await api.client.post(f"runs/{RUN}/results", json={"items": [bad]})).status_code == 422
    assert (await api.client.post(f"runs/{RUN}/results", json={"items": []})).status_code == 422
    api.browser(OTHER)
    assert (await api.client.post(f"runs/{RUN}/results", json={"items": [item]})).status_code == 404
    other = await api.client.get("results/catalog", params={"scope": SCOPE})
    assert other.status_code == 404
