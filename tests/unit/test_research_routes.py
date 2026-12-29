"""Exercise all research routers in-process, including auth and error envelopes."""

from collections.abc import AsyncIterator
from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretBytes

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.auth.tokens import TokenService
from mantle.core.principal import Grant, PrincipalKind
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.gateway import authentication
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import (
    research,
    research_auto,
    research_events,
    research_findings,
    research_queue,
    research_rules,
    research_runs,
)
from mantle.substrate.research_protocol import SIDE_LISTED, SIDE_TAG
from tests.unit.test_research_services import DEVICE, ME, OTHER, RUN, SCOPE, Lab


class Gateway:
    def __init__(self) -> None:
        self.lab = lab = Lab()
        self.app = create_app(readiness=FakeReadiness())
        self.app.state.login_clock = lab.clock
        research.install(self.app, clock=lab.clock, ids=lab.next_id)
        self.app.dependency_overrides.update(
            {
                research.archive: lambda: lab.archive,
                research_runs.runs: lambda: lab.runs,
                research_queue.queues: lambda: lab.queue,
                research_queue.device_names: lambda: lab.device_name,
                research_rules.rules: lambda: lab.rules,
                research_auto.engine: lambda: lab.engine,
                research_events.events: lambda: lab.events,
                research_findings.findings: lambda: lab.findings,
            }
        )
        self.client = AsyncClient(
            transport=ASGITransport(app=self.app), base_url="http://test/v1/research/"
        )

    def browser(self, user: TenantContext = ME, *, recent: bool = False) -> None:
        principal = _issue_principal(
            kind=PrincipalKind.SESSION,
            user_id=user.user_id,
            session_id=self.lab.next_id(),
            step_up_at=self.lab.clock.now() if recent else None,
        )
        self.app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
            principal
        ).resolve_principal

    def token(self, *ops: str, scope: str | None = None) -> None:
        principal = _issue_principal(
            kind=PrincipalKind.PAT,
            user_id=ME.user_id,
            token_id=self.lab.next_id(),
            grants=(Grant(scope or f"user:{ME.user_id}", ops),),
        )
        self.app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
            principal
        ).resolve_principal


@pytest.fixture
async def api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Gateway]:
    gateway = Gateway()
    tokens = TokenService(
        AsyncMock(), KeyRing(SecretBytes(b"f" * 32), {}), gateway.lab.clock, gateway.lab.next_id
    )
    monkeypatch.setattr(authentication, "token_service", AsyncMock(return_value=tokens))
    async with gateway.client:
        yield gateway


async def test_all_research_endpoints_require_authentication(api: Gateway) -> None:
    client = api.client
    paths = api.app.openapi()["paths"]
    registered = {path: ops for path, ops in paths.items() if path.startswith("/v1/research/")}
    assert len(registered) > 30
    for path, ops in registered.items():
        for method in ops:
            reply = await client.request(method, path.removeprefix("/v1/research/"), json={})
            assert reply.status_code == 401, (method, path, reply.status_code)


async def test_pat_grants_do_not_authorize_browser_policy_changes(api: Gateway) -> None:
    api.token("experiments.read")
    client = api.client
    assert (await client.get("ideas")).status_code == 200
    denied = await client.post("ideas", json={"scope": SCOPE, "slug": "cnn", "title": "sentinel"})
    assert denied.status_code == 403
    assert "sentinel" not in denied.text
    api.token("experiments.write")
    for path in [
        "stop-rules",
        "auto/rules",
        f"runs/{RUN}/stop",
        f"stops/{RUN}/decision",
        f"test-evals/{RUN}/decision",
    ]:
        assert (await client.post(path, json={})).status_code == 401
    assert (
        await client.post("ideas", json={"scope": SCOPE, "slug": "cnn", "title": "New"})
    ).status_code == 201


async def test_routes_resolve_validate_and_hide_tenant_resources(api: Gateway) -> None:
    api.browser()
    client = api.client
    idea = {"scope": SCOPE, "title": "Network", "slug": "cnn"}
    reply = await client.post("ideas", json=idea)
    assert reply.status_code == 201
    idea_id = reply.json()["id"]
    assert (await client.post("ideas", json=idea)).status_code == 409
    variant = await client.post(
        "variants", json={"idea_id": idea_id, "slug": "v1", "title": "First"}
    )
    assert variant.status_code == 201
    variant_id = variant.json()["id"]
    assert (await client.get("resolve", params={"ref": "cnn/v1", "scope": SCOPE})).json()[
        "variant_id"
    ] == variant_id
    finding = await client.post(
        "findings", json={"scope": SCOPE, "kind": "result", "title": "Notable"}
    )
    assert finding.status_code == 201
    api.lab.run_store.experiments.add((ME.user_id, RUN))
    run = await client.put(f"runs/{RUN}", json={"snapshot": {"config": {"password": "sentinel"}}})
    assert run.status_code == 200 and "sentinel" not in run.text
    for path, body in [
        ("ideas", {**idea, "slug": "bad slug"}),
        ("variants", {"idea_id": idea_id, "title": "missing slug"}),
        ("findings", {"scope": SCOPE, "kind": "bad"}),
        ("queue/items", {"gpus": -1}),
        ("events", {"events": []}),
        ("stop-rules", {"scope": SCOPE, "rule": {"op": "bad"}}),
        (
            "auto/rules",
            {
                "scope": SCOPE,
                "name": "rules",
                "trigger": {"kind": "exp.run.error"},
                "actions": [{"do": "arbitrary"}],
            },
        ),
        (f"runs/{RUN}/checkpoints", {"path": "sentinel", "step": 0, "kind": "bad"}),
    ]:
        response = await client.post(path, json=body)
        assert response.status_code == 422, path
        assert "sentinel" not in response.text
    api.browser(OTHER)
    for path in [
        f"ideas/{idea_id}",
        f"variants/{variant_id}",
        f"runs/{RUN}",
        "findings/" + finding.json()["id"],
    ]:
        hidden = await client.get(path)
        assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "not_found"


async def test_only_the_owner_in_a_browser_deletes_and_only_what_was_read(api: Gateway) -> None:
    api.browser()
    client = api.client
    idea = (
        await client.post("ideas", json={"scope": SCOPE, "title": "Network", "slug": "cnn"})
    ).json()
    body = {"idea_id": idea["id"], "slug": "v1", "title": "First"}
    variant = (await client.post("variants", json=body)).json()
    finding = (
        await client.post("findings", json={"scope": SCOPE, "kind": "result", "title": "Notable"})
    ).json()
    paths = [
        f"findings/{finding['id']}",
        f"variants/{variant['id']}",
        f"ideas/{idea['id']}",
    ]
    claim = f"claims/{RUN}"
    api.token("experiments.write")
    for path in (*paths, claim):
        assert (await client.delete(path, params={"version": 1})).status_code in (401, 403)
    api.browser(OTHER)
    for path in (*paths, claim):
        hidden = await client.delete(path, params={"version": 1})
        assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "not_found"
    api.browser()
    for path in paths:
        assert (await client.delete(path)).status_code == 422
        assert (await client.delete(path, params={"version": 0})).status_code == 422
        assert (await client.delete(path, params={"version": 8})).status_code == 409
    store = api.lab.archive.store
    row = await store.get_variant(ME, UUID(variant["id"]))
    busy = await store.save_variant(
        ME, replace(row, status="running"), api.lab.clock.now(), expected=1
    )
    for path, version in ((paths[1], busy.version), (paths[2], 1)):
        refused = await client.delete(path, params={"version": version})
        assert refused.status_code == 409
        assert refused.json()["error"]["details"] == {"reason": "running"}
    await store.save_variant(
        ME, replace(busy, status="done"), api.lab.clock.now(), expected=busy.version
    )
    assert (await client.delete(paths[0], params={"version": 1})).status_code == 204
    assert (await client.delete(paths[2], params={"version": 1})).status_code == 204
    for path in paths:  # The idea took its variant along.
        assert (await client.get(path)).status_code == 404


async def test_test_eval_decision_requires_recent_session_and_results_are_write_once(
    api: Gateway,
) -> None:
    lab, client = api.lab, api.client
    variant = await lab.variant()
    lab.finding_store.experiments.add((ME.user_id, RUN))
    api.browser()
    submitted = await client.post(
        f"variants/{variant.id}/test-evals",
        json={"run_id": str(RUN), "checkpoint": {"rule": "last", "path": "m"}},
    )
    assert submitted.status_code == 201
    path = "test-evals/" + submitted.json()["id"]
    decision = {"approve": True, "version": submitted.json()["version"]}
    result = {"metrics": {"accuracy": 0.8}}
    denied = await client.post(path + "/decision", json=decision)
    assert denied.status_code == 401 and denied.json()["error"]["code"] == "step_up_required"
    assert (await client.post(path + "/result", json=result)).status_code == 409
    api.browser(OTHER, recent=True)
    assert (await client.post(path + "/decision", json=decision)).status_code == 404
    api.browser(recent=True)
    assert (await client.post(path + "/decision", json=decision)).json()["state"] == "approved"
    api.token("experiments.write")
    assert (await client.post(path + "/result", json=result)).json()["state"] == "done"
    assert (await client.post(path + "/result", json=result)).status_code == 409


async def test_queue_conflict_returns_order_without_echoing_inputs(api: Gateway) -> None:
    v = await api.lab.variant()
    api.browser()
    client = api.client
    created = await client.post(
        "queue/items",
        json={
            "scope": SCOPE,
            "variant_id": str(v.id),
            "command": "train sentinel",
            "workdir": "/sentinel",
            "env": {"HP_SECRET": "sentinel"},
        },
    )
    assert created.status_code == 201
    item_id = created.json()["id"]
    body = {"scope": SCOPE, "item_ids": [item_id], "revision": 0}
    conflict = await client.put("queue/order", json=body)
    assert conflict.status_code == 409
    details = conflict.json()["error"]["details"]
    assert details["reason"] == "queue_changed"
    assert [item["id"] for item in details["queue"]["queued"]] == [item_id]
    assert "sentinel" not in conflict.text
    body["revision"] = details["revision"]
    assert (await client.put("queue/order", json=body)).status_code == 200
    api.browser(OTHER)
    assert (await client.delete("queue/items/" + item_id)).status_code == 404


async def test_rule_and_event_roundtrip_without_network(
    api: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.browser()
    client = api.client
    stop_rule = {"scope": SCOPE, "rule": {"op": "no_improve", "metric": "accuracy", "patience": 3}}
    stop = await client.post("stop-rules", json=stop_rule)
    assert stop.status_code == 201
    assert (await client.get("stop-rules/all", params={"scope": SCOPE})).json()[0][
        "id"
    ] == stop.json()["id"]
    rule = await client.post(
        "auto/rules",
        json={
            "scope": SCOPE,
            "name": "Pause",
            "trigger": {"kind": "exp.run.error"},
            "actions": [{"do": "hold_queue"}],
        },
    )
    assert rule.status_code == 201
    monkeypatch.setattr(research_auto, "identity_database", AsyncMock(return_value=object()))
    monkeypatch.setattr(research_auto, "build_engine", lambda *args: api.lab.engine)
    event = {
        "id": str(api.lab.next_id()),
        "kind": "exp.run.error",
        "scope": SCOPE,
        "source": "sdk",
        "payload": {"stderr_tail": "sentinel", "message": "CUDA out of memory"},
    }
    ingested = await client.post("events", json={"events": [event]})
    assert ingested.status_code == 200 and "sentinel" not in ingested.text
    assert ingested.json()[0]["event"]["err_class"] == "oom"
    assert (await api.lab.queue_store.queue(ME, SCOPE)).held
    assert not (await client.post("events", json={"events": [event]})).json()[0]["created"]
    assert len(await api.lab.auto_store.firings(ME)) == 1
    api.browser(OTHER)
    for path in ["stop-rules/" + stop.json()["id"], "auto/rules/" + rule.json()["id"]]:
        assert (await client.delete(path)).status_code == 404
        assert (await client.delete(path, params={"version": 1})).status_code == 404
    api.browser()
    for path in ["stop-rules/" + stop.json()["id"], "auto/rules/" + rule.json()["id"]]:
        assert (await client.delete(path, params={"version": 0})).status_code == 422
        assert (await client.delete(path, params={"version": 99})).status_code == 409
        assert (await client.delete(path, params={"version": 1})).status_code == 204


async def test_scope_filters_and_writes_hide_foreign_owner_without_partial_ingestion(
    api: Gateway,
) -> None:
    api.browser(OTHER)
    client = api.client
    for path in [
        "ideas",
        "queue",
        "events",
        "findings",
        "claims",
        "baselines",
        "auto/rules",
        "docs",
        "stop-rules/all",
    ]:
        response = await client.get(path, params={"scope": SCOPE})
        assert response.status_code == 404 and response.json()["error"]["code"] == "not_found", path
        assert SCOPE not in response.text
    own = f"user:{OTHER.user_id}/project:vision"
    events = [
        {"scope": scope, "kind": "exp.run.error", "source": "sdk", "id": str(api.lab.next_id())}
        for scope in (own, SCOPE)
    ]
    for path, body in [
        ("ideas", {"scope": SCOPE, "title": "unavailable", "slug": "test"}),
        ("queue/order", {"scope": SCOPE, "revision": 1, "item_ids": []}),
        (
            "stop-rules",
            {"scope": SCOPE, "rule": {"op": "no_improve", "metric": "loss", "patience": 1}},
        ),
        (
            "auto/rules",
            {
                "scope": SCOPE,
                "name": "hidden",
                "trigger": {"kind": "exp.run.error"},
                "actions": [{"do": "hold_queue"}],
            },
        ),
        ("findings", {"scope": SCOPE, "kind": "result", "title": "hidden"}),
        ("events", {"events": events}),
    ]:
        response = await client.request("PUT" if path == "queue/order" else "POST", path, json=body)
        assert response.status_code == 404 and response.json()["error"]["code"] == "not_found", path
        assert SCOPE not in response.text
    assert await api.lab.event_store.events(OTHER) == []
    response = await client.post(
        "ideas", json={"scope": "malformed", "title": "missing", "slug": "test"}
    )
    assert response.status_code == 422


async def test_signals_match_device_scope_and_current_run_and_require_approval(
    api: Gateway,
) -> None:
    lab = api.lab
    v = await lab.variant()
    item, _ = await lab.queue.submit(ME, SCOPE, v.id, "train", "/lab")
    await lab.idle()
    await lab.queue.claim(ME, SCOPE, DEVICE)
    lab.queue_store.experiments.add((ME.user_id, RUN))
    lab.auto_store.experiments.add((ME.user_id, RUN))
    lab.auto_store.items.add((ME.user_id, item.id))
    await lab.queue.started(ME, item.id, RUN)
    signals = f"queue/devices/{DEVICE}/signals"
    path = f"runs/{RUN}/stop"
    body = {"scope": SCOPE, "queue_item_id": str(item.id), "reason": "stop"}
    api.browser(OTHER)
    assert (await api.client.post(path, json=body)).status_code == 404
    api.browser()
    assert (await api.client.post(path, json={**body, "scope": SCOPE + "2"})).status_code == 404
    assert (await api.client.post(f"runs/{lab.next_id()}/stop", json=body)).status_code == 404
    created = await api.client.post(path, json=body)
    assert created.status_code == 201
    stop = created.json()
    api.token("experiments.read")
    assert (await api.client.get(signals)).status_code == 403
    api.token("experiments.write")
    assert (await api.client.get(f"queue/devices/{lab.next_id()}/signals")).json() == []
    assert (await api.client.get(signals)).json() == [stop]
    path = f"stops/{stop['id']}/delivered"
    assert (await api.client.post(path, json={"version": stop["version"]})).status_code == 200
    assert (await api.client.get(signals)).json() == []
    assert (await api.client.post(path, json={"version": stop["version"]})).status_code == 409


async def test_diagnosis_history_hides_inputs_and_rejects_writes_and_foreign_scopes(
    api: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mantle.substrate.duties_protocol import DutyTask

    task = DutyTask(
        api.lab.next_id(),
        api.lab.next_id(),
        "research.diagnose",
        {
            "event_id": str(api.lab.next_id()),
            "run_id": str(RUN),
            "project": SCOPE,
            "fingerprint": None,
        },
        {"secret": "never include"},
        api.lab.clock.now(),
    )
    store = AsyncMock()
    store.diagnoses.return_value = [task]
    monkeypatch.setattr(research_auto, "identity_database", AsyncMock())
    monkeypatch.setattr(research_auto, "PostgresDutyStore", lambda db: store)
    path = "auto/diagnoses"
    params = {"scope": SCOPE, "run_id": str(RUN)}
    api.token("experiments.write")
    assert (await api.client.get(path, params=params)).status_code == 403
    api.token("experiments.read")
    assert (await api.client.get(path, params={"scope": "bad"})).status_code == 422
    assert (
        await api.client.get(path, params={"scope": f"user:{OTHER.user_id}/project:other"})
    ).status_code == 404
    store.diagnoses.assert_not_called()
    response = await api.client.get(path, params=params)
    assert response.status_code == 200 and "never include" not in response.text
    assert response.json() == [
        {
            "task_id": str(task.id),
            "event_id": task.subject["event_id"],
            "run_id": str(RUN),
            "status": "queued",
            "draft": None,
        }
    ]


async def test_knowledge_requires_project_membership_even_for_owned_bots() -> None:
    gateway = Gateway()
    lab = gateway.lab
    gateway.browser()
    bot, foreign, missing, elsewhere, entry = (lab.next_id() for _ in range(5))
    await lab.add_member(ME, bot, SCOPE)
    await lab.add_member(ME, elsewhere, SCOPE + "-other")
    await lab.add_member(OTHER, foreign, f"user:{OTHER.user_id}/project:vision")
    lab.rule_store.entries.add((ME.user_id, entry))
    doc = await lab.rules.register_doc(ME, SCOPE, entry, "manual", bot_onboarding=True)
    async with gateway.client as client:
        response = await client.get(f"bots/{bot}/knowledge", params={"scope": SCOPE})
        assert response.status_code == 200
        assert response.json()[0]["doc_id"] == str(doc.id)
        for candidate in (missing, foreign, elsewhere):
            response = await client.get(f"bots/{candidate}/knowledge", params={"scope": SCOPE})
            assert response.status_code == 404
            assert str(doc.id) not in response.text
        gateway.browser(OTHER)
        response = await client.get(f"bots/{bot}/knowledge", params={"scope": SCOPE})
        assert response.status_code == 404


async def test_what_a_token_writes_is_short_and_cites_the_rest(api: Gateway) -> None:
    client, long = api.client, "很长" * 301
    idea = {"scope": SCOPE, "slug": "cnn", "title": "New"}
    api.token("experiments.write")
    refused = await client.post("ideas", json={**idea, "origin": long})
    assert refused.status_code == 422
    assert "[[F-01]]" in refused.text and "很长" not in refused.text
    made = await client.post("ideas", json={**idea, "origin": "见 [[F-01]]"})
    assert made.status_code == 201
    at = made.json()["id"]
    refused = await client.patch(f"ideas/{at}", json={"version": 1, "conclusion": long * 2})
    assert refused.status_code == 422
    variant = {"idea_id": at, "slug": "v1", "title": "First"}
    assert (
        await client.post("variants", json={**variant, "change_summary": long})
    ).status_code == 422
    # The owner writes as much as they like.
    api.browser()
    assert (
        await client.patch(f"ideas/{at}", json={"version": 1, "origin": long})
    ).status_code == 200


async def test_side_jobs_are_archived_yet_found_by_name(api: Gateway) -> None:
    api.browser()
    client = api.client
    idea = {"scope": SCOPE, "title": "Side jobs", "slug": "ops", "tags": [SIDE_TAG]}
    idea_id = (await client.post("ideas", json=idea)).json()["id"]
    made = []
    for n in range(SIDE_LISTED + 2):
        body = {"idea_id": idea_id, "slug": f"job-{n}", "title": f"Job {n}"}
        reply = await client.post("variants", json=body)
        assert reply.status_code == 201
        made.append(reply.json()["id"])
    listed = (await client.get("ideas", params={"scope": SCOPE})).json()[0]
    assert len(listed["variants"]) == SIDE_LISTED and listed["archived"] == 2
    one = (await client.get(f"ideas/{idea_id}")).json()
    assert len(one["variants"]) == SIDE_LISTED and one["archived"] == 2
    every = (await client.get("ideas", params={"scope": SCOPE, "archived": True})).json()[0]
    assert {v["id"] for v in every["variants"]} == set(made) and every["archived"] == 0
    # The client looks a job up by its name before it submits: none may answer 404.
    for n, variant_id in enumerate(made):
        found = await client.get("resolve", params={"ref": f"ops/job-{n}", "scope": SCOPE})
        assert found.status_code == 200 and found.json()["variant_id"] == variant_id
    api.browser(OTHER)
    assert (await client.get("ideas", params={"archived": True})).json() == []
