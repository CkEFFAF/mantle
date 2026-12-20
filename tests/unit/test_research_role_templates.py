"""m32 §5.1 defaults belong to new research workspace slots only."""

from dataclasses import replace
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.permissions import RESEARCH_ACTIONS
from mantle.substrate.bots_fakes import InMemoryBotStore, InMemoryTemplateStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.workspaces.service import WorkspaceBootstrap
from tests.unit.test_workspace_bootstrap import ALICE, START, world

SLOTS = ("research-partner", "lab-runner", "code-helper")
DECISIONS = {
    "research.archive.write": ("allow", "allow", "ask"),
    "research.finding.write": ("allow", "allow", "ask"),
    "research.queue.submit": ("deny", "ask", "deny"),
    "research.queue.reorder": ("deny", "ask", "deny"),
    "research.run.stop": ("deny", "allow", "deny"),
    "research.baseline.write": ("ask", "ask", "deny"),
    "research.test_eval.request": ("deny", "ask", "deny"),
    "research.doc.edit": ("ask", "deny", "deny"),
    "research.stop_rule.write": ("deny", "deny", "deny"),
}
ORIGINAL = {"preset": "ask_for_risky", "rules": []}


async def test_new_research_slots_get_the_exact_matrix_and_keep_user_changes():
    service, bots, _ = world()
    await service.ensure(ALICE)
    members = {b.slug: b for b in await bots.list_bots(ALICE)}
    assert set(SLOTS) <= members.keys()
    assert DECISIONS.keys() == RESEARCH_ACTIONS.keys()
    for slug, bot in members.items():
        if slug not in SLOTS:
            assert bot.permission_mode == ORIGINAL
            continue
        mode = bot.permission_mode
        assert mode["preset"] == "ask_for_risky"
        assert len(mode["rules"]) == len(DECISIONS)
        assert {r["action"]: (r["class"], r["decision"]) for r in mode["rules"]} == {
            name: (RESEARCH_ACTIONS[name], values[SLOTS.index(slug)])
            for name, values in DECISIONS.items()
        }

    lab = members["lab-runner"]
    custom = {"preset": "ask_every_time", "rules": []}
    changed = await bots.update(
        ALICE, lab.id, BotChanges(permission_mode=custom), lab.version, START
    )
    await service.ensure(ALICE)
    assert await bots.get(ALICE, lab.id) == changed


async def test_existing_dedicated_bot_is_not_backfilled_even_with_an_unmodified_mode():
    service, bots, _ = world()
    old = await bots.create(
        ALICE,
        BotDraft(UUID(int=41), "lab-runner", "Mine", "#123456", sample_template("lab")),
        START,
    )
    assert old.permission_mode == ORIGINAL
    await service.ensure(ALICE)
    assert await bots.get(ALICE, old.id) == old


@pytest.mark.parametrize(
    ("version", "mode"),
    [
        (1, {"preset": "custom", "rules": [{"class": "record.write", "decision": "deny"}]}),
        (1, {"preset": "ask_for_risky", "rules": [{"class": "job.move", "decision": "deny"}]}),
        (2, ORIGINAL),
    ],
)
async def test_operator_policy_and_future_template_versions_are_not_overridden(version, mode):
    template = replace(sample_template("lab", version), default_permission_mode=mode)
    templates = InMemoryTemplateStore([template])
    events = InMemoryEventLog(FakeClock(START))
    bots = InMemoryBotStore(events)
    sequence = iter(range(100, 500))
    service = WorkspaceBootstrap(
        InMemoryScopeStore(events),
        bots,
        templates,
        InMemoryConversationStore(events, lambda *_: True, lambda *_: True),
        lambda: UUID(int=next(sequence)),
        lambda: START,
    )
    await service.ensure(ALICE)
    lab = next(b for b in await bots.list_bots(ALICE) if b.slug == "lab-runner")
    assert lab.permission_mode == mode
    assert await templates.template("lab") == template
