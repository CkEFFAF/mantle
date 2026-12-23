"""Codebase card endpoints (m32 §4.17): grants, owner isolation, validation, success."""

from uuid import UUID

from mantle.gateway.routes import research_code
from mantle.substrate.research_code_fakes import InMemoryCodeCardStore
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE

REPO = UUID(int=0x0190_0000_0000_7000_8000_0000_0001_7900)
CARD = {
    "datasets": [{"name": "TailDataset", "path": "data/tail.py"}],
    "models": [{"name": "EdgeNet", "path": "models/net.py"}],
}
EXCERPTS = {"models/net.py:EdgeNet": {"path": "models/net.py", "code": "class EdgeNet: ..."}}


def _cards(api) -> InMemoryCodeCardStore:
    cards = InMemoryCodeCardStore()
    cards.repos[(ME.user_id, REPO)] = SCOPE
    api.app.dependency_overrides[research_code.store] = lambda: cards
    return cards


async def test_project_grant_is_checked_on_the_repository_scope(api):
    _cards(api)
    api.token("experiments.read", "experiments.write", scope=SCOPE)
    assert (await api.client.put(f"repos/{REPO}/card", json={"card": CARD})).status_code == 200
    assert (await api.client.get(f"repos/{REPO}/card")).status_code == 200
    api.token("experiments.read", "experiments.write", scope=f"user:{ME.user_id}/project:other")
    assert (await api.client.get(f"repos/{REPO}/card")).status_code == 403
    assert (await api.client.put(f"repos/{REPO}/card", json={"card": CARD})).status_code == 403


async def test_scan_push_read_excerpt_and_summary(api):
    _cards(api)
    api.token("experiments.read", "experiments.write")
    pushed = await api.client.put(
        f"repos/{REPO}/card", json={"commit": "abc", "card": CARD, "excerpts": EXCERPTS}
    )
    assert pushed.status_code == 200, pushed.text
    body = pushed.json()
    assert body["card"] == CARD
    assert body["excerpts"] == [
        {
            "id": "models/net.py:EdgeNet",
            "path": "models/net.py",
            "start": None,
            "end": None,
            "name": None,
        }
    ]
    assert "code" not in str(body["excerpts"])
    excerpt = await api.client.get(f"repos/{REPO}/card/excerpts/models/net.py:EdgeNet")
    assert excerpt.status_code == 200
    assert excerpt.json()["code"] == "class EdgeNet: ..."
    missing = await api.client.get(f"repos/{REPO}/card/excerpts/nope.py:X")
    assert missing.status_code == 404
    summary = await api.client.put(
        f"repos/{REPO}/card/summary", json={"summary": "边缘池化骨干", "version": 1}
    )
    assert summary.status_code == 200
    assert summary.json()["summary"] == "边缘池化骨干"
    assert summary.json()["summary_by"] == {"kind": "sdk"}
    rescanned = await api.client.put(f"repos/{REPO}/card", json={"card": CARD})
    assert rescanned.json()["summary"] == "边缘池化骨干"
    assert rescanned.json()["version"] == 3
    stale = await api.client.put(f"repos/{REPO}/card/summary", json={"summary": "x", "version": 1})
    assert stale.status_code == 409


async def test_read_grant_cannot_write_and_validation_fails_closed(api):
    _cards(api)
    api.token("experiments.read")
    denied = await api.client.put(f"repos/{REPO}/card", json={"card": CARD})
    assert denied.status_code == 403
    api.token("experiments.read", "experiments.write")
    bad = await api.client.put(f"repos/{REPO}/card", json={"card": {"secrets": 1}})
    assert bad.status_code == 422
    extra = await api.client.put(f"repos/{REPO}/card", json={"card": CARD, "debug": True})
    assert extra.status_code == 422


async def test_other_owner_sees_not_found(api):
    _cards(api)
    api.token("experiments.read", "experiments.write")
    assert (await api.client.put(f"repos/{REPO}/card", json={"card": CARD})).status_code == 200
    api.browser(OTHER)
    assert (await api.client.get(f"repos/{REPO}/card")).status_code == 404
    hidden = await api.client.put(f"repos/{REPO}/card", json={"card": CARD})
    assert hidden.status_code == 404
    assert (await api.client.get(f"repos/{UUID(int=5)}/card")).status_code == 404
