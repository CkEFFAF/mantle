"""Automation logic with deterministic clocks and real event/transaction fakes."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import count
from uuid import UUID

import pytest
from pydantic import SecretBytes

from mantle.automation.conditions import compile_condition, matches
from mantle.automation.models import TriggerChanges, TriggerDefinition, TriggerSpec, TriggerTemplate
from mantle.automation.schedule import calendar
from mantle.automation.service import TriggerEngine
from mantle.core.fakes import FakeClock
from mantle.core.redaction import redact_text
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import Event, EventActor, EventDraft
from mantle.substrate.protocol import Owner
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.triggers_fakes import InMemoryTriggerStore
from mantle.substrate.triggers_protocol import HookLimited, TriggerConflict, TriggerMissing
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceBot

CTX = TenantContext(UUID(int=1))
OTHER = TenantContext(UUID(int=2))
BOT = UUID(int=3)
NOW = datetime(2026, 1, 1, tzinfo=UTC)
ACTOR = EventActor("system", None, "internal")
OWNER = Owner.user(CTX.user_id)


def definition(kind="manual", **options):
    return TriggerDefinition(
        bot_id=BOT,
        name="Daily",
        kind=kind,
        spec=TriggerSpec(**options),
        task_template=TriggerTemplate(title="Check report", description="Check for changes"),
    )


def event(task=UUID(int=4), status="failed", kind="task.updated", index=1):
    return Event(
        index,
        NOW,
        OWNER,
        ACTOR,
        kind,
        {"user_id": str(CTX.user_id), "task_id": str(task), "bot_id": str(BOT), "status": status},
        None,
        None,
        "internal",
    )


@pytest.fixture
async def automation():
    clock = FakeClock(NOW)
    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    await bots.create(
        CTX, BotDraft(BOT, "reader", "Reader", "#112233", sample_template()), clock.now()
    )
    tasks = InMemoryTaskStore(events, lambda ctx, bot: (3, "active"))
    ids = count(10)
    return TriggerEngine(
        InMemoryTriggerStore(events),
        tasks,
        bots,
        clock,
        lambda: UUID(int=next(ids)),
        keys=KeyRing(SecretBytes(b"k" * 32), {}),
    )


def test_schedule_handles_dst_leap_day_and_local_time():
    fall = calendar("30 1 * * *", "America/New_York")
    first = fall.at(datetime(2026, 11, 1, tzinfo=UTC))
    second = fall.at(first)
    assert (first.hour, second.hour) == (5, 6)
    assert second - first == timedelta(hours=1)
    assert fall.at(second, previous=True) == second
    spring = calendar("30 2 * * *", "America/New_York")
    assert spring.at(datetime(2026, 3, 8, tzinfo=UTC)) == datetime(2026, 3, 9, 6, 30, tzinfo=UTC)
    assert calendar("0 0 29 feb *", "UTC").at(NOW) == datetime(2028, 2, 29, tzinfo=UTC)
    assert calendar("0,15-45/15 8 * JAN mon-fri", "Asia/Shanghai").at(NOW) == NOW + timedelta(
        minutes=15
    )
    assert calendar("0 0 31 * 7", "UTC").at(NOW).day == 4


@pytest.mark.parametrize(
    "cron",
    [
        "0 0 31 feb *",
        "0 0 0 * *",
        "*/0 * * * *",
        "@daily",
        "0 24 * * *",
        "0 1 * * 8",
        "* * * * * *",
    ],
)
def test_invalid_cron(cron):
    with pytest.raises(ValueError):
        calendar(cron, "UTC").at(NOW)
    with pytest.raises(ValueError):
        calendar("* * * * *", "Unknown/Town")


def test_condition_subset_and_aliases():
    assert matches('status == "failed" and bot == $self', event(), BOT)
    assert matches('payload.status in ["failed", "paused"] && !(bot != self)', event(), BOT)
    assert not matches('status == "and $self" or bot != self', event(), BOT)
    with pytest.raises(ValueError):
        matches("status", event(), BOT)
    with pytest.raises(ValueError):
        matches("missing.field == 1", event(), BOT)


@pytest.mark.parametrize(
    "expr",
    [
        "x = 1",
        "x + 1 > 0",
        "a.b()",
        "size(x) == 1",
        "true ? true : false",
        'payload["x"] == 7',
        "x.map(i,i)",
        "a" * 513,
        "1 // ignored",
    ],
)
def test_condition_rejects_unsupported_expressions(expr):
    with pytest.raises(ValueError):
        compile_condition(expr)


@pytest.mark.parametrize(
    ("kind", "options"),
    [
        ("manual", {"timezone": "UTC"}),
        ("event", {"event_type": "trigger.fired"}),
        ("webhook", {"condition": "true"}),
        ("absence", {"cron": "* * * * *", "event_type": "task.created"}),
        ("schedule", {}),
        ("event", {"event_type": "task.updated", "condition": "bad()"}),
    ],
)
def test_invalid_spec(kind, options):
    with pytest.raises(ValueError):
        definition(kind, **options)


@pytest.mark.parametrize(
    ("catch_up", "offset", "outcome"),
    [("last", 3, "queued"), ("none", 3, "skipped"), ("all", 1, "queued")],
)
async def test_restart_catch_up(automation, catch_up, offset, outcome):
    e = automation
    item, _ = await e.create(CTX, definition("schedule", cron="* * * * *", catch_up=catch_up))
    assert await e.tick(CTX, item.id) is None
    e.clock.advance(timedelta(minutes=3, seconds=11))
    fire = await e.tick(CTX, item.id)
    assert fire.outcome == outcome
    assert fire.dedupe_key == "slot:" + (NOW + timedelta(minutes=offset)).isoformat()
    if catch_up == "all":
        await asyncio.gather(*(e.tick(CTX, item.id) for _ in range(4)))
        assert len(await e.store.history(CTX, item.id)) == 3
    assert await e.tick(CTX, item.id) is None
    assert (await e.fetch(CTX, item.id)).next_fire_at == NOW + timedelta(minutes=4)


async def test_absence_observes_half_open_windows(automation):
    e = automation
    item, _ = await e.create(
        CTX,
        definition(
            "absence",
            cron="* * * * *",
            event_type="task.updated",
            condition='status=="failed"',
            window_seconds=60,
        ),
    )
    e.clock.advance(timedelta(minutes=1))
    # Exactly on the edge counts toward the following window.
    await e.store.events.append(CTX, EventDraft(OWNER, ACTOR, "task.updated", event().payload))
    assert (await e.tick(CTX, item.id)).outcome == "queued"
    e.clock.advance(timedelta(minutes=1))
    assert (await e.tick(CTX, item.id)).outcome == "skipped"
    e.clock.advance(timedelta(minutes=1))
    assert (await e.tick(CTX, item.id)).outcome == "queued"
    assert (await e.fetch(CTX, item.id)).fire_count == 2


async def test_event_replay_owner_and_recursion(automation):
    e = automation
    item, _ = await e.create(
        CTX,
        definition(
            "event", event_type="task.updated", condition='status == "failed" and bot == $self'
        ),
    )
    await e.on_event(OTHER, event())
    await e.on_event(CTX, event(status="done"))
    assert not await e.store.history(CTX, item.id)
    await asyncio.gather(*(e.on_event(CTX, event()) for _ in range(3)))
    [fire] = await e.store.history(CTX, item.id)
    assert fire.dedupe_key == "event:1"
    assert (await e.store.input_for(CTX, fire.task_id))["payload"]["status"] == "failed"
    await e.on_event(CTX, event(task=fire.task_id, index=2))
    await e.on_event(CTX, event(task=fire.task_id, index=2))
    assert (await e.fetch(CTX, item.id)).failure_streak == 1
    [settled] = await e.store.history(CTX, item.id)
    assert settled.outcome == "failed"


async def test_disables_after_five_failures_and_generation_fence(automation):
    e = automation
    key = (await e.create(CTX, definition()))[0].id
    early = await e.fire(CTX, key, e.ids())
    for status in ("failed", "done", *["failed"] * 5):
        f = await e.fire(CTX, key, e.ids())
        await e.on_event(CTX, event(task=f.task_id, status=status))
    disabled = await e.fetch(CTX, key)
    assert not disabled.enabled and disabled.failure_streak == 5
    assert len(await e.store.events.list(CTX, types={"trigger.disabled"})) == 1
    with pytest.raises(TriggerConflict):
        await e.fire(CTX, key, e.ids())
    await e.change(CTX, key, TriggerChanges(version=disabled.version, enabled=True))
    await e.on_event(CTX, event(task=early.task_id))
    assert (await e.fetch(CTX, key)).failure_streak == 0


async def test_webhook_limit_is_per_trigger_and_rolls_off(automation):
    e = automation
    item, secret = await e.create(CTX, definition("webhook"))
    assert secret not in repr(item) and secret not in redact_text("log /v1/hooks/path/" + secret)
    with pytest.raises(TriggerMissing):
        await e.webhook(CTX, item.id, "invalid", {}, "1")
    for _ in range(60):
        await e.webhook(CTX, item.id, secret, {"text": "private"}, "1")
    with pytest.raises(HookLimited):
        await e.webhook(CTX, item.id, secret, {}, "2")
    assert len(await e.store.history(CTX, item.id)) == 1
    e.clock.advance(timedelta(minutes=1))
    assert (await e.webhook(CTX, item.id, secret, {}, "2")).task_id


@pytest.mark.parametrize("overrides", [{"automation.paused": True}, {"budget.daily_cents": 0}])
async def test_workspace_limits_skip_background_receipts_but_manual_fire_still_works(
    automation, overrides
):
    e = automation
    workspaces = FakeWorkspaceStore({(CTX.user_id, BOT)}, events=e.store.events)
    e.workspaces = workspaces
    research, learning, daily = (
        Workspace(
            e.ids(),
            key,
            f"user:{CTX.user_id}/domain:{key}",
            key,
            key,
            i,
            False,
            {},
            1,
            (WorkspaceBot(BOT, i == 0),) if i < 2 else (),
        )
        for i, key in enumerate(("research", "learning", "daily"))
    )
    learning = replace(learning, settings=overrides)
    await workspaces.ensure(CTX, (research, learning, daily), NOW)
    schedule, _ = await e.create(CTX, definition("schedule", cron="* * * * *"))
    absence, _ = await e.create(
        CTX, definition("absence", cron="* * * * *", event_type="task.updated", window_seconds=60)
    )
    watch, _ = await e.create(CTX, definition("event", event_type="task.updated"))
    hook, secret = await e.create(CTX, definition("webhook"))
    await e.on_event(CTX, event())
    receipt = await e.webhook(CTX, hook.id, secret, {"private": "not stored"}, "delivery")
    e.clock.advance(timedelta(minutes=1))
    await e.tick(CTX, schedule.id)
    await e.tick(CTX, absence.id)
    for item in (schedule, absence, watch, hook):
        [fire] = await e.store.history(CTX, item.id)
        assert fire.outcome == "skipped" and fire.task_id is None
        state = await e.fetch(CTX, item.id)
        assert state.failure_streak == 0 and state.fire_count == 0 and state.enabled
    assert (await e.fetch(CTX, schedule.id)).next_fire_at == NOW + timedelta(minutes=2)
    assert (await e.fire(CTX, schedule.id, e.ids())).outcome == "queued"

    await workspaces.update(CTX, replace(learning, settings={}), e.clock.now())
    # Resuming doesn't requeue already skipped webhook deliveries or event matches.
    assert await e.webhook(CTX, hook.id, secret, {}, "delivery") == receipt
    await e.on_event(CTX, event())
    assert len(await e.store.history(CTX, watch.id)) == 1
    assert (await e.webhook(CTX, hook.id, secret, {}, "after-resume")).task_id
    await e.on_event(CTX, event(index=2))
    assert any(f.task_id for f in await e.store.history(CTX, watch.id))
    e.clock.advance(timedelta(minutes=1))
    assert (await e.tick(CTX, schedule.id)).task_id
