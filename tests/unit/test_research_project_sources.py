"""Reject unrelated sources before a project counter, evidence link, or approval changes."""

import pytest

from mantle.substrate.experiments_protocol import ExperimentDraft, MetricPoint
from mantle.substrate.research_findings_protocol import (
    FindingConflict,
    FindingNotFound,
    InvalidFinding,
)
from mantle.substrate.research_runs_protocol import RunInfo
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, RUN, SCOPE, Lab

OTHER_SCOPE = SCOPE + "-other"
POINT = {"rule": "last", "path": "checkpoint"}


async def setup(lab, *, legacy=False, project="vision"):
    left = await lab.variant()
    idea = await lab.archive.create_idea(ME, OTHER_SCOPE, "cnn", "Other project")
    right = await lab.archive.derive(ME, idea.id, "v1", "Other")
    lab.finding_store.variants.add((ME.user_id, right.id))
    lab.finding_store.experiments.add((ME.user_id, RUN))
    now = lab.clock.now()
    await lab.experiments.create(ME, ExperimentDraft(RUN, project, "lab"), now)
    await lab.experiments.log(ME, RUN, [MetricPoint("acc", 1, 0.65, now)], now)
    if not legacy:
        lab.run_store.experiments.add((ME.user_id, RUN))
        lab.run_store.variants.add((ME.user_id, left.id))
        await lab.run_store.save(ME, RunInfo(RUN, left.id), now)
    return left, right


async def test_cannot_copy_evidence_or_metrics_into_another_project(api):
    left, right = await setup(api.lab)
    api.browser()
    for kind, target in (("variant", left.id), ("run", RUN)):
        resp = await api.client.post(
            "findings",
            json={
                "scope": OTHER_SCOPE,
                "kind": "result",
                "title": "private",
                "evidence": [{"kind": kind, "id": str(target)}],
            },
        )
        assert resp.status_code == 404 and "private" not in resp.text
    resp = await api.client.post(
        f"variants/{right.id}/test-evals", json={"run_id": str(RUN), "checkpoint": POINT}
    )
    assert resp.status_code == 404
    assert not await api.lab.finding_store.test_evals(ME, right.id)
    data = {
        "scope": OTHER_SCOPE,
        "method": "private",
        "source": "reproduced",
        "eval_set": "val",
        "run_id": str(RUN),
    }
    resp = await api.client.post("baselines", json=data)
    assert resp.status_code == 404 and "private" not in resp.text
    assert not await api.lab.finding_store.baselines(ME, OTHER_SCOPE)
    assert not await api.lab.finding_store.findings(ME, OTHER_SCOPE)
    allowed = await api.client.post("baselines", json={**data, "scope": SCOPE})
    assert allowed.status_code == 201 and allowed.json()["metrics"] == {"acc": 0.65}
    with pytest.raises(InvalidFinding):
        await api.lab.findings.register_baseline(
            ME, SCOPE, "x", "reported", citation="paper", run_id=RUN
        )


@pytest.mark.parametrize("legacy", [True, False])
async def test_only_current_approved_same_project_evaluation_can_be_reproduced(legacy):
    lab = Lab()
    left, right = await setup(lab, legacy=legacy)
    with pytest.raises(FindingNotFound):
        await lab.findings.request_test_eval(ME, right.id, RUN, POINT)
    ev = await lab.findings.request_test_eval(ME, left.id, RUN, POINT)

    async def reproduce(scope, **kwargs):
        return await lab.findings.register_baseline(
            ME, scope, "x", "reproduced", eval_set="test", test_eval_id=ev.id, **kwargs
        )

    with pytest.raises(InvalidFinding):
        await reproduce(SCOPE)
    await lab.findings.decide_test_eval(ME, ev.id, True, 1)
    await lab.findings.test_eval_result(ME, ev.id, {"acc": 0.75}, "official", {})
    with pytest.raises(FindingNotFound):
        await reproduce(OTHER_SCOPE)
    with pytest.raises(FindingNotFound):
        await reproduce(SCOPE, run_id=lab.next_id())
    assert (await reproduce(SCOPE, metrics={"acc": 1})).metrics == {"acc": 0.75}
    fresh = await lab.findings.request_test_eval(ME, left.id, RUN, POINT, supersede_reason="repeat")
    with pytest.raises(InvalidFinding):
        await reproduce(SCOPE)
    await lab.findings.request_test_eval(ME, left.id, RUN, POINT, supersede_reason="again")
    with pytest.raises(FindingConflict):
        await lab.findings.decide_test_eval(ME, fresh.id, True, 2)


async def test_missing_or_unassigned_research_run_cannot_supply_validation_metrics():
    lab = Lab()
    await setup(lab, legacy=True)
    with pytest.raises(FindingNotFound):
        await lab.findings.register_baseline(ME, SCOPE, "x", "reproduced", run_id=RUN)
    lab.run_store.experiments.add((ME.user_id, RUN))
    await lab.run_store.save(ME, RunInfo(RUN), lab.clock.now())
    with pytest.raises(FindingNotFound):
        await lab.findings.add_finding(ME, SCOPE, "result", "x", evidence=[("run", RUN)])


@pytest.mark.parametrize("kind", ["record", "library"])
async def test_claim_uuid_must_exist_in_project_and_kind(kind):
    lab = Lab()
    paper = lab.next_id()
    lab.finding_store.papers.add((ME.user_id, SCOPE, kind, paper))
    with pytest.raises(FindingNotFound):
        await lab.findings.add_claim(ME, OTHER_SCOPE, kind, str(paper), "private")
    with pytest.raises(FindingNotFound):
        await lab.findings.add_claim(ME, SCOPE, kind, str(lab.next_id()), "private")
    saved = await lab.findings.add_claim(ME, SCOPE, kind, str(paper), "x")
    assert saved.paper_id == str(paper)
