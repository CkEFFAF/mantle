"""Trigger transactions, tenant boundaries, cursor recovery and indexed timer scans."""

import asyncio
from datetime import timedelta
from time import perf_counter

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_inbox import cleanup as cleanup
from test_task_store import ALICE, BOB, World
from test_task_store import task_db as task_db
from test_task_store import world as world

from mantle.automation.models import TriggerChanges, TriggerDefinition, TriggerSpec, TriggerTemplate
from mantle.automation.service import TriggerEngine
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.runtime.tasks import TaskService
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.protocol import Owner
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import Transition
from mantle.substrate.trigger_work import leader
from mantle.substrate.triggers import PostgresTriggerStore
from mantle.substrate.triggers_fakes import InMemoryTriggerStore
from mantle.substrate.triggers_protocol import TriggerConflict, TriggerMissing
from mantle.worker import inbox_worker, trigger_batch


@pytest.fixture(autouse=True)
def account(request):
    if not request.node.get_closest_marker("integration"):
        yield
        return
    dsn = psycopg_url(request.getfixturevalue("migrated_database").admin)
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO auth.users(id,username,email,password_hash,status,created_at) "
            "VALUES (%s,'trigger_owner','trigger_owner@example.test','fixture','active',CURRENT_TIMESTAMP),"
            "(%s,'trigger_peer','trigger_peer@example.test','fixture','active',CURRENT_TIMESTAMP)",
            (ALICE.user_id, BOB.user_id),
        )
    try:
        yield
    finally:
        with psycopg.connect(dsn) as conn:
            conn.execute("DELETE FROM auth.users WHERE id IN (%s,%s)", (ALICE.user_id, BOB.user_id))


def definition(bot, kind="manual", **spec):
    return TriggerDefinition(
        bot_id=bot,
        name="Upcoming",
        kind=kind,
        spec=TriggerSpec(**spec),
        task_template=TriggerTemplate(title="Follow up", priority=1),
    )


@pytest.fixture
def automation(world: World, request: pytest.FixtureRequest):
    if isinstance(world.events, InMemoryEventLog):
        store = InMemoryTriggerStore(world.events)
    else:
        store = PostgresTriggerStore(request.getfixturevalue("task_db"), world.events)
    return TriggerEngine(store, world.tasks, world.bots, world.clock, world.id)


async def test_definition_and_receipt_isolation(world, automation):
    bot = await world.bot(ALICE, "runner")
    engine = automation
    store = engine.store
    with pytest.raises(TriggerMissing):
        await engine.create(BOB, definition(bot))
    trigger, _ = await engine.create(ALICE, definition(bot))
    assert await store.get(BOB, trigger.id) is None
    assert not await store.list_triggers(BOB, bot=bot)
    assert await store.list_triggers(ALICE, bot=bot) == [trigger]
    with pytest.raises(TriggerMissing):
        await engine.change(BOB, trigger.id, TriggerChanges(version=1, enabled=False))
    with pytest.raises(TriggerConflict):
        await engine.change(ALICE, trigger.id, TriggerChanges(version=2, enabled=False))
    key = world.id()
    first, second = await asyncio.gather(*(engine.fire(ALICE, trigger.id, key) for _ in range(2)))
    assert first == second and first.task_id
    task = await world.tasks.get(ALICE, first.task_id)
    assert task.trigger_id == trigger.id and task.untrusted_handoff
    assert await store.history(ALICE, trigger.id) == [first]
    assert await store.input_for(ALICE, task.id) == {"source": "manual"}
    assert not await store.history(BOB, trigger.id)
    assert not await store.input_for(BOB, task.id)
    assert not await store.receipt(BOB, task.id)
    async with store.unit(BOB) as unit:
        assert not await store.previous(BOB, trigger.id, first.dedupe_key, unit)
        assert not await store.window_ready(
            BOB, trigger.id, world.clock.now(), world.clock.now(), unit
        )
        assert not await store.complete(BOB, first, unit)
        with pytest.raises(TriggerMissing):
            await store.save(BOB, trigger, unit)
    async with store.unit(ALICE) as unit:
        [created] = await store.window(
            ALICE,
            "task.created",
            world.clock.now() - timedelta(minutes=1),
            world.clock.now() + timedelta(minutes=1),
            0,
            unit,
        )
        assert created.payload["task_id"] == str(task.id)
    service = TaskService(world.tasks, world.clock, world.id)
    run = await service.start_next(ALICE, bot)
    assert run.task_id == task.id and f"task:{task.id}" in run.tainted_by
    await service.move(ALICE, task.id, Transition("done"), lease=run)
    for event in await world.events.list(ALICE, types={"task.updated"}):
        await engine.on_event(ALICE, event)
    assert (await store.receipt(ALICE, task.id)).outcome == "done"
    assert (await engine.fetch(ALICE, trigger.id)).last_result == "done"
    edited = await engine.change(ALICE, trigger.id, TriggerChanges(version=1, name="Another"))
    await engine.change(ALICE, trigger.id, TriggerChanges(version=edited.version), delete=True)
    assert not await store.list_triggers(ALICE)
    assert await store.receipt(ALICE, task.id)


async def test_atomic_rollback_on_publish_failure(world, automation, monkeypatch):
    bot = await world.bot(ALICE, "shipper")
    trigger, _ = await automation.create(ALICE, definition(bot))
    original = automation.store.save

    async def broken(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError("rollback")

    monkeypatch.setattr(automation.store, "save", broken)
    with pytest.raises(RuntimeError, match="rollback"):
        await automation.fire(ALICE, trigger.id, world.id())
    assert not await automation.store.history(ALICE, trigger.id)
    assert not await world.events.list(ALICE, types={"task.created", "trigger.fired"})
    assert (await automation.fetch(ALICE, trigger.id)).fire_count == 0
    assert not await TaskService(world.tasks, world.clock, world.id).start_next(ALICE, bot)


def pg_world(db):
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(db, clock)
    state = World(PostgresTaskStore(db, events), PostgresBotStore(db, events), events, clock)
    return state, TriggerEngine(
        PostgresTriggerStore(db, events), state.tasks, state.bots, clock, state.id
    )


@pytest.mark.integration
async def test_worker_restart_after_commit_before_cursor_advance(
    task_db, migrated_database: DatabaseUrls, monkeypatch
):
    db = task_db
    state, engine = pg_world(db)
    bot = await state.bot(ALICE, "observer")
    event, _ = await engine.create(
        ALICE,
        definition(
            bot, "event", event_type="task.created", condition='status == "queued" and bot == $self'
        ),
    )
    rule, _ = await engine.create(ALICE, definition(bot, "schedule", cron="* * * * *"))
    await state.task(ALICE, bot, "Source")
    locks = await Database.open(migrated_database.app, min_size=1, max_size=2)

    async def dispatch(*, timers=False):
        return await trigger_batch(locks, db, engine, timers=timers)

    try:
        async with leader(locks, 10) as held:
            assert held is not None
            before = await held.position()
            assert await dispatch() == 0
        previous = engine.on_event

        async def crash(ctx, entry, **kwargs):
            await previous(ctx, entry, **kwargs)
            if entry.owner.id == ALICE.user_id and entry.type == "task.created":
                raise RuntimeError("interrupted")

        with monkeypatch.context() as scoped:
            scoped.setattr(engine, "on_event", crash)
            with pytest.raises(RuntimeError, match="interrupted"):
                while await dispatch():
                    pass
        [original] = await engine.store.history(ALICE, event.id)
        while await dispatch():
            pass
        assert await engine.store.history(ALICE, event.id) == [original]
        async with leader(locks, 10) as held:
            assert await held.position() != before
        state.clock.advance(timedelta(minutes=1))
        async with leader(locks, 11) as held:
            assert (ALICE.user_id, rule.id) in await held.due(state.clock.now())
            assert await dispatch(timers=True) == 0
        assert await dispatch(timers=True) == 1
        assert await dispatch(timers=True) == 0
        assert (await engine.fetch(ALICE, rule.id)).fire_count == 1
    finally:
        await locks.close()


@pytest.mark.integration
async def test_timer_scan_and_fire_to_run_budget(task_db):
    state, engine = pg_world(task_db)
    bot = await state.bot(ALICE, "timer")
    now = state.clock.now()
    async with task_db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            """
          INSERT INTO public.triggers
            (id,owner_kind,owner_id,bot_id,name,kind,spec,task_template,enabled,
             next_fire_at,created_at,updated_at,armed_at)
          SELECT md5(n::text)::uuid,'user',$1,$2,'Later','schedule','{"cron":"0 6 * * *"}',
            '{"title":"Daily"}',true,$3::timestamptz + interval '1 day',$3,$3,$3
          FROM generate_series(1,10000) AS n
        """,
            ALICE.user_id,
            bot,
            now,
        )
    async with leader(task_db, 11) as held:
        # Scan both an idle calendar and the first full page of a simultaneous burst.
        for stamp, count in ((now, 0), (now + timedelta(days=1), 100)):
            samples = []
            for _ in range(20):
                start = perf_counter()
                assert len(await held.due(stamp)) == count
                samples.append(perf_counter() - start)
            assert sorted(samples)[18] < 0.100
    trigger, _ = await engine.create(ALICE, definition(bot))
    service = TaskService(state.tasks, state.clock, state.id)
    samples = []
    for _ in range(20):
        start = perf_counter()
        fire = await engine.fire(ALICE, trigger.id, state.id())
        run = await service.start_next(ALICE, bot)
        samples.append(perf_counter() - start)
        assert run.task_id == fire.task_id
        await service.move(ALICE, fire.task_id, Transition("done"), lease=run)
    assert sorted(samples)[18] < 1


@pytest.mark.integration
async def test_failed_trigger_notifies_only_the_owner(task_db, cleanup):
    task_db.inbox_enabled = True
    state, engine = pg_world(task_db)
    bot = await state.bot(ALICE, "notifier")
    trigger, _ = await engine.create(ALICE, definition(bot))
    await state.bots.update(ALICE, bot, BotChanges(status="paused"), None, state.clock.now())
    worker = inbox_worker(task_db, state.clock)
    for _ in range(4):
        assert (await engine.fire(ALICE, trigger.id, state.id())).outcome == "failed"
    assert await worker.run_once() == 0
    await engine.fire(ALICE, trigger.id, state.id())
    assert not (await engine.fetch(ALICE, trigger.id)).enabled
    assert await worker.run_once() == 1
    assert await worker.run_once() == 0
    inbox = PostgresInboxStore(task_db, state.events)
    [notice], unread = await inbox.page(ALICE, "inbox", state.clock.now())
    assert (
        unread == 1 and notice.kind == "trigger.disabled" and notice.source.trigger_id == trigger.id
    )
    assert await inbox.page(BOB, "inbox", state.clock.now()) == ([], 0)


async def test_complete_after_definition_is_deleted(world, automation):
    bot = await world.bot(ALICE, "pending")
    item, _ = await automation.create(ALICE, definition(bot))
    fire = await automation.fire(ALICE, item.id, world.id())
    await automation.change(ALICE, item.id, TriggerChanges(version=1), delete=True)
    service = TaskService(world.tasks, world.clock, world.id)
    run = await service.start_next(ALICE, bot)
    await service.move(ALICE, fire.task_id, Transition("done"), lease=run)
    for event in await world.events.list(ALICE, types={"task.updated"}):
        await automation.on_event(ALICE, event)
    assert (await automation.store.receipt(ALICE, fire.task_id)).outcome == "done"
    assert await automation.store.get(ALICE, item.id) is None


@pytest.mark.integration
async def test_absence_defers_until_pre_deadline_writer_commits(task_db):
    state, engine = pg_world(task_db)
    bot = await state.bot(ALICE, "watch")
    rule, _ = await engine.create(
        ALICE,
        definition(bot, "absence", cron="* * * * *", event_type="task.created", window_seconds=60),
    )
    async with task_db.unit_of_work(ALICE, None) as unit:
        await state.events.append(
            ALICE,
            EventDraft(
                Owner.user(ALICE.user_id),
                EventActor("system", None, "internal"),
                "task.created",
                {
                    "user_id": str(ALICE.user_id),
                    "bot_id": str(bot),
                    "task_id": str(state.id()),
                    "status": "queued",
                },
            ),
            uow=unit,
        )
        state.clock.advance(rule.next_fire_at - state.clock.now())
        assert await engine.tick(ALICE, rule.id) is None
        assert not await engine.store.history(ALICE, rule.id)
    state.clock.advance(timedelta(seconds=1))
    assert (await engine.tick(ALICE, rule.id)).outcome == "skipped"
    assert (await engine.fetch(ALICE, rule.id)).fire_count == 0


@pytest.mark.integration
async def test_inactive_owner_cannot_start_automated_work(task_db, migrated_database):
    state, engine = pg_world(task_db)
    engine.keys = task_db.action_keys
    bot = await state.bot(ALICE, "disabled")
    hook, secret = await engine.create(ALICE, definition(bot, "webhook"))
    timer, _ = await engine.create(ALICE, definition(bot, "schedule", cron="* * * * *"))
    listener, _ = await engine.create(ALICE, definition(bot, "event", event_type="task.created"))
    await state.task(ALICE, bot, "User request")
    [event] = await state.events.list(ALICE, types={"task.created"})
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("UPDATE auth.users SET status='suspended' WHERE id=%s", (ALICE.user_id,))
    with pytest.raises(TriggerMissing):
        await engine.webhook(ALICE, hook.id, secret, {}, "7")
    state.clock.advance(timedelta(minutes=1))
    assert (await engine.tick(ALICE, timer.id)).outcome == "skipped"
    await engine.on_event(ALICE, event)
    assert (await engine.fetch(ALICE, listener.id)).fire_count == 0
    assert len(await state.events.list(ALICE, types={"task.created"})) == 1


@pytest.mark.integration
@pytest.mark.parametrize("due_later", [False, True])
async def test_slow_backlog_cannot_block_another_owners_due_timer(
    task_db, migrated_database, monkeypatch, due_later
):
    state, engine = pg_world(task_db)
    delayed = await state.bot(ALICE, "delayed")
    timely = await state.bot(BOB, "timely")
    async with task_db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            """
          INSERT INTO public.triggers
            (id,owner_kind,owner_id,bot_id,name,kind,spec,task_template,enabled,
             next_fire_at,created_at,updated_at,armed_at)
          SELECT md5(n::text)::uuid,'user',$1,$2,'Backlog','schedule','{"cron":"* * * * *","catch_up":"all"}',
            '{"title":"Check"}',true,date_trunc('minute',$3::timestamptz) - interval '1 day',
            $3-interval '2 days',$3,$3-interval '2 days'
          FROM generate_series(1,120) AS n
        """,
            ALICE.user_id,
            delayed,
            state.clock.now(),
        )
    item, _ = await engine.create(BOB, definition(timely, "schedule", cron="* * * * *"))
    if not due_later:
        state.clock.advance(item.next_fire_at - state.clock.now())
    locks = await Database.open(migrated_database.app, min_size=1, max_size=1)
    stalled, release, issued = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original = engine.tick

    async def delayed_tick(ctx, key):
        if ctx == ALICE:
            stalled.set()
            await release.wait()
        result = await original(ctx, key)
        if ctx == BOB:
            issued.set()
        return result

    monkeypatch.setattr(engine, "tick", delayed_tick)
    try:
        async with leader(locks, 11) as held:
            first = await held.due(item.next_fire_at, 2)
            assert {user for user, _ in first} == {ALICE.user_id, BOB.user_id}
        batch = asyncio.create_task(trigger_batch(locks, task_db, engine, timers=True))
        try:
            await asyncio.wait_for(stalled.wait(), 2)
            if due_later:
                state.clock.advance(item.next_fire_at - state.clock.now())
            await asyncio.wait_for(issued.wait(), 1)
            assert (await engine.fetch(BOB, item.id)).fire_count == 1
            assert not batch.done()
        finally:
            release.set()
            assert await asyncio.wait_for(batch, 30) == 100 + int(due_later)
    finally:
        await locks.close()


async def test_wake_across_nights_is_scoped_fenced_and_generation_bound(world, automation):
    from mantle.context.wake import WakeBuilder
    from mantle.substrate.tasks_protocol import RunNotFound

    owner = Owner.user(ALICE.user_id)
    bot = await world.bot(ALICE, "nightly")
    trigger, _ = await automation.create(ALICE, definition(bot))
    service = TaskService(world.tasks, world.clock, world.id)
    now = world.clock.now

    async def start():
        fired = await automation.fire(ALICE, trigger.id, world.id())
        (active,) = await service.fill(ALICE, bot)
        task = await world.tasks.get(ALICE, fired.task_id)
        with pytest.raises(RunNotFound):
            await world.tasks.wake_facts(ALICE, active, now())
        claimed = await world.tasks.claim_run(ALICE, active.id, now())
        assert claimed and task and claimed.task_id == task.id
        return task, claimed

    first, run = await start()
    await world.tasks.checkpoint(ALICE, run.id, {"next_step": 4, "tool_secret": "NEVER COPY"}, None)
    await world.tasks.transition(
        ALICE,
        first.id,
        Transition("done", summary="Next: evaluate split B."),
        None,
        now(),
        lease=run,
    )
    world.clock.advance(timedelta(minutes=5))
    for scope, kind, trust in [
        (first.scope_id, "note", "untrusted"),
        (first.scope_id, "note", "untrusted"),
        (f"user:{ALICE.user_id}", "bookmark", "trusted"),
    ]:
        await world.events.append(
            ALICE,
            EventDraft(
                owner,
                EventActor("user", ALICE.user_id, "session"),
                "record.created",
                {"type": kind, "user_id": str(ALICE.user_id), "record_id": str(world.id())},
                scope_id=scope,
                trust=trust,
            ),
        )
    world.clock.advance(timedelta(hours=23))
    second, lease = await start()
    other = BOB
    with pytest.raises(RunNotFound):
        await world.tasks.wake_facts(other, lease, now())
    facts = await world.tasks.wake_facts(ALICE, lease, now())
    assert facts.previous.id == run.id and facts.changes == (("record.created:note", True, 2),)
    packet = WakeBuilder().build(second, lease, facts, ())
    assert packet.continuation == "Next: evaluate split B."
    assert "next_step=4" in packet.last_state and "NEVER COPY" not in repr(packet)

    async def save(ctx):
        async with automation.store.unit(ctx) as unit:
            return await world.tasks.save_wake(ctx, lease, packet, now(), work=unit)

    with pytest.raises(RunNotFound):
        await save(other)
    assert sorted(await asyncio.gather(save(ALICE), save(ALICE))) == [False, True]
    await world.tasks.checkpoint(ALICE, lease.id, {"turn": 2, "wake": {"forged": True}}, None)
    stored = await world.tasks.get_run(ALICE, lease.id)
    assert stored.checkpoint == {"turn": 2, "wake": packet.checkpoint(lease.lease_epoch)}
    assert "split B" not in str(stored.checkpoint)
    await world.tasks.transition(
        ALICE, second.id, Transition("waiting", "approval", "Review"), None, now(), lease=lease
    )
    world.clock.advance(timedelta(minutes=1))
    resumed = await world.tasks.transition(ALICE, second.id, Transition("running"), None, now())
    with pytest.raises(RunNotFound):
        await save(ALICE)
    claimed = await world.tasks.claim_run(ALICE, lease.id, now())
    assert claimed.lease_epoch > lease.lease_epoch
    fresh = await world.tasks.wake_facts(ALICE, claimed, now())
    assert fresh.changes == ()
    resumed_packet = WakeBuilder().build(resumed, claimed, fresh, ())
    assert resumed_packet.cause == "resumed after approval"
    async with automation.store.unit(ALICE) as unit:
        assert await world.tasks.save_wake(ALICE, claimed, resumed_packet, now(), work=unit)
    saved = await world.tasks.get_run(ALICE, claimed.id)
    assert "_wake_pending" not in saved.checkpoint
    await world.tasks.transition(
        ALICE, second.id, Transition("done", summary="do not inherit"), None, now(), lease=claimed
    )
    await automation.change(ALICE, trigger.id, TriggerChanges(version=1, name="Different job"))
    _, reset = await start()
    assert (await world.tasks.wake_facts(ALICE, reset, now())).previous is None


async def test_wake_build_budget(world, automation, request):
    import json
    from decimal import Decimal
    from pathlib import Path
    from statistics import quantiles

    from mantle.gateway.wake import PrepareWake
    from mantle.substrate.usage import PostgresUsageStore
    from mantle.substrate.usage_protocol import LimitDraft

    if isinstance(world.events, InMemoryEventLog):
        # This fixture also exercises a non-database budget with identical inputs.
        from mantle.substrate.inbox_fakes import InMemoryInboxStore
        from mantle.substrate.usage_fakes import InMemoryUsageStore

        usage = InMemoryUsageStore(world.events)
        inbox = InMemoryInboxStore(world.events)
    else:
        db = request.getfixturevalue("task_db")
        usage = PostgresUsageStore(db, world.events)
        inbox = PostgresInboxStore(db, world.events)

    async def candidates(ctx, ids):
        return ()

    bot_id = await world.bot(ALICE, "budget")
    bot = await world.bots.get(ALICE, bot_id)
    trigger, _ = await automation.create(ALICE, definition(bot_id))
    receipt = await automation.fire(ALICE, trigger.id, world.id())
    task = await world.tasks.get(ALICE, receipt.task_id)
    (run,) = await TaskService(world.tasks, world.clock, world.id).fill(ALICE, bot_id)
    lease = await world.tasks.claim_run(ALICE, run.id, world.clock.now())
    build = PrepareWake(world.tasks, usage, inbox, candidates, world.clock)
    world.clock.advance(timedelta(seconds=2))
    async with automation.store.unit(ALICE) as unit:
        for i in range(120):
            await world.events.append(
                ALICE,
                EventDraft(
                    Owner.user(ALICE.user_id),
                    EventActor("user", ALICE.user_id, "session"),
                    "record.created",
                    {"user_id": str(ALICE.user_id), "record_id": str(world.id()), "type": "note"},
                    scope_id=bot.scope_id if i % 3 else f"user:{ALICE.user_id}",
                    trust="untrusted",
                ),
                uow=unit,
            )
    limits = []
    for period in ("day", "week", "month"):
        limits.append(
            await usage.create_limit(
                ALICE,
                LimitDraft(
                    world.id(),
                    period,
                    {"bot": str(bot_id)},
                    period,
                    Decimal("10000"),
                    "tokens",
                    "pause",
                ),
                world.clock.now(),
            )
        )
    timings = []
    for _ in range(24):
        begin = perf_counter()
        packet = await build(ALICE, bot, task, lease)
        timings.append(1000 * (perf_counter() - begin))
        assert packet and "trigger" in packet.cause
        assert packet.changes_since == ("record.created:note: 80 [untrusted]",)
        assert len([s for s in packet.constraints if "tokens left" in s]) == 3
    for limit in limits:
        await usage.delete_limit(ALICE, limit.id)
    if isinstance(world.events, PostgresEventLog):
        assert "Upcoming" in packet.cause
    p95 = quantiles(timings, n=20, method="inclusive")[-1]
    print(f"wake p95 {p95:.2f} ms")
    assert p95 < json.loads(Path("bench/budgets.json").read_text())["wake_packet_p95_ms"]
