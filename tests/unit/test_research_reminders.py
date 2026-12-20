"""Reminders are proposed by a live Bot and scheduled only by its owner."""

from datetime import timedelta

import pytest

from mantle.auth.principal import background_principal
from mantle.gateway.routes import research_reminders
from mantle.research.reminders import Reminders, draft
from mantle.runtime.tools import ToolError
from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound
from mantle.substrate.reminders_fakes import InMemoryReminderStore
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE
from tests.unit.test_research_tools import ID, _world

PRIVATE = "private reminder text"


@pytest.fixture
async def proposal(api):
    lab = api.lab
    store = InMemoryReminderStore()
    bot, run, ref = lab.next_id(), lab.next_id(), lab.next_id()
    store.activate(ME, SCOPE, bot, run, 0, 1)
    store.refs[ME.user_id, ref] = SCOPE
    service = Reminders(store, lab.clock, lab.next_id)
    api.app.dependency_overrides[research_reminders.reminders] = lambda: service
    row = await service.propose(
        ME, SCOPE, bot, 1, run, 0, {"note": PRIVATE, "after": 60, "context_refs": [str(ref)]}
    )
    return service, store, row, ref


async def test_bounded_wake_is_browser_confirmed_cancellable_and_redacted(api, proposal):
    service, store, row, ref = proposal
    assert row.status == "pending" and not store.jobs
    assert row.due_at == api.lab.clock.now() + timedelta(seconds=60)
    params = {"scope": SCOPE, "bot_id": str(row.bot_id)}
    api.token("experiments.write")
    assert (await api.client.get("reminders", params=params)).status_code == 403
    api.token("experiments.read", "experiments.write")
    result = await api.client.get("reminders", params=params)
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    (summary,) = result.json()
    assert set(summary) == {
        "id",
        "bot_id",
        "run_id",
        "scope_id",
        "status",
        "created_at",
        "due_at",
        "version",
        "task_id",
    }
    path = f"reminders/{row.id}/decision"
    body = {"scope": SCOPE, "decision": "confirm", "version": 1}
    assert (await api.client.post(path, json=body)).status_code == 401
    with pytest.raises(DutyNotFound):
        await service.decide(background_principal(ME.user_id), SCOPE, row.id, "confirm", 1)
    assert not store.jobs
    api.browser()
    listing = await api.client.get("reminders", params=params)
    assert listing.json() == [
        summary | {"note": PRIVATE, "context_refs": [str(ref)], "advice": None, "task_status": None}
    ]
    for extra in ({"version": True}, {"note": PRIVATE}, {"decision": "approve"}):
        refused = await api.client.post(path, json=body | extra)
        assert refused.status_code == 422 and PRIVATE not in refused.text
    ok = await api.client.post(path, json=body)
    assert ok.status_code == 200 and ok.json() == summary | {"status": "scheduled", "version": 2}
    assert (await api.client.post(path, json=body)).status_code == 409
    (job,) = store.jobs
    assert job.payload == {"reminder_id": str(row.id)} and job.run_after == row.due_at
    cancel = await api.client.post(path, json=body | {"decision": "cancel", "version": 2})
    assert cancel.status_code == 200 and cancel.json()["status"] == "cancelled"
    await store.wake(ME, row.id, api.lab.next_id(), row.due_at)
    assert (await store.reminders(ME, SCOPE, row.bot_id))[0].task_id is None


async def test_hidden_project_and_expired_confirmation(api, proposal):
    service, store, row, ref = proposal
    path = f"reminders/{row.id}/decision"
    for user, scope in ((OTHER, SCOPE), (ME, SCOPE + "-another"), (ME, SCOPE + "/task:one")):
        api.browser(user)
        read = await api.client.get("reminders", params={"scope": scope, "bot_id": str(row.bot_id)})
        decision = await api.client.post(
            path, json={"scope": scope, "decision": "confirm", "version": 1}
        )
        assert read.status_code == decision.status_code == 404
        assert PRIVATE not in read.text + decision.text
    api.browser()
    api.lab.clock.advance(timedelta(seconds=60))
    body = {"scope": SCOPE, "decision": "confirm", "version": 1}
    assert (await api.client.post(path, json=body)).status_code == 409
    assert not store.jobs
    now = api.lab.clock.now()
    for stamp in (
        now,
        now - timedelta(seconds=1),
        now + timedelta(days=31),
        now.replace(tzinfo=None),
    ):
        with pytest.raises(DutyConflict):
            await service.propose(
                ME, SCOPE, row.bot_id, 1, row.run_id, 0, {"at": stamp.isoformat(), "note": PRIVATE}
            )
    due = now + timedelta(days=1)
    item = await service.propose(
        ME, SCOPE, row.bot_id, 1, row.run_id, 0, {"at": due.isoformat(), "note": PRIVATE}
    )
    assert item.due_at == due and item.status == "pending" and not store.jobs


@pytest.mark.parametrize(
    "times",
    [
        {},
        {"after": True},
        {"after": 0},
        {"after": 2592001},
        {"after": 1.5},
        {"at": "2026-12-19T17:00:00"},
        {"at": "2026-12-19T17:00:00+01:61"},
        {"at": "2026-02-30T00:00:00Z"},
        {"at": "2026-12-19T00:00:00Z", "after": 60},
        {"after": 60, "scope": SCOPE},
        {"after": 60, "bot_id": ID},
        {"after": 60, "note": " "},
        {"after": 60, "context_refs": [ID, ID]},
        {"after": 60, "context_refs": ["foreign"]},
        {"after": 60, "context_refs": [ID] * 9},
        {"after": 60, "note": "😀" * 500},
    ],
)
async def test_reminder_invalid_arguments_rejected_before_tool_approval(times):
    world = await _world()
    ctx = world.context("bot.remind")
    with pytest.raises(ToolError, match="Invalid research arguments"):
        await world.guard.before(ctx, world.tools["bot.remind"], {"note": PRIVATE} | times)
    assert not world.calls and not await world.access.approvals(ctx.tenant)


async def test_advice_cannot_contain_an_action_or_verified_flag():
    assert await draft({"advice": "对比基线"}, "bot") == {"advice": "对比基线", "verified": False}
    for bad in (
        {"advice": " "},
        {"advice": "ok", "verified": True},
        {"advice": "ok", "command": "stop"},
    ):
        with pytest.raises(ValueError):
            await draft(bad, "bot")
