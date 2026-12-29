"""Who may read the weekly report, and who may start it (0027)."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

from mantle.gateway.routes import research_automation
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE
from tests.unit.test_research_weekly import Desk


async def ready(api):
    desk = await Desk(SCOPE, api.lab, ME).fill()

    async def write_now(ctx, scope, zone):
        assert zone == "UTC"
        issue = await desk.weeklies.draft(ctx, scope, desk.now - timedelta(days=7), desk.now)
        begun = replace(issue, task_id=api.lab.next_id(), started_at=desk.now)
        return await desk.store.save(ctx, begun, desk.now), True

    service = SimpleNamespace(weeklies=desk.weeklies, write_now=write_now)
    api.app.dependency_overrides[research_automation.automations] = lambda: service
    return desk


async def test_only_the_owner_in_the_browser_starts_it(api):
    await ready(api)
    body = {"scope": SCOPE}
    api.token("experiments.read", "experiments.write")
    assert (await api.client.post("weekly/write", json=body)).status_code in (401, 403)
    api.browser(OTHER)
    assert (await api.client.post("weekly/write", json=body)).status_code == 404
    assert (await api.client.get("weekly", params=body)).status_code == 404
    api.browser(ME)
    assert (await api.client.post("weekly/write", json={**body, "x": 1})).status_code == 422
    made = await api.client.post("weekly/write", json=body)
    assert made.status_code == 200, made.text
    said = made.json()
    assert said["started"] is True and said["state"] == "writing"
    assert said["markdown"].startswith("# 周报") and "tabular" in said["table"]["latex"]
    api.token("experiments.read")
    listing = await api.client.get("weekly", params=body)
    assert [i["id"] for i in listing.json()] == [said["id"]]
    assert listing.headers["cache-control"] == "no-store"
    full = await api.client.get("weekly/" + said["id"])
    assert full.status_code == 200 and list(full.json()["picks"])[0] == "enc/lead"
    api.browser(OTHER)
    assert (await api.client.get("weekly/" + said["id"])).status_code == 404
