"""Research permissions, legacy policy compatibility and safe HTTP errors (R-11)."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient
from pydantic import ValidationError

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core.fakes import FakeClock
from mantle.core.permissions import RESEARCH_ACTIONS, Policy, ResearchAction
from mantle.core.principal import PrincipalKind
from mantle.gateway import authentication
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import bots
from mantle.runtime.permissions import Amount, PermissionEngine, evaluate
from mantle.substrate.bots_fakes import InMemoryBotStore
from mantle.substrate.events_fakes import InMemoryEventLog
from tests.unit.test_permissions import ALICE, BOT, DEVICE, LIMITS, NOW, REQUEST, SCOPE, create

LOCKS = ["research.stop_rule.write", "research.test_eval.request"]
ARCHIVE = "research.archive.write"
OTHER = "research.finding.write"


@pytest.fixture
async def bot():
    return await create(InMemoryBotStore(InMemoryEventLog(FakeClock(NOW))))


def test_action_catalog_is_closed_and_bound_to_classes():
    assert set(RESEARCH_ACTIONS) == set(ResearchAction)
    for name, category in RESEARCH_ACTIONS.items():
        rule = {"class": category, "action": name, "decision": "ask"}
        parsed = Policy.model_validate({"preset": "custom", "rules": [rule]})
        assert parsed.rules[0].model_dump(by_alias=True, exclude_none=True, mode="json") == rule
        for bad in ({"class": "read"}, {"action": "research.unknown"}):
            with pytest.raises(ValidationError):
                Policy.model_validate({"preset": "custom", "rules": [rule | bad]})


def test_specificity_device_scope_action_and_most_restrictive_tie(bot):
    broad = {"class": "record.write", "decision": "deny"}
    archive = {"class": "record.write", "decision": "allow", "action": ARCHIVE}
    request = replace(REQUEST, action_class="record.write", action=ARCHIVE)

    def decide(*rules, target=request):
        actor = replace(bot, permission_mode={"preset": "custom", "rules": list(rules)})
        return evaluate(actor, target, NOW)

    assert decide(broad, archive).result == "allow"
    assert decide(archive, broad).result == "allow"
    assert decide(archive, broad, target=replace(request, action=OTHER)).result == "deny"
    assert decide(archive, broad, target=replace(request, action=None)).result == "deny"
    assert decide(archive, broad | {"scope": SCOPE}).result == "deny"
    assert decide(archive | {"scope": SCOPE}, broad | {"device": str(DEVICE)}).result == "deny"
    assert decide(archive, archive | {"decision": "deny"}).result == "deny"
    assert decide(archive, archive | {"decision": "ask"}).result == "ask"
    assert decide(archive, target=replace(request, tainted_by=("file:1",))).result == "ask"
    assert decide(archive, target=replace(request, action_class="read")).result == "deny"
    assert decide(archive, target=replace(request, action="not-an-action")).result == "deny"


@pytest.mark.parametrize("name", LOCKS)
def test_lock_is_a_ceiling_under_autopilot_and_broad_allow(bot, name):
    category = RESEARCH_ACTIONS[name]
    request = replace(REQUEST, action_class=category, action=name, amount=Amount("usd", 1, 0))
    rule = {"class": category, "decision": "allow", "device": str(DEVICE), "scope": SCOPE}
    auto = {"preset": "autopilot_within_limits", "limits": LIMITS}
    for policy in (auto, auto | {"rules": [rule]}, {"preset": "custom", "rules": [rule]}):
        actor = replace(bot, permission_mode=policy)
        decision = evaluate(actor, request, NOW)
        assert (decision.result, decision.reason) == ("ask", "locked_action")
        assert evaluate(actor, replace(request, within_quota=False), NOW).result == "deny"
    exact = rule | {"action": name}
    malformed = replace(bot, permission_mode=auto | {"rules": [exact]})
    assert evaluate(malformed, request, NOW).result == "deny"
    deny = replace(bot, permission_mode=auto | {"rules": [exact | {"decision": "deny"}]})
    assert evaluate(deny, request, NOW).result == "deny"


async def test_lock_event_is_sanitized():
    clock = FakeClock(NOW)
    events = InMemoryEventLog(clock)
    store = InMemoryBotStore(events)
    await create(store)
    engine = PermissionEngine(store, events, clock)
    for name in LOCKS:
        request = replace(REQUEST, action_class=RESEARCH_ACTIONS[name], action=name)
        assert (await engine.decide(ALICE, request)).reason == "locked_action"
    events = await events.list(ALICE, types={"permission.decided"})
    assert len(events) == 2
    assert all(e.payload["result"] == "pending" and SCOPE not in str(e.payload) for e in events)


async def test_http_rejects_locked_rules_and_previews_typed_actions():
    clock = FakeClock(NOW)
    store = InMemoryBotStore(InMemoryEventLog(clock))
    bot = await create(store)
    app = create_app(readiness=FakeReadiness())
    app.state.login_clock = clock
    app.state.action_permissions = True
    bots.install(app, clock=clock, ids=lambda: UUID(int=7))
    app.dependency_overrides[bots.stores] = lambda: SimpleNamespace(bots=store, clock=clock)

    def session(user=ALICE.user_id, recent=True):
        principal = _issue_principal(
            kind=PrincipalKind.SESSION,
            user_id=user,
            session_id=UUID(int=6),
            step_up_at=NOW if recent else None,
        )
        app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
            principal
        ).resolve_principal

    path = f"/v1/bots/{bot.id}/permission-mode"
    preview = f"/v1/bots/{bot.id}/permissions/preview"
    session()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = {"preset": "custom", "version": bot.version}
        for name in LOCKS:
            rule = {
                "class": RESEARCH_ACTIONS[name],
                "action": name,
                "decision": "allow",
                "scope": "private",
            }
            reply = await client.put(path, json=body | {"rules": [rule]})
            assert reply.status_code == 422
            assert reply.json()["error"]["code"] == "locked_action"
            assert "private" not in reply.text and name not in reply.text
            locked = await client.get(preview, params={"action": name})
            assert locked.status_code == 200
            assert locked.json()["result"] == "ask"
            assert locked.json()["reason"] == "locked_action"
        rule = {"class": "record.write", "action": ARCHIVE, "decision": "deny"}
        malformed = await client.put(path, json=body | {"rules": [rule | {"class": "read"}]})
        assert malformed.status_code == 422
        assert malformed.json()["error"]["code"] == "validation_failed"
        assert (await store.get(ALICE, BOT)).version == bot.version
        session(recent=False)
        assert (await client.put(path, json=body | {"rules": [rule]})).status_code == 401
        session()
        updated = await client.put(path, json=body | {"rules": [rule]})
        assert updated.status_code == 200
        assert updated.json()["permission_mode"]["rules"] == [rule]
        for name, expected in ((ARCHIVE, "deny"), (OTHER, "allow"), ("record.write", "allow")):
            result = await client.get(preview, params={"action": name})
            assert result.status_code == 200
            assert result.json()["result"] == expected
        session(user=UUID(int=55))
        assert (await client.get(preview, params={"action": ARCHIVE})).status_code == 404
        assert (await client.put(path, json=body | {"rules": [rule]})).status_code == 404
