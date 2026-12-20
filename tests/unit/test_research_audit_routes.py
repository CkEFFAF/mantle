"""Research audit filtering, pagination and authentication, entirely in-process."""

import pytest

from mantle.gateway.routes import actions, research_audit
from mantle.substrate.actions_fakes import FakeActionStore
from mantle.substrate.actions_protocol import Action
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE


@pytest.fixture
def store(api):
    log = FakeActionStore()
    api.app.dependency_overrides[research_audit.audit_store] = lambda: log
    return log


async def record(api, store, actor, scope=SCOPE, action="research.claim.check", owner=ME):
    row = Action(
        id=api.lab.next_id(),
        scope_id=scope,
        target_owner_id=owner.user_id,
        action=action,
        target_id=api.lab.next_id(),
        actor=actor,
        before_version=1,
        after_version=2,
        undoable=True,
        created_at=api.lab.clock.now(),
    )
    await store.add(owner, row, {"private": {"note": "secret note"}})
    return row


async def test_owner_project_only_and_pagination(api, store):
    rows = [await record(api, store, actor) for actor in ("bot", "user", "sdk", "rule", "system")]
    await record(api, store, "bot", action="file.write")
    await record(api, store, "bot", scope=SCOPE + "-other")
    await record(api, store, "bot", scope=SCOPE + "/project:other")
    await record(api, store, "bot", owner=OTHER)
    api.browser()
    expected = sorted(rows, key=lambda row: row.id, reverse=True)
    params = {"scope": SCOPE, "limit": 2}
    ids = []
    for _ in range(3):
        result = await api.client.get("actions", params=params)
        assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
        assert not any(secret in result.text for secret in ("inverse", "secret note", "private"))
        page = result.json()
        ids.extend(item["id"] for item in page["items"])
        params["cursor"] = page["next_cursor"]
    assert params["cursor"] is None
    assert ids == [str(r.id) for r in expected]

    api.token("experiments.read")
    for row in rows:
        result = await api.client.get("actions", params={"scope": SCOPE, "actor": row.actor})
        assert result.status_code == 200
        assert result.json() == {"items": [row.model_dump(mode="json")], "next_cursor": None}


async def test_reversed_action_no_longer_eligible(api, store):
    row = await record(api, store, "user")

    async def apply(*args):
        pass

    await store.undo(ME, row.id, api.lab.clock.now(), apply)
    api.browser()
    result = await api.client.get("actions", params={"scope": SCOPE})
    (item,) = result.json()["items"]
    assert item["undone_at"] and item["undoable"] is False


async def test_research_actions_denials_and_filter_validation(api, store):
    row = await record(api, store, "bot")
    params = {"scope": SCOPE}
    api.browser(OTHER)
    assert (await api.client.get("actions", params=params)).status_code == 404
    api.token("experiments.write")
    assert (await api.client.get("actions", params=params)).status_code == 403
    api.token("experiments.read")
    for bad in (
        {"scope": f"user:{ME.user_id}"},
        {"scope": SCOPE + "/**"},
        {"scope": SCOPE + "/agent:abc"},
        {"scope": SCOPE + "/project:another"},
        {"actor": "writer"},
        {"limit": "101"},
        {"limit": "0"},
        {"cursor": "not-a-date"},
        {"cursor": f"2026-01-01|{row.id}"},
    ):
        result = await api.client.get("actions", params=params | bad)
        assert result.status_code == 422
    assert (await api.client.get("actions")).status_code == 422
    assert (await api.client.post(f"actions/{row.id}/undo")).status_code == 404
    actions.install(api.app, clock=api.lab.clock)
    api.token("experiments.read", "experiments.write")
    denial = await api.client.post(f"http://test/v1/actions/{row.id}/undo")
    assert denial.status_code == 401
