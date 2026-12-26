"""Research evidence and single-live test-set evaluation contracts (0068)."""

import asyncio
from dataclasses import replace

import pytest
from research_fixtures import LATER, ME, NOW, RUN, SCOPE, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_findings_fakes import InMemoryFindingStore
from mantle.substrate.research_findings_protocol import (
    Baseline,
    Claim,
    Finding,
    FindingConflict,
    FindingNotFound,
    FindingStore,
    InvalidFinding,
)
from mantle.substrate.research_findings_protocol import TestEval as Evaluation


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> FindingStore:
    if request.param == "postgres":
        return PostgresFindingStore(request.getfixturevalue("research_db"))
    fake = InMemoryFindingStore()
    fake.experiments.add((ME.user_id, RUN))
    fake.variants.add((ME.user_id, VARIANT))
    return fake


async def test_findings_and_claims_preserve_identity_and_check_versions(
    store: FindingStore,
) -> None:
    finding = Finding(uid(10), SCOPE, "F-01", "result", "  Recall  ", created_by={"kind": "sdk"})
    saved = await store.save_finding(ME, finding, NOW)
    assert saved.title == "Recall"
    with pytest.raises(FindingConflict):
        await store.save_finding(ME, replace(saved, id=uid(11)), NOW)
    verified = await store.save_finding(
        ME, replace(saved, status="verified", created_by={}, code="F-02"), LATER, expected=1
    )
    assert verified == replace(saved, status="verified", version=2, updated_at=LATER)
    assert await store.get_finding(ME, saved.id) == verified
    assert await store.findings(ME, SCOPE) == [verified]
    another = await store.save_finding(ME, replace(finding, id=uid(11), code="F-02"), NOW)
    assert await store.findings(ME) == [verified, another]
    with pytest.raises(FindingConflict) as stale:
        await store.save_finding(ME, saved, LATER, expected=1)
    assert stale.value.current == 2
    claim = Claim(uid(12), SCOPE, "C-01", "library", "article", "§3", "Increases recall")
    initial = await store.save_claim(ME, claim, NOW)
    checked = await store.save_claim(
        ME, replace(initial, status="partial", paper_id="other"), LATER, expected=1
    )
    assert checked == replace(initial, status="partial", version=2, updated_at=LATER)
    assert await store.get_claim(ME, claim.id) == checked
    assert await store.claims(ME, SCOPE) == [checked]
    assert await store.findings(THEM) == await store.claims(THEM) == []
    with pytest.raises(FindingNotFound):
        await store.get_finding(THEM, saved.id)
    with pytest.raises(FindingNotFound):
        await store.get_claim(THEM, claim.id)
    with pytest.raises(FindingNotFound):
        await store.save_finding(THEM, saved, NOW, expected=2)
    with pytest.raises(FindingNotFound):
        await store.save_claim(THEM, claim, NOW, expected=2)


async def test_deleting_needs_the_owner_and_the_version_that_was_read(store: FindingStore) -> None:
    finding = await store.save_finding(
        ME, Finding(uid(13), SCOPE, "F-07", "problem", "Open question"), NOW
    )
    claim = await store.save_claim(
        ME, Claim(uid(14), SCOPE, "C-07", "library", "article", "", "Says so"), NOW
    )
    for call in (store.delete_finding(THEM, finding.id, 1), store.delete_claim(THEM, claim.id, 1)):
        with pytest.raises(FindingNotFound):
            await call
    for call in (store.delete_finding(ME, finding.id, 2), store.delete_claim(ME, claim.id, 2)):
        with pytest.raises(FindingConflict):
            await call
    await store.delete_finding(ME, finding.id, 1)
    await store.delete_claim(ME, claim.id, 1)
    assert await store.findings(ME, SCOPE) == await store.claims(ME, SCOPE) == []


async def test_baselines_require_owned_evidence(store: FindingStore) -> None:
    b = Baseline(
        uid(20), SCOPE, "B-01", "Method", "reported", "fold", "val", metrics={"recall": 0.9}
    )
    with pytest.raises(InvalidFinding, match="citation"):
        await store.save_baseline(ME, b, NOW)
    saved = await store.save_baseline(ME, replace(b, citation="Fig. 2"), NOW)
    linked = replace(saved, source="reproduced", run_id=RUN, citation="")
    updated = await store.save_baseline(ME, linked, LATER, expected=1)
    assert updated == replace(linked, version=2, updated_at=LATER)
    assert await store.get_baseline(ME, b.id) == updated
    assert await store.baselines(ME, SCOPE) == [updated]
    assert await store.baselines(THEM) == []
    with pytest.raises(FindingNotFound):
        await store.get_baseline(THEM, b.id)
    with pytest.raises(FindingNotFound):
        await store.save_baseline(THEM, linked, NOW)


async def test_only_one_live_evaluation_and_atomic_replacement(store: FindingStore) -> None:
    draft = Evaluation(uid(30), VARIANT, RUN, {"step": 3})
    results = await asyncio.gather(
        *(store.request_test_eval(ME, replace(draft, id=uid(30 + i)), NOW) for i in range(2)),
        return_exceptions=True,
    )
    [live] = [r for r in results if isinstance(r, Evaluation)]
    [conflict] = [r for r in results if isinstance(r, FindingConflict)]
    assert conflict.reason == "test_eval_exists"
    assert await store.test_evals(ME, VARIANT) == [live]
    approved = await store.save_test_eval(
        ME, replace(live, state="approved", decided_at=NOW), expected=1
    )
    assert approved.state == "approved" and approved.version == 2
    with pytest.raises(FindingConflict):
        await store.save_test_eval(ME, live, expected=1)
    done = await store.save_test_eval(
        ME, replace(approved, state="done", metrics={"r": 1}, executed_at=LATER), expected=2
    )
    assert await store.get_test_eval(ME, live.id) == done
    with pytest.raises(FindingConflict):
        await store.request_test_eval(
            ME, replace(live, supersede_reason="retry"), LATER, supersede=live.id
        )
    assert await store.get_test_eval(ME, live.id) == done
    assert await store.test_evals(THEM, VARIANT) == []
    with pytest.raises(FindingNotFound):
        await store.get_test_eval(THEM, live.id)
    with pytest.raises(FindingNotFound):
        await store.request_test_eval(THEM, draft, NOW)
    with pytest.raises(FindingNotFound):
        await store.save_test_eval(THEM, live, expected=3)
    replacement = replace(draft, id=uid(33), supersede_reason="correct split")
    with pytest.raises(FindingNotFound):
        await store.request_test_eval(
            ME, replace(replacement, run_id=uid(99)), LATER, supersede=live.id
        )
    assert await store.get_test_eval(ME, live.id) == done
    fresh = await store.request_test_eval(ME, replacement, LATER, supersede=live.id)
    assert await store.test_evals(ME, VARIANT) == [
        fresh,
        replace(done, superseded_by=fresh.id, version=4),
    ]
