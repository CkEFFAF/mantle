"""Owner review of bot proposals, using an in-process gateway and fake store."""

from dataclasses import replace
from uuid import UUID

import pytest

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal, background_principal
from mantle.core.principal import PrincipalKind
from mantle.gateway import authentication
from mantle.gateway.routes import conversations, research_candidates
from mantle.substrate.research_candidates_fakes import InMemoryCandidateStore
from mantle.substrate.research_candidates_protocol import (
    Candidate,
    CandidateNotFound,
    InvalidCandidate,
)
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE


@pytest.fixture
async def review(api):
    store = InMemoryCandidateStore()
    bot, run = api.lab.next_id(), api.lab.next_id()
    store.activate(ME, SCOPE, bot, run, lease_epoch=0, bot_version=1)
    candidate = Candidate(
        api.lab.next_id(),
        SCOPE,
        bot,
        run,
        "research.run.stop",
        {"reason": "private stop proposal"},
        api.lab.clock.now(),
    )
    row = await store.propose(ME, candidate, lease_epoch=0, bot_version=1)
    api.app.dependency_overrides[research_candidates.candidates] = lambda: (
        research_candidates.Review(store, api.lab.clock)
    )
    return store, row


@pytest.mark.parametrize("decision", ["accepted", "rejected"])
async def test_review_only_saves_a_decision_once(api, review, decision):
    store, row = review
    api.browser()
    params = {"scope": SCOPE}
    path = f"candidates/{row.id}"
    listing = await api.client.get("candidates", params=params | {"status": "pending"})
    assert listing.status_code == 200
    assert "proposal" not in listing.text
    (summary,) = listing.json()
    assert summary["tool"] == row.tool
    result = await api.client.get(path, params=params)
    assert result.json() == summary | {"proposal": row.proposal}
    assert "no-store" in result.headers["cache-control"]
    body = params | {"status": decision, "version": 1}
    response = await api.client.post(path + "/decide", json=body)
    assert response.status_code == 200, response.text
    decided = response.json()
    assert "proposal" not in decided
    assert decided["status"] == decision and decided["version"] == 2
    assert decided["decided_at"]
    saved = await store.get(ME, SCOPE, row.id)
    assert saved.proposal == row.proposal and saved.decided_at == api.lab.clock.now()
    assert (await api.client.get("candidates", params=params | {"status": "pending"})).json() == []
    assert (await api.client.get("candidates", params=params | {"status": decision})).json() == [
        decided
    ]
    for version in (1, 2):
        again = await api.client.post(path + "/decide", json=body | {"version": version})
        assert again.status_code == 409 and "private" not in again.text


async def test_non_browser_never_reads_proposal_or_decides(api, review):
    store, row = review
    params = {"scope": SCOPE}
    path = f"candidates/{row.id}"
    api.token("experiments.write")
    for url in ("candidates", path):
        assert (await api.client.get(url, params=params)).status_code == 403
    api.token("experiments.read", "experiments.write")
    for url in ("candidates", path):
        result = await api.client.get(url, params=params)
        assert result.status_code == 200
        assert str(row.id) in result.text and "proposal" not in result.text
    body = params | {"status": "accepted", "version": 1}
    assert (await api.client.post(path + "/decide", json=body)).status_code == 401
    api.app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
        background_principal(ME.user_id)
    ).resolve_principal
    assert (await api.client.post(path + "/decide", json=body)).status_code == 401
    assert (await api.client.get(path, params=params)).status_code == 401
    assert await store.get(ME, SCOPE, row.id) == row


async def test_candidates_hidden_across_owners_and_projects(api, review):
    store, row = review
    path = f"candidates/{row.id}"
    for user, scope in (
        (ME, SCOPE + "-other"),
        (OTHER, SCOPE),
        (OTHER, f"user:{OTHER.user_id}/project:lab"),
    ):
        api.browser(user)
        params = {"scope": scope}
        listing = await api.client.get("candidates", params=params)
        if user is OTHER and scope == SCOPE:
            assert listing.status_code == 404
        else:
            assert listing.json() == []
        read = await api.client.get(path, params=params)
        write = await api.client.post(
            path + "/decide", json=params | {"status": "accepted", "version": 1}
        )
        assert read.status_code == write.status_code == 404
        assert "private" not in read.text + write.text
    assert await store.get(ME, SCOPE, row.id) == row


async def test_candidate_rejects_rewrites_and_invalid_filters(api, review):
    store, row = review
    api.browser()
    for params in (
        {},
        {"scope": f"user:{ME.user_id}"},
        {"scope": SCOPE + "/**"},
        {"scope": SCOPE, "status": "running"},
    ):
        assert (await api.client.get("candidates", params=params)).status_code == 422
    body = {"scope": SCOPE, "status": "accepted", "version": 1}
    path = f"candidates/{row.id}/decide"
    for changes in ({"status": "pending"}, {"proposal": {"reason": "sentinel"}}, {"version": True}):
        denied = await api.client.post(path, json=body | changes)
        assert denied.status_code == 422 and "sentinel" not in denied.text
    assert (await api.client.post(path, json=body | {"version": 2})).status_code == 409
    assert await store.get(ME, SCOPE, row.id) == row


async def test_service_checks_cannot_be_bypassed_by_agent_or_modified_draft(api, review):
    store, row = review
    service = research_candidates.Review(store, api.lab.clock)
    for principal in (
        background_principal(ME.user_id),
        _issue_principal(kind=PrincipalKind.PAT, user_id=ME.user_id, token_id=api.lab.next_id()),
        _issue_principal(kind=PrincipalKind.SESSION, user_id=ME.user_id),
    ):
        with pytest.raises(CandidateNotFound):
            await service.decide(principal, SCOPE, row.id, "accepted", 1)
    browser = _issue_principal(
        kind=PrincipalKind.SESSION, user_id=ME.user_id, session_id=api.lab.next_id()
    )
    for status, version in (("approved", 1), ("accepted", True), ("rejected", 0)):
        with pytest.raises(InvalidCandidate):
            await service.decide(browser, SCOPE, row.id, status, version)
    assert await store.get(ME, SCOPE, row.id) == row
    assert "private" not in repr(await service.get(browser, SCOPE, row.id))
    with pytest.raises(InvalidCandidate):
        await service.candidates(browser, SCOPE + "/agent:abc")


async def test_apply_runs_the_proposal_then_accepts(api, review, monkeypatch):
    from mantle.gateway.routes import research_apply

    store, row = review
    ran = []

    async def fake_apply(request, ctx, candidate, how, seq):
        assert (how, seq) == ("new", None)
        ran.append(candidate.tool)
        return {"stop_id": "s-1"}

    monkeypatch.setattr(research_apply, "apply_candidate", fake_apply)
    path = f"candidates/{row.id}/apply"
    api.token("experiments.read", "experiments.write")
    assert (await api.client.post(path, json={"scope": SCOPE, "version": 1})).status_code == 401
    api.browser()
    stale = await api.client.post(path, json={"scope": SCOPE, "version": 7})
    assert stale.status_code == 409 and ran == []
    done = await api.client.post(path, json={"scope": SCOPE, "version": 1})
    assert done.status_code == 200, done.text
    assert done.json()["applied"] == {"stop_id": "s-1"}
    assert done.json()["candidate"]["status"] == "accepted" and ran == ["research.run.stop"]
    assert (await api.client.post(path, json={"scope": SCOPE, "version": 2})).status_code == 409


async def test_only_the_owner_sees_which_document_a_draft_replaces(api, review, monkeypatch):
    from mantle.gateway.routes import research_apply

    store, row = review
    asked = []

    async def target(request, ctx, candidate):
        asked.append(candidate.id)
        return research_apply.SavedDoc(UUID(int=5), "D-02", "脉络", "原文", 3)

    monkeypatch.setattr(research_apply, "draft_target", target)
    path = f"candidates/{row.id}/target"
    api.token("experiments.read")
    assert (await api.client.get(path, params={"scope": SCOPE})).status_code == 401
    api.browser()
    # A proposal that is no document has none.
    assert (await api.client.get(path, params={"scope": SCOPE})).status_code == 404
    store._candidates[ME.user_id, row.id] = replace(row, tool="research.doc.draft")
    seen = await api.client.get(path, params={"scope": SCOPE})
    assert seen.json() == {
        "doc_id": str(UUID(int=5)),
        "code": "D-02",
        "name": "脉络",
        "text": "原文",
        "seq": 3,
    }
    api.browser(OTHER)
    assert (await api.client.get(path, params={"scope": SCOPE})).status_code == 404
    assert asked == [row.id]


async def test_apply_failure_keeps_the_candidate_pending(api, review, monkeypatch):
    from mantle.gateway.routes import research_apply

    store, row = review

    async def refuse(request, ctx, candidate, how, seq):
        raise research_apply.NotApplied("对象已被修改")

    monkeypatch.setattr(research_apply, "apply_candidate", refuse)
    api.browser()
    response = await api.client.post(
        f"candidates/{row.id}/apply", json={"scope": SCOPE, "version": 1}
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"]["reason"] == "对象已被修改"
    assert (await store.get(ME, SCOPE, row.id)).status == "pending"
    api.browser(OTHER)
    foreign = await api.client.post(
        f"candidates/{row.id}/apply", json={"scope": SCOPE, "version": 1}
    )
    assert foreign.status_code == 404


async def test_sending_a_draft_back_needs_the_owner_words_and_an_open_chat(
    api, review, monkeypatch
):
    store, row = review
    path = f"candidates/{row.id}/return"
    body = {"scope": SCOPE, "version": 1, "note": "路径别写进去"}
    chat = [None]

    async def written_in(stores, tenant, detail):
        return chat[0]

    monkeypatch.setattr(research_candidates, "_written_in", written_in)
    api.app.dependency_overrides[conversations.found] = lambda: None
    assert (await api.client.post(path, json=body)).status_code == 401
    api.token("experiments.read", "experiments.write")
    assert (await api.client.post(path, json=body)).status_code == 401
    api.browser(OTHER)
    assert (await api.client.post(path, json=body)).status_code == 404
    api.browser()
    for changes, status in (
        ({"note": ""}, 422),
        ({"note": " \n "}, 422),
        ({"note": "x" * 4001}, 422),
        ({"version": 2}, 409),
        ({"scope": SCOPE + "-other"}, 404),
    ):
        assert (await api.client.post(path, json=body | changes)).status_code == status
    refused = await api.client.post(path, json=body)
    assert refused.status_code == 422 and "对话" in refused.json()["error"]["details"]["reason"]
    # Only documents go back this way, even with a chat to send them to.
    chat[0] = (api.lab.next_id(), api.lab.next_id(), True)
    assert (await api.client.post(path, json=body)).status_code == 422
    assert await store.get(ME, SCOPE, row.id) == row
