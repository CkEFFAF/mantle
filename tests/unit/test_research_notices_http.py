"""The assistant only sees project-scoped, verified firing metadata over ASGI."""

from datetime import datetime, timedelta

from mantle.core.protocol import JsonObject
from mantle.substrate.research_auto_protocol import AutoRule, Firing, FiringOutcome
from tests.unit.test_research_routes import Gateway
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, RUN, SCOPE, Lab

PATH = "auto/notifications"
SECOND = SCOPE + "2"


async def _rule(lab: Lab, scope: str) -> AutoRule:
    lab.auto_store.active_projects.add((ME.user_id, scope))
    return await lab.auto_store.save_rule(
        ME,
        AutoRule(
            lab.next_id(),
            scope,
            "private-name",
            {"kind": "exp.run.error"},
            ({"do": "notify", "text": "private-config"},),
        ),
        lab.clock.now(),
    )


async def _record(
    lab: Lab,
    rule: AutoRule,
    *actions: JsonObject,
    outcome: FiringOutcome = "done",
    age: timedelta = timedelta(),
) -> Firing:
    key = lab.next_id()
    firing = Firing(key, rule.id, lab.next_id(), str(key), outcome, actions, RUN)
    assert await lab.auto_store.record(ME, firing, lab.clock.now() - age)
    return firing


async def test_notice_permissions_and_scope_validation(api: Gateway) -> None:
    assert (await api.client.get(PATH)).status_code == 401
    api.token("notifications.read")
    assert (await api.client.get(PATH)).status_code == 403
    api.token("experiments.read")
    assert (await api.client.get(PATH, params={"scope": SCOPE})).json() == []
    api.browser(OTHER)
    assert (await api.client.get(PATH, params={"scope": SCOPE})).status_code == 404
    api.browser()
    for params in (
        {"scope": ""},
        {"scope": "invalid"},
        {"scope": f"user:{ME.user_id}"},
        {"days": 0},
        {"days": 31},
    ):
        assert (await api.client.get(PATH, params=params)).status_code == 422


async def test_notice_projection_keeps_legacy_unscoped_reads_private(api: Gateway) -> None:
    lab = api.lab
    rule = await _rule(lab, SCOPE)
    other = await _rule(lab, SECOND)
    lab.auto_store.run_projects[ME.user_id, RUN] = SCOPE
    notify: JsonObject = {"do": "notify", "ok": True, "text": "private-message"}
    baseline: JsonObject = {"do": "propose_baseline", "ok": True, "text": "private-proposal"}
    first = await _record(lab, rule, notify, baseline, outcome="needs_approval")
    second = await _record(lab, other, notify, {**baseline, "skipped": "not notable"})
    await _record(lab, await _rule(lab, SCOPE + "/**"), notify)
    await _record(lab, rule, notify, outcome="failed")
    await _record(lab, rule, notify, outcome="dry_run")
    await _record(lab, rule, {**notify, "ok": "true"})
    await _record(lab, rule, {**baseline, "skipped": "not notable"})
    await _record(lab, rule, {**notify, "ok": False}, {"do": "requeue", "ok": True})
    api.browser()
    scoped = await api.client.get(PATH, params={"scope": SCOPE, "days": 30})
    assert scoped.status_code == 200 and "no-store" in scoped.headers["cache-control"]
    [entry] = scoped.json()
    assert datetime.fromisoformat(entry.pop("at")) == lab.clock.now()
    assert entry == {
        "scope_id": SCOPE,
        "rule_id": str(rule.id),
        "firing_id": str(first.id),
        "run_id": str(RUN),
        "text": "可以登记为基线候选",
    }
    reply = await api.client.get(PATH)
    assert "private-" not in reply.text
    latest, earlier = reply.json()
    assert latest["firing_id"] == str(second.id) and latest["scope_id"] == SECOND
    assert latest["text"] == "科研规则触发了通知" and latest["run_id"] is None
    assert earlier["firing_id"] == str(first.id)
    api.browser(OTHER)
    assert (await api.client.get(PATH)).json() == []


async def test_scope_and_time_are_applied_before_the_notice_cap(api: Gateway) -> None:
    api.token("experiments.read")
    lab = api.lab
    rule = await _rule(lab, SCOPE)
    other = await _rule(lab, SECOND)
    notify: JsonObject = {"do": "notify", "ok": True}
    target = await _record(lab, rule, notify, age=timedelta(days=30))
    await _record(lab, rule, notify, age=timedelta(days=30, seconds=1))
    for _ in range(1001):
        await _record(lab, other, notify)
    assert len((await api.client.get(PATH)).json()) == 1000
    assert (await api.client.get(PATH, params={"scope": SCOPE})).json() == []
    [entry] = (await api.client.get(PATH, params={"scope": SCOPE, "days": 30})).json()
    assert entry["firing_id"] == str(target.id) and entry["run_id"] is None
