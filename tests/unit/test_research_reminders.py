"""Bots set reminders for themselves and are woken in their chat (m32 §0.4)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from mantle.gateway.routes import research_reminders
from mantle.research.reminders import Reminders, draft
from mantle.runtime.tools import ToolError
from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound
from mantle.substrate.reminders_fakes import InMemoryReminderStore
from mantle.substrate.reminders_protocol import WAKE_LIMIT, wake_text
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE
from tests.unit.test_research_tools import ID, _world

PRIVATE = "private reminder text"


@pytest.fixture
async def proposal(api):
    lab = api.lab
    store = InMemoryReminderStore()
    bot, run, ref, chat = lab.next_id(), lab.next_id(), lab.next_id(), lab.next_id()
    store.activate(ME, SCOPE, bot, run, 0, 1, conversation_id=chat)
    store.chat(ME, chat, SCOPE, bot)
    store.refs[ME.user_id, ref] = SCOPE
    service = Reminders(store, lab.clock, lab.next_id)
    api.app.dependency_overrides[research_reminders.reminders] = lambda: service
    row = await service.propose(
        ME,
        SCOPE,
        bot,
        1,
        run,
        0,
        {"note": PRIVATE, "after": 60, "context_refs": [str(ref)]},
        conversation_id=chat,
    )
    return service, store, row, ref, chat


async def test_bot_schedules_directly_and_owner_cancels(api, proposal):
    service, store, row, ref, chat = proposal
    # No owner confirmation: the wake-up job exists as soon as the bot asks.
    assert row.status == "scheduled" and row.version == 1
    (job,) = store.jobs
    assert job.payload == {"reminder_id": str(row.id)} and job.run_after == row.due_at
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
        "origin",
    }
    assert PRIVATE not in result.text
    path = f"reminders/{row.id}/decision"
    body = {"scope": SCOPE, "decision": "cancel", "version": 1}
    # Only the owner's browser cancels, never an SDK token.
    assert (await api.client.post(path, json=body)).status_code == 401
    api.browser()
    listing = (await api.client.get("reminders", params=params)).json()
    assert listing[0]["note"] == PRIVATE and listing[0]["context_refs"] == [str(ref)]
    for extra in ({"version": True}, {"note": PRIVATE}, {"decision": "confirm"}):
        refused = await api.client.post(path, json=body | extra)
        assert refused.status_code == 422 and PRIVATE not in refused.text
    cancel = await api.client.post(path, json=body)
    assert cancel.status_code == 200 and cancel.json()["status"] == "cancelled"
    assert (await api.client.post(path, json=body)).status_code == 409
    delivered = []

    async def deliver(item, work):  # noqa: ANN001, ANN202
        delivered.append(item)
        return True

    await store.wake(ME, row.id, api.lab.next_id(), row.due_at, deliver)
    assert not delivered


async def test_wake_posts_into_the_chat_and_counts_against_the_budget(api, proposal):
    service, store, row, ref, chat = proposal
    delivered = []

    async def deliver(item, work):  # noqa: ANN001, ANN202
        delivered.append(item)
        return True

    task = api.lab.next_id()
    await store.wake(ME, row.id, task, row.due_at - timedelta(seconds=1), deliver)
    assert not delivered  # not due yet
    await store.wake(ME, row.id, task, row.due_at, deliver)
    (woken,) = delivered
    assert woken.task_id == task and woken.conversation_id == chat
    message, brief = wake_text(woken)
    assert PRIVATE not in message and PRIVATE in brief and str(ref) in brief
    (after,) = await store.reminders(ME, SCOPE, row.bot_id)
    assert after.status == "dispatched" and after.task_id == task
    await store.wake(ME, row.id, api.lab.next_id(), row.due_at, deliver)
    assert len(delivered) == 1  # once only
    # A chat that can no longer take it fails the reminder without a task.
    late = await service.propose(
        ME,
        SCOPE,
        row.bot_id,
        1,
        row.run_id,
        0,
        {"note": "x", "after": 5},
        conversation_id=chat,
    )

    async def refuse(item, work):  # noqa: ANN001, ANN202
        return False

    await store.wake(ME, late.id, api.lab.next_id(), late.due_at, refuse)
    rows = {r.id: r for r in await store.reminders(ME, SCOPE, row.bot_id)}
    assert rows[late.id].status == "failed" and rows[late.id].task_id is None
    # The project's rolling wake budget.
    now, base = row.due_at, store._rows[ME.user_id, row.id]
    for _ in range(WAKE_LIMIT):
        extra = api.lab.next_id()
        store._rows[ME.user_id, extra] = replace(
            base, id=extra, status="dispatched", dispatched_at=now, task_id=api.lab.next_id()
        )
    last = await service.propose(
        ME,
        SCOPE,
        row.bot_id,
        1,
        row.run_id,
        0,
        {"note": "y", "after": 7},
        conversation_id=chat,
    )
    await store.wake(ME, last.id, api.lab.next_id(), last.due_at, deliver)
    assert store._rows[ME.user_id, last.id].status == "budget_exceeded"


async def test_local_agent_sets_a_reminder_through_the_sdk(api):
    lab = api.lab
    store = InMemoryReminderStore()
    bot, chat, stranger = lab.next_id(), lab.next_id(), lab.next_id()
    store.member(ME, SCOPE, bot)
    store.chat(ME, chat, SCOPE, bot)
    service = Reminders(store, lab.clock, lab.next_id)
    api.app.dependency_overrides[research_reminders.reminders] = lambda: service
    body = {
        "scope": SCOPE,
        "bot_id": str(bot),
        "conversation_id": str(chat),
        "note": PRIVATE,
        "after": 7200,
    }
    api.token("experiments.read")
    assert (await api.client.post("reminders", json=body)).status_code == 403
    api.token("experiments.write")
    made = await api.client.post("reminders", json=body)
    assert made.status_code == 201, made.text
    reply = made.json()
    assert reply["status"] == "scheduled" and reply["origin"] == "sdk" and reply["run_id"] is None
    assert PRIVATE not in made.text and len(store.jobs) == 1
    # A retry in the same minute is the same reminder.
    again = await api.client.post("reminders", json=body)
    assert again.json()["id"] == reply["id"] and len(store.jobs) == 1
    # Not a member of that chat, another chat, both times, or a hidden project: refused.
    for change in (
        {"bot_id": str(stranger)},
        {"conversation_id": str(stranger)},
        {"at": "2026-12-30T00:00:00Z"},
        {"scope": SCOPE + "-another"},
        {"after": 0},
    ):
        refused = await api.client.post("reminders", json=body | change)
        assert refused.status_code in (404, 409, 422), change
        assert PRIVATE not in refused.text


async def test_scoped_sdk_reminder_keeps_distinct_deadlines_and_rechecks_chat(api):
    lab = api.lab
    store = InMemoryReminderStore()
    bot, chat = lab.next_id(), lab.next_id()
    store.member(ME, SCOPE, bot)
    store.chat(ME, chat, SCOPE, bot)
    api.app.dependency_overrides[research_reminders.reminders] = lambda: Reminders(
        store, lab.clock, lab.next_id
    )
    body = {
        "scope": SCOPE,
        "bot_id": str(bot),
        "conversation_id": str(chat),
        "note": PRIVATE,
    }
    api.token("experiments.write", scope=SCOPE + "-another")
    assert (await api.client.post("reminders", json=body | {"after": 60})).status_code == 403
    api.token("experiments.write", scope=SCOPE)
    deadlines = [lab.clock.now() + timedelta(seconds=n) for n in (60, 61)]
    for stamp in deadlines:
        new_reminder = body | {"at": stamp.isoformat()}
        first = await api.client.post("reminders", json=new_reminder)
        repeat = await api.client.post("reminders", json=new_reminder)
        assert first.status_code == repeat.status_code == 201
        assert first.json()["id"] == repeat.json()["id"]
    assert [job.run_after for job in store.jobs] == deadlines

    store.chat(ME, chat, SCOPE)

    async def unexpected_delivery(item, work):  # noqa: ANN001, ANN202
        pytest.fail("A Bot that left the chat must not be woken")

    rows = await store.reminders(ME, SCOPE, bot)
    for row in rows:
        await store.wake(ME, row.id, lab.next_id(), row.due_at, unexpected_delivery)
    assert all(row.status == "failed" for row in await store.reminders(ME, SCOPE, bot))


async def test_owner_confirmed_0080_reminder_dispatches_as_advice(api, proposal):
    _, store, row, _, _ = proposal
    legacy = replace(store._rows[ME.user_id, row.id], conversation_id=None, version=2)
    store._rows[ME.user_id, row.id] = legacy
    task_id = api.lab.next_id()
    await store.wake(ME, row.id, task_id, row.due_at)
    task = await store.duties.get(ME, task_id)
    assert task.duty == "bot.remind"
    assert task.subject == {"project": SCOPE, "reminder_id": str(row.id)}
    assert task.input["note"] == PRIVATE
    (result,) = await store.reminders(ME, SCOPE, row.bot_id)
    assert result.status == "dispatched" and result.task_status == "queued"


async def test_hidden_project_and_invalid_times(api, proposal):
    service, store, row, ref, chat = proposal
    path = f"reminders/{row.id}/decision"
    for user, scope in ((OTHER, SCOPE), (ME, SCOPE + "-another"), (ME, SCOPE + "/task:one")):
        api.browser(user)
        read = await api.client.get("reminders", params={"scope": scope, "bot_id": str(row.bot_id)})
        decision = await api.client.post(
            path, json={"scope": scope, "decision": "cancel", "version": 1}
        )
        assert read.status_code == decision.status_code == 404
        assert PRIVATE not in read.text + decision.text
    now = api.lab.clock.now()
    for stamp in (
        now,
        now - timedelta(seconds=1),
        now + timedelta(days=31),
        now.replace(tzinfo=None),
    ):
        with pytest.raises(DutyConflict):
            await service.propose(
                ME,
                SCOPE,
                row.bot_id,
                1,
                row.run_id,
                0,
                {"at": stamp.isoformat(), "note": PRIVATE},
                conversation_id=chat,
            )
    # Outside a chat (e.g. a duty task) there is nowhere to wake the bot.
    with pytest.raises(DutyConflict):
        await service.propose(ME, SCOPE, row.bot_id, 1, row.run_id, 0, {"after": 9, "note": "n"})
    # A stale lease or another project's chat is refused.
    other_chat = api.lab.next_id()
    store.chat(ME, other_chat, SCOPE, row.bot_id)
    with pytest.raises(DutyNotFound):
        await service.propose(
            ME,
            SCOPE,
            row.bot_id,
            1,
            row.run_id,
            0,
            {"after": 9, "note": "n"},
            conversation_id=other_chat,
        )
    with pytest.raises(DutyNotFound):
        await service.propose(
            ME,
            SCOPE,
            row.bot_id,
            1,
            row.run_id,
            1,
            {"after": 9, "note": "n"},
            conversation_id=chat,
        )
    due = now + timedelta(days=1)
    item = await service.propose(
        ME,
        SCOPE,
        row.bot_id,
        1,
        row.run_id,
        0,
        {"at": due.isoformat(), "note": PRIVATE},
        conversation_id=chat,
    )
    assert item.due_at == due and item.status == "scheduled"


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
