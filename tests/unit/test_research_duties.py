"""Diagnostic proposals never enter the automatic rule-action dispatcher."""

import json
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from mantle.research.auto import Context, Engine
from mantle.research.duties import Experimenter, draft, validate
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.duties_protocol import DIAGNOSE
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.research_auto_protocol import AutoRule
from mantle.substrate.research_events_protocol import Event
from tests.unit.test_research_services import ME, RUN, SCOPE, Lab

ADVICE = {"diagnosis": "Check dimensions", "confidence": 0.5, "proposed_actions": ["stop_run"]}


@pytest.mark.parametrize(
    "value",
    [
        {**ADVICE, "diagnosis": " " * 4},
        {**ADVICE, "diagnosis": "x" * 301},
        {**ADVICE, "confidence": 1.1},
        {**ADVICE, "confidence": True},
        {**ADVICE, "proposed_actions": ["run_script"]},
        {**ADVICE, "proposed_actions": ["stop_run", "stop_run"]},
        {**ADVICE, "proposed_actions": [{"do": "stop_run"}]},
        {**ADVICE, "verified": True},
    ],
)
def test_only_bounded_unverified_suggestions(value):
    with pytest.raises(ValueError):
        validate(value)


async def test_rule_produces_one_private_candidate_without_raw_output_or_experiment_writes():
    lab = Lab()
    bots = InMemoryBotStore(InMemoryEventLog(lab.clock))
    bot = await bots.create(
        ME,
        BotDraft(
            lab.next_id(), "lab-runner", "Lab", "#abcdef", sample_template(), projects=(SCOPE,)
        ),
        lab.clock.now(),
    )
    duties = InMemoryDutyStore({ME.user_id: {bot.id}})
    exp = Experimenter(duties, bots, lab.clock, lab.next_id)
    engine = Engine(
        lab.auto_store,
        lab.queue,
        lab.runs,
        lab.findings,
        lab.next_id,
        lab.clock.now,
        escalate=exp.enqueue,
    )
    event = Event(
        lab.next_id(),
        SCOPE,
        "exp.run.error",
        "sdk",
        run_id=RUN,
        fingerprint="1234567890ab",
        err_class="user_code",
        payload={"stderr": "not-for-model", "message": "not-for-model", "signal": 9},
    )
    assert not (await exp.enqueue(ME, "experimenter", event, 0))["ok"]
    await duties.assign(ME, DIAGNOSE, bot.id, lab.clock.now())
    assert not (await exp.enqueue(ME, "other", event, 0))["ok"]
    assert not (
        await exp.enqueue(ME, "experimenter", replace(event, scope_id=SCOPE + "-other"), 0)
    )["ok"]
    duties.events[ME.user_id, event.id] = event
    rule = AutoRule(
        lab.next_id(), SCOPE, "diagnose", {"kind": event.kind}, ({"do": "escalate_to_bot"},)
    )
    await lab.auto_store.save_rule(ME, rule, lab.clock.now())
    await engine.dry_run(ME, rule, [event])
    assert not await duties.diagnoses(ME, SCOPE)
    fired = await engine.handle(ME, Context(event), only=rule)
    assert fired[0].actions[0]["ok"] is True
    assert await engine.handle(ME, Context(event), only=rule) == []
    (task,) = await duties.diagnoses(ME, SCOPE)
    assert task.input["signal"] == 9 and "not-for-model" not in json.dumps(task.input)
    assert task.subject["event_id"] == str(event.id)
    assert (await draft(ADVICE, "Lab")) == {**ADVICE, "verified": False}
    assert not await lab.auto_store.stops(ME)


async def test_daily_limit_produces_notification_only():
    from mantle.substrate.duties_protocol import DutyBudgetExceeded

    lab = Lab()
    tasks, bots = AsyncMock(), AsyncMock()
    tasks.assignments.return_value = {DIAGNOSE: lab.next_id()}
    bot = bots.get.return_value
    bot.id = lab.next_id()
    bot.scope_id = SCOPE
    bot.status = "active"
    bot.projects = [SCOPE]
    tasks.create.side_effect = DutyBudgetExceeded()
    event = Event(lab.next_id(), SCOPE, "exp.run.error", "sdk")
    result = await Experimenter(tasks, bots, lab.clock, lab.next_id).enqueue(
        ME, "experimenter", event, 0
    )
    assert result["do"] == "notify" and result["ok"] is True
