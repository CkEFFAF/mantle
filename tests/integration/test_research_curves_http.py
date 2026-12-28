"""Several variants' runs, and several runs' curves, in one request over HTTP and PostgreSQL."""

from unittest.mock import AsyncMock

import psycopg
import pytest
from conftest import psycopg_url
from test_group_store import group_db as group_db
from test_research_lookup_http import _token
from test_research_store import ME, NOW, SCOPE, THEM, uid
from test_research_store import archive_db as archive_db

from mantle.gateway.routes import research_runs, research_sync
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentDraft, MetricPoint
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_protocol import Idea, Variant
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo
from tests.unit.test_research_routes import api as api

pytestmark = pytest.mark.integration

ONE, TWO, EMPTY = uid(641), uid(642), uid(643)
FIRST, SECOND = uid(651), uid(652)


@pytest.fixture
async def gateway(api, archive_db, migrated_database, monkeypatch):
    for module in (research_runs, research_sync):
        monkeypatch.setattr(module, "identity_database", AsyncMock(return_value=archive_db))
    api.app.dependency_overrides.pop(research_runs.runs)
    archive = PostgresResearchStore(archive_db)
    await archive.save_idea(ME, Idea(uid(640), SCOPE, "curves", "Curves"), NOW)
    for n, variant in enumerate((ONE, TWO, EMPTY)):
        await archive.save_variant(ME, Variant(variant, uid(640), f"c{n}", "Curve"), NOW)
    experiments, runs = PostgresExperimentStore(archive_db), PostgresRunInfoStore(archive_db)
    for run, variant in ((FIRST, ONE), (SECOND, TWO)):
        await experiments.create(ME, ExperimentDraft(run, "hub", "x"), NOW)
        await runs.save(ME, RunInfo(run, variant, end_reason="finished"), NOW)
    points = [MetricPoint(k, s, s / 2, NOW) for k in ("val/a", "val/b") for s in (1, 2, 3)]
    await experiments.log(ME, FIRST, points, NOW)
    api.browser(ME)
    yield api
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("DELETE FROM public.research_runs WHERE owner_id=%s", (ME.user_id,))
        conn.execute("DELETE FROM public.experiments WHERE id=ANY(%s)", ([FIRST, SECOND],))


async def test_runs_and_curves_of_several_at_once(gateway):
    client = gateway.client
    listed = await client.get("runs", params={"variant_id": [str(EMPTY), str(TWO), str(ONE)]})
    assert [r["experiment_id"] for r in listed.json()] == [str(SECOND), str(FIRST)]
    alone = await client.get("runs", params={"variant_id": str(ONE)})
    assert alone.json() == [listed.json()[1]]

    curves = await client.get("runs/curves", params={"run_id": [str(FIRST), str(SECOND)]})
    line = {"steps": [1, 2, 3], "values": [0.5, 1.0, 1.5]}
    assert curves.json() == [
        {"run_id": str(FIRST), "series": [{"key": "val/a", **line}, {"key": "val/b", **line}]}
    ]


async def test_limits_grants_and_other_tenants(gateway):
    client, curves = gateway.client, {"run_id": str(FIRST)}
    many = [str(uid(700 + n)) for n in range(51)]
    assert (await client.get("runs/curves")).status_code == 422
    assert (await client.get("runs/curves", params={"run_id": many})).status_code == 422
    assert (await client.get("runs", params={"variant_id": many})).status_code == 422
    gateway.browser(THEM)
    assert (await client.get("runs/curves", params=curves)).json() == []
    others = await client.get("runs", params={"variant_id": [str(ONE), str(TWO)]})
    assert others.json() == []
    _token(gateway, "artifacts.read")
    assert (await client.get("runs/curves", params=curves)).status_code == 403
    gateway.app.dependency_overrides.clear()
    assert (await client.get("runs/curves", params=curves)).status_code == 401
