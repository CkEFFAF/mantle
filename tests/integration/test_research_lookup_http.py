"""In-process HTTP + PostgreSQL + SDK contract for the read-only research lookup."""

from unittest.mock import AsyncMock

import mantle_sdk as sdk
import pytest
from test_group_store import group_db as group_db
from test_research_lookup import CLOSED, FINDING, IDEA, OTHER, PRIVATE, VARIANT
from test_research_lookup import lookup_db as lookup_db
from test_research_store import ME, SCOPE, THEM
from test_research_store import archive_db as archive_db

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core.principal import Grant, PrincipalKind
from mantle.gateway import authentication
from mantle.gateway.routes import research_lookup
from tests.unit.test_research_routes import api as api

pytestmark = pytest.mark.integration


@pytest.fixture
def gateway(api, lookup_db, monkeypatch):
    monkeypatch.setattr(research_lookup, "identity_database", AsyncMock(return_value=lookup_db))
    return api


def _token(api, operation):
    principal = _issue_principal(
        kind=PrincipalKind.PAT,
        user_id=ME.user_id,
        token_id=api.lab.next_id(),
        grants=(Grant(f"user:{ME.user_id}", (operation,)),),
    )
    api.app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
        principal
    ).resolve_principal


async def test_lookup_sdk_wire_contract_and_private_projection(gateway, caplog):
    _token(gateway, "experiments.write")
    base = {"scope": SCOPE, "operation": "research.ideas"}
    assert (await gateway.client.post("lookup", json=base)).status_code == 403
    _token(gateway, "experiments.read")
    replies = []
    for operation, args in (
        ("ideas", {}),
        ("idea", {"id": str(IDEA.id)}),
        ("variant", {"id": str(VARIANT.id)}),
        ("search", {"q": "loss"}),
        ("backlinks", {"id": str(FINDING.id), "kind": "finding"}),
    ):
        body = {"scope": SCOPE, "operation": f"research.{operation}", **args}
        response = await gateway.client.post("lookup", json=body)
        assert response.status_code == 200
        assert not response.request.url.query
        assert response.headers["cache-control"] == "private, no-store"
        assert all(
            private not in response.text
            for private in ("unlisted", "do-not-leak", "/private/", "loss hidden")
        )
        replies.append((body, response.json()))

    def transport(method, path, body):
        expected, reply = replies.pop(0)
        assert method == "POST" and path == "/v1/research/lookup" and body == expected
        return 200, reply

    client = sdk.connect(scope=SCOPE, transport=transport)
    ideas = client.research_ideas()
    assert len(ideas) == 30
    assert next(r for r in ideas if r["id"] == str(PRIVATE.id))["summary"] == ""
    assert [r["id"] for r in client.research_idea(str(IDEA.id))] == [str(IDEA.id), str(VARIANT.id)]
    assert client.research_variant(str(VARIANT.id))["idea_id"] == str(IDEA.id)
    assert [r["kind"] for r in client.research_search("loss")] == [
        "claim",
        "doc",
        "finding",
        "idea",
        "variant",
    ]
    assert client.research_backlinks(str(FINDING.id), kind="finding")[0]["rel"] == "mentions"
    assert not replies
    response = await gateway.client.post(
        "lookup", json={**base, "operation": "research.search", "q": "sensitive-query-marker"}
    )
    assert response.json()["items"] == []
    assert "sensitive-query-marker" not in response.text + caplog.text


async def test_foreign_archived_or_ambiguous_ids_remain_unavailable(gateway):
    for user, scope in (
        (ME, CLOSED),
        (ME, OTHER),
        (THEM, SCOPE),
        (THEM, f"user:{THEM.user_id}/project:study"),
    ):
        gateway.browser(user)
        response = await gateway.client.post(
            "lookup", json={"scope": scope, "operation": "research.idea", "id": str(IDEA.id)}
        )
        assert response.status_code == 404
        assert str(IDEA.id) not in response.text
    gateway.browser(ME)
    response = await gateway.client.post(
        "lookup", json={"scope": SCOPE, "operation": "research.backlinks", "id": str(FINDING.id)}
    )
    assert response.status_code == 404
    response = await gateway.client.post(
        "lookup", json={"scope": SCOPE, "operation": "research.ideas"}
    )
    assert response.status_code == 200
