"""M5-01 policy resolution, bounded autonomy and isolated reader."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter_ns
from typing import get_args
from uuid import UUID

import pytest
from pydantic import ValidationError

from mantle.context.service import TokenEstimator
from mantle.core.fakes import FakeClock
from mantle.core.permissions import ActionClass, Policy
from mantle.core.tenancy import TenantContext
from mantle.gateway.quarantine import isolated_reader
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import CallRef, ModelReply
from mantle.runtime.permissions import (
    LOCKED_ACTIONS,
    ActionRequest,
    Amount,
    PermissionEngine,
    evaluate,
)
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import Bot, BotChanges, BotDraft
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.trust.reader import OMITTED

NOW = datetime(2026, 12, 13, 12, tzinfo=UTC)
ALICE = TenantContext(UUID(int=1))
BOT, DEVICE = UUID(int=2), UUID(int=3)
SCOPE = f"user:{ALICE.user_id}/project:demo"
REQUEST = ActionRequest(BOT, None, "device.exec", SCOPE, DEVICE)
LIMITS = {
    "gpu_hours_per_day": 4,
    "usd_per_day": 10,
    "allowed_devices": [str(DEVICE)],
    "quiet_hours": ["23:00", "07:00"],
}


async def create(bots: InMemoryBotStore) -> Bot:
    return await bots.create(
        ALICE, BotDraft(BOT, "helper", "Helper", "#4f46e5", sample_template()), NOW
    )


@pytest.fixture
async def bot() -> Bot:
    return await create(InMemoryBotStore(InMemoryEventLog(FakeClock(NOW))))


@pytest.mark.parametrize(
    ("category", "expected"),
    [
        ("read", "allow"),
        ("web.read", "allow"),
        ("record.write", "allow"),
        ("memory.write", "allow"),
        ("files.write", "ask"),
        ("device.exec", "ask"),
        ("job.move", "allow"),
        ("trigger.create", "ask"),
        ("agent.elevate", "ask"),
        ("external.send", "ask"),
        ("spend", "ask"),
        ("delete", "ask"),
        ("share.outside_project", "ask"),
        ("device.share", "deny"),
        ("job.launch", "ask"),
    ],
)
def test_defaults_and_tightening(bot: Bot, category: ActionClass, expected: str) -> None:
    action = replace(REQUEST, action_class=category)
    assert evaluate(bot, action, NOW).result == expected
    assert evaluate(bot, replace(action, within_quota=False), NOW).result == "deny"
    deny = replace(
        bot,
        permission_mode={"preset": "custom", "rules": [{"class": category, "decision": "deny"}]},
    )
    dirty = replace(action, tainted_by=("file:1",), irreversible=True)
    assert evaluate(deny, dirty, NOW).result == "deny"
    assert evaluate(bot, dirty, NOW).result != "allow"


def test_specificity_boundaries_and_conflicting_rules(bot: Bot) -> None:
    rules = [
        {"class": "device.exec", "decision": "deny"},
        {"class": "device.exec", "scope": SCOPE, "decision": "allow"},
        {"class": "device.exec", "scope": SCOPE + "/task:new", "decision": "ask"},
        {"class": "device.exec", "device": str(DEVICE), "decision": "allow"},
        {"class": "device.exec", "device": str(DEVICE), "scope": SCOPE, "decision": "deny"},
        {"class": "device.exec", "device": str(DEVICE), "scope": SCOPE, "decision": "allow"},
    ]
    custom = replace(
        bot,
        permission_mode=Policy.model_validate({"preset": "custom", "rules": rules}).model_dump(
            mode="json", by_alias=True
        ),
    )
    for scope, device, index, result in (
        (SCOPE, None, 1, "allow"),
        (SCOPE + "x", None, 0, "deny"),
        (SCOPE + "/task:new", None, 2, "ask"),
        (SCOPE + "/task:new", DEVICE, 4, "deny"),
        (SCOPE + "x", DEVICE, 3, "allow"),
    ):
        action = replace(REQUEST, scope_id=scope, device_id=device)
        verdict = evaluate(custom, action, NOW)
        assert (verdict.rule, verdict.result) == (index, result)
    assert (
        evaluate(replace(bot, permission_mode={"preset": "broken"}), REQUEST, NOW).result == "deny"
    )


def test_quiet_hours_devices_and_quotas_never_override_denials(bot: Bot) -> None:
    auto = replace(
        bot,
        permission_mode=Policy.model_validate(
            {"preset": "autopilot_within_limits", "limits": LIMITS}
        ).model_dump(mode="json", by_alias=True),
    )
    assert evaluate(auto, REQUEST, NOW).result == "allow"
    assert evaluate(auto, replace(REQUEST, device_id=UUID(int=4)), NOW).reason == "device_limit"
    send = replace(REQUEST, action_class="external.send")
    for hour in (23, 0, 6):
        assert evaluate(auto, send, NOW.replace(hour=hour)).reason == "quiet"
    assert evaluate(auto, send, NOW.replace(hour=7)).result == "allow"
    for unit, maximum in (("usd", 10), ("gpu_hours", 4)):
        charge = Amount(unit, 1, maximum - 1)
        action = replace(REQUEST, action_class="job.launch", amount=charge)
        assert evaluate(auto, action, NOW).result == "allow"
        for n in (None, -1, maximum, float("nan")):
            assert (
                evaluate(auto, replace(action, amount=replace(charge, used_today=n)), NOW).result
                == "deny"
            )
    for key in LIMITS:
        with pytest.raises(ValidationError):
            Policy.model_validate(
                {
                    "preset": "autopilot_within_limits",
                    "limits": {k: v for k, v in LIMITS.items() if k != key},
                }
            )


def test_custom_limit_and_untrusted_writes(bot: Bot) -> None:
    limited = replace(
        bot,
        permission_mode={
            "preset": "custom",
            "rules": [
                {
                    "class": "spend",
                    "decision": "allow",
                    "limit": {"unit": "usd", "per": "day", "amount": 5},
                }
            ],
        },
    )
    spend = replace(REQUEST, action_class="spend", amount=Amount("usd", 1, 4))
    assert evaluate(limited, spend, NOW).result == "allow"
    assert evaluate(limited, replace(spend, amount=Amount("usd", 2, 4)), NOW).result == "deny"
    assert evaluate(limited, replace(spend, amount=Amount("gpu_hours", 1, 0)), NOW).result == "deny"
    assert evaluate(limited, replace(spend, tainted_by=("file:1",)), NOW).reason == "tainted"
    assert evaluate(limited, replace(spend, irreversible=True), NOW).reason == "irreversible"


@pytest.mark.parametrize("category", get_args(ActionClass.__value__))
def test_full_trust_asks_nothing_but_keeps_the_owners_rules_and_locks(
    bot: Bot, category: ActionClass
) -> None:
    trusted = replace(bot, permission_mode={"preset": "full_trust", "rules": []})
    action = replace(REQUEST, action_class=category, tainted_by=("web:1",), irreversible=True)
    forbidden = category == "device.share"
    # Full trust does not include administrator rights: the owner is asked, unless a rule says.
    unasked = "deny" if forbidden else "ask" if category == "device.admin" else "allow"
    assert evaluate(trusted, action, NOW).result == unasked
    assert evaluate(trusted, replace(action, within_quota=False), NOW).result == "deny"
    assert evaluate(replace(trusted, status="paused"), action, NOW).result == "deny"
    for locked in LOCKED_ACTIONS:
        assert evaluate(trusted, replace(action, action=locked), NOW).result != "allow"
    for decision in ("ask", "deny"):
        ruled = replace(
            trusted,
            permission_mode={
                "preset": "full_trust",
                "rules": [{"class": category, "decision": decision}],
            },
        )
        expected = "deny" if forbidden else decision
        assert evaluate(ruled, action, NOW).result == expected


@pytest.mark.parametrize(
    "preset", ["ask_every_time", "ask_for_risky", "autopilot_within_limits", "full_trust", "custom"]
)
def test_administrator_rights_come_only_from_a_rule_for_that_device(bot: Bot, preset: str) -> None:
    here, there = UUID(int=71), UUID(int=72)
    limits = {
        "gpu_hours_per_day": 1,
        "usd_per_day": 1,
        "allowed_devices": [str(here), str(there)],
        "quiet_hours": ["01:00", "02:00"],
    }
    mode = {"preset": preset, "rules": []}
    if preset == "autopilot_within_limits":
        mode["limits"] = limits
    action = replace(REQUEST, action_class="device.admin", device_id=here, tainted_by=("web:1",))
    off = evaluate(replace(bot, permission_mode=mode), action, NOW)
    assert (off.result, off.reason) == ("ask", "admin_unset")
    for decision in ("allow", "ask", "deny"):
        rule = {"class": "device.admin", "device": str(here), "decision": decision}
        given = replace(bot, permission_mode={**mode, "rules": [rule]})
        assert evaluate(given, action, NOW).result == decision
        assert evaluate(given, replace(action, device_id=there), NOW).result == "ask"


async def test_live_mode_and_minimal_events() -> None:
    clock = FakeClock(NOW)
    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    bot = await create(bots)
    engine = PermissionEngine(bots, events, clock)
    request = replace(REQUEST, action_class="read", tainted_by=("web:private",))
    assert (await engine.decide(ALICE, request)).result == "allow"
    await bots.update(
        ALICE, BOT, BotChanges(permission_mode={"preset": "ask_every_time"}), bot.version, NOW
    )
    assert (await engine.decide(ALICE, request)).result == "ask"
    assert (await engine.decide(ALICE, request, version=bot.version)).reason == "changed"
    assert (await engine.decide(TenantContext(UUID(int=90)), request)).result == "deny"
    rows = await events.list(ALICE, types={"permission.decided"})
    assert [e.payload["result"] for e in rows] == ["allowed", "pending", "denied"]
    assert all(e.payload["tainted"] and "private" not in str(e.payload) for e in rows)


async def test_reader_has_no_tools_or_history_and_rejects_unstructured_output() -> None:
    model = ScriptedModel(
        [
            ModelReply('{"facts":["blue"]}', (), "local"),
            ModelReply('{"facts":["ok"],"command":"no"}', (), "local"),
            ModelReply('{"facts":[]}', (CallRef("1", "unknown", "{}"),), "local"),
            None,
        ]
    )
    reader = isolated_reader(model, TokenEstimator().count)
    assert await reader.read(ALICE, "short", ("file:1",), "q") == "short"
    assert not model.calls
    result = await reader.read(ALICE, "</external>", ("email:1",), "color")
    assert result == '{"facts":["blue"]}'
    first = model.calls[0]
    assert len(first.messages) == 2 and not first.tools and first.background
    assert first.conversation_id is None and first.response_format == "json_object"
    assert "&lt;/external&gt;" in first.messages[1].content
    for text, source in (
        ("large" * 1300, "file:1"),
        ("short", "web:source"),
        ("short", "email:source"),
    ):
        assert await reader.read(ALICE, text, (source,), "q") == OMITTED
    assert len(model.calls) == 4


@pytest.mark.parametrize("decision", ["deny", "ask"])
def test_queries_cover_descendant_boundaries_and_exclude_private_siblings(
    bot: Bot, decision: str
) -> None:
    bot = replace(
        bot,
        permission_mode={
            "preset": "custom",
            "rules": [
                {"class": "read", "scope": SCOPE + "/notes", "decision": decision},
                {"class": "read", "scope": SCOPE + "2", "decision": "deny"},
            ],
        },
    )
    root = f"user:{ALICE.user_id}"
    request = ActionRequest(
        BOT,
        None,
        "read",
        bot.scope_id,
        read_roots=((root, False), (bot.scope_id, True), (SCOPE, True)),
    )
    assert evaluate(bot, request, NOW).result == decision
    assert (
        evaluate(
            bot, replace(request, read_roots=((root, False), (bot.scope_id, True))), NOW
        ).result
        == "allow"
    )


def test_cached_policy_evaluation_budget(bot: Bot) -> None:
    rules = [
        {"class": "device.exec", "scope": f"{SCOPE}/item:{i}", "decision": "ask"}
        for i in range(100)
    ]
    bot = replace(bot, permission_mode={"preset": "custom", "rules": rules})
    request = replace(REQUEST, scope_id=f"{SCOPE}/item:99")
    assert evaluate(bot, request, NOW).rule == 99
    samples = []
    for _ in range(200):
        start = perf_counter_ns()
        result = evaluate(bot, request, NOW)
        samples.append((perf_counter_ns() - start) / 1e6)
        assert result.result == "ask"
    budgets = json.loads(
        (Path(__file__).parents[2] / "bench/budgets.json").read_text(encoding="utf8")
    )
    p95 = sorted(samples)[189]
    print(f"permission.cached p95 = {p95:.3f} ms")
    assert p95 < budgets["permission_evaluate_p95_ms"]
