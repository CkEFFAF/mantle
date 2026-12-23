"""Real RLS and locked checks for project-bound evidence on write."""

from dataclasses import replace
from typing import Literal

import pytest
from research_fixtures import ME, NOW, RUN, SCOPE, SECOND, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.substrate.database import Database
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_findings_protocol import Baseline, Claim, FindingNotFound
from mantle.substrate.research_findings_protocol import TestEval as Evaluation
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo


@pytest.mark.integration
async def test_project_test_results_are_rechecked_before_saving(research_db: Database) -> None:
    store = PostgresFindingStore(research_db)
    await PostgresRunInfoStore(research_db).save(ME, RunInfo(RUN, VARIANT), NOW)
    ev = await store.request_test_eval(
        ME, Evaluation(uid(260), VARIANT, RUN, {"rule": "last"}), NOW
    )
    approved = await store.save_test_eval(
        ME, replace(ev, state="approved", decided_at=NOW), expected=1
    )
    done = await store.save_test_eval(
        ME, replace(approved, state="done", executed_at=NOW, metrics={"acc": 0.7}), expected=2
    )
    b = Baseline(
        uid(261),
        SCOPE,
        "B-01",
        "CNN",
        "reproduced",
        "fold",
        "test",
        run_id=RUN,
        test_eval_id=done.id,
        metrics=done.metrics,
    )
    for invalid in (
        replace(b, scope_id=SCOPE + "-other"),
        replace(b, run_id=SECOND),
        replace(b, metrics={"acc": 1}),
    ):
        with pytest.raises(FindingNotFound):
            await store.save_baseline(ME, invalid, NOW)
    saved = await store.save_baseline(ME, b, NOW)
    assert saved.metrics == done.metrics
    await store.request_test_eval(
        ME, replace(ev, id=uid(262), supersede_reason="new"), NOW, supersede=ev.id
    )
    with pytest.raises(FindingNotFound):
        await store.save_baseline(ME, replace(b, id=uid(263), code="B-02"), NOW)


@pytest.mark.integration
async def test_paper_uuid_is_not_an_opaque_citation(research_db: Database) -> None:
    store = PostgresFindingStore(research_db)
    kinds: tuple[Literal["library", "record"], ...] = ("library", "record")
    for paper_kind in kinds:
        with pytest.raises(FindingNotFound):
            await store.save_claim(
                ME, Claim(uid(264), SCOPE, "C-01", paper_kind, str(uid(265)), "", "private"), NOW
            )
    assert not await store.claims(ME, SCOPE)
