"""M5 exit journey with simulated devices and real database transactions."""

from dataclasses import replace
from datetime import timedelta

import pytest
from test_channels import clean_channels as clean_channels
from test_inbox import cleanup as cleanup
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db
from test_trigger_store import account as account
from test_trigger_store import definition, pg_world

from mantle.context.wake import WakeBuilder
from mantle.core.settings import Settings
from mantle.runtime.placement import Candidate, DeviceJob, choose
from mantle.runtime.tasks import TaskService
from mantle.substrate.channels import PostgresChannelStore
from mantle.substrate.channels_protocol import Schedule, Summary
from mantle.substrate.devices_protocol import CapabilityAd
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.inbox_protocol import Preferences, QuietHours
from mantle.substrate.tasks_protocol import Transition
from mantle.worker import channel_worker, inbox_worker


@pytest.mark.integration
async def test_seven_nights_with_sleeping_laptop_and_morning_questions(
    task_db, account, cleanup, clean_channels
):
    task_db.inbox_enabled = True
    task_db.channels_enabled = True
    world, engine = pg_world(task_db)
    now = world.clock.now
    evening = now().replace(hour=21, minute=0, second=0, microsecond=0)
    if evening < now():
        evening += timedelta(days=1)
    world.clock.advance(evening - now())
    bot = await world.bot(ALICE, "night-lab")
    trigger, _ = await engine.create(
        ALICE, definition(bot, "schedule", cron="0 22 * * *", timezone="UTC")
    )
    service = TaskService(world.tasks, world.clock, world.id)
    channels = PostgresChannelStore(task_db, world.events)
    inbox = PostgresInboxStore(task_db, world.events)
    await inbox.save(ALICE, Preferences(version=0, quiet_hours=QuietHours(enabled=True)))
    await channels.activity(
        ALICE, now(), world.id(), settings=Schedule(zone="UTC", hour=8, away_hours=6)
    )
    notifications = inbox_worker(task_db, world.clock)
    mornings = channel_worker(task_db, world.clock, Settings())
    laptop, server = world.id(), world.id()
    plan = DeviceJob.model_validate(
        {
            "op": "compute.job",
            "cwd": "/work",
            "steps": [["train"], ["evaluate"]],
            "environment": "py",
        }
    )
    policy = replace(await world.bots.get(ALICE, bot), home_device=laptop, allowed_devices=[server])

    async def drain():
        for _ in range(20):
            if not await notifications.run_once():
                return
        pytest.fail("inbox failed to clear")

    for night in range(7):
        world.clock.advance(evening + timedelta(days=night, hours=1) - now())
        fired = await engine.tick(ALICE, trigger.id)
        assert fired and fired.task_id and not await engine.tick(ALICE, trigger.id)
        (active,) = await service.fill(ALICE, bot)
        task = await world.tasks.get(ALICE, fired.task_id)
        lease = await world.tasks.claim_run(ALICE, active.id, now())
        facts = await world.tasks.wake_facts(ALICE, lease, now())
        packet = WakeBuilder().build(task, lease, facts, ())
        if night:
            assert packet.continuation == f"Next trial {night + 1}"
        async with engine.store.unit(ALICE) as work:
            await world.tasks.save_wake(ALICE, lease, packet, now(), work=work)
        capability = CapabilityAd("compute.job", 1, {}, {"mode": "ask"}, "ok", now())
        home = Candidate(
            laptop,
            ALICE.user_id,
            True,
            frozenset({"invoke.v1", "jobs.v1"}),
            (capability,),
            ("env:py",),
        )
        backup = replace(home, id=server)
        assert choose(ALICE.user_id, policy, plan, (home, backup), now()).device_id == laptop
        await world.tasks.checkpoint(ALICE, lease.id, {"next_step": 1}, None)
        handoff = choose(
            ALICE.user_id,
            policy,
            plan,
            (replace(home, online=False), backup),
            now(),
            previous=laptop,
            at_checkpoint=True,
        )
        assert handoff.device_id == server
        assert (await world.tasks.get_run(ALICE, lease.id)).checkpoint["next_step"] == 1
        await world.tasks.transition(
            ALICE,
            task.id,
            Transition("waiting", "user", "Compare results"),
            None,
            now(),
            lease=lease,
        )
        await drain()
        later, _ = await inbox.page(ALICE, "later", now())
        assert any(n.source.task_id == task.id and n.kind == "task.waiting" for n in later)
        world.clock.advance(timedelta(hours=10))
        processed = await mornings.run_once()
        assert processed >= 1
        await channels.activity(ALICE, now(), world.id())
        entries, _ = await inbox.page(ALICE, "digest", now())
        digests = [n for n in entries if n.kind == "digest.ready"]
        assert len(digests) == night + 1
        summary = Summary.model_validate_json(digests[0].body)
        assert summary.questions == 1 and summary.completed == int(night > 0)
        assert not (await inbox.page(BOB, "digest", now()))[0]
        await world.tasks.transition(ALICE, task.id, Transition("running"), None, now())
        resumed = await world.tasks.claim_run(ALICE, lease.id, now())
        assert resumed.lease_epoch > lease.lease_epoch
        await world.tasks.transition(
            ALICE,
            task.id,
            Transition("done", summary=f"Next trial {night + 2}"),
            None,
            now(),
            lease=resumed,
        )
        await drain()
    entries, _ = await inbox.page(ALICE, "digest", now())
    assert len({n.id for n in entries if n.kind == "digest.ready"}) == 7


@pytest.fixture
def device_cleanup(migrated_database, account, task_db):
    import psycopg
    from conftest import psycopg_url

    yield
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("DELETE FROM admin.jobs WHERE owner_id=%s", (ALICE.user_id,))
        conn.execute("DELETE FROM public.approvals WHERE owner_id=%s", (ALICE.user_id,))
        conn.execute("DELETE FROM public.device_folder_grants WHERE owner_id=%s", (ALICE.user_id,))


@pytest.mark.integration
async def test_trigger_to_device_approval_and_resume_for_a_week(
    task_db, account, cleanup, clean_channels, device_cleanup, monkeypatch
):
    from mantle.runtime.agent import AgentRuntime
    from mantle.runtime.device_jobs import DeviceJobs
    from mantle.runtime.fakes import ScriptedModel
    from mantle.runtime.permissions import PermissionEngine
    from mantle.runtime.protocol import InvokeOutcome
    from mantle.runtime.supervisor import APPROVE_ONCE, Supervisor
    from mantle.runtime.tool_permissions import ToolPermissions
    from mantle.runtime.tools import ToolRegistry
    from mantle.substrate.bots_protocol import BotChanges
    from mantle.substrate.conversations import PostgresConversationStore
    from mantle.substrate.device_access import PostgresDeviceAccessStore

    task_db.inbox_enabled = task_db.channels_enabled = True
    world, engine = pg_world(task_db)
    now = world.clock.now
    evening = now().replace(hour=21, minute=0, second=0, microsecond=0)
    if evening < now():
        evening += timedelta(days=1)
    world.clock.advance(evening - now())
    laptop, server = world.id(), world.id()
    async with task_db.tenant_transaction(ALICE) as conn:
        for number, device in enumerate((laptop, server), 1):
            await conn.execute(
                """
                INSERT INTO public.devices (
                id, owner_kind, owner_id, name, labels, projects, inventory, inventory_hash,
                excluded, public_key, cert_serial, cert_expires_at, enrolled_at,
                last_inventory_at, protocol_version, client_version
                ) VALUES ($1,'user',$2,$3,'{}','{}','{}',$4,'{}',$5,$6,$7,$8,$8,4,'0.1.0')""",
                device,
                ALICE.user_id,
                f"Machine {number}",
                b"h" * 32,
                bytes([number]) * 32,
                f"b5{number}",
                now() + timedelta(days=30),
                now(),
            )
    bot = await world.bot(ALICE, "scheduled-devices")
    await world.bots.update(
        ALICE, bot, BotChanges(home_device=laptop, allowed_devices=(server,)), 1, now()
    )
    trigger, _ = await engine.create(
        ALICE, definition(bot, "schedule", cron="0 22 * * *", timezone="UTC")
    )
    # The test operator supplies a fixed device plan to the trigger-created task.
    # No command is accepted from a webhook or the imported workflow.
    create = world.tasks.create
    plan = DeviceJob.model_validate(
        {
            "op": "compute.job",
            "cwd": "/work",
            "steps": [["train"], ["evaluate"]],
            "environment": "py",
        }
    )

    async def enqueue(ctx, draft, stamp, *, work):
        assert draft.trigger_id == trigger.id
        return await create(
            ctx, replace(draft, device_job=plan.model_dump(mode="json")), stamp, work=work
        )

    monkeypatch.setattr(world.tasks, "create", enqueue)

    class SimulatedDevices:
        def __init__(self):
            self.asleep = False
            self.calls = []

        async def candidates(self, ctx, ids):
            ad = CapabilityAd("compute.job", 1, {}, {"mode": "ask"}, "ok", now())
            return tuple(
                Candidate(
                    key,
                    ctx.user_id,
                    key == server or not self.asleep,
                    frozenset({"invoke.v1", "jobs.v1"}),
                    (ad,),
                    ("env:py",),
                )
                for key in ids
            )

        async def invoke(
            self, ctx, device_id, op, args, *, run_id, lease_epoch, timeout_s, on_progress
        ):
            assert ctx == ALICE and op == "compute.job"
            self.calls.append((run_id, device_id, args["argv"][0]))
            if device_id == laptop:
                self.asleep = True
            return InvokeOutcome(True, {"exit_code": 0, "timed_out": False})

    bridge = SimulatedDevices()
    service = TaskService(world.tasks, world.clock, world.id)
    access = PostgresDeviceAccessStore(task_db, world.clock)
    permission = ToolPermissions(
        PermissionEngine(world.bots, world.events, world.clock),
        access,
        world.clock,
        world.id,
        86400,
    )
    devices = DeviceJobs(
        world.tasks,
        service,
        world.bots,
        bridge,
        bridge.candidates,
        access,
        permission,
        world.clock,
        world.id,
    )
    model = ScriptedModel([])
    previous = {}

    async def wake(ctx, bot, task, run):
        facts = await world.tasks.wake_facts(ctx, run, now())
        if run.id not in previous:
            previous[run.id] = facts.previous.id if facts.previous else None
        return WakeBuilder().build(task, run, facts, ())

    supervisor = Supervisor(
        clock=world.clock,
        ids=world.id,
        tasks=world.tasks,
        service=service,
        bots=world.bots,
        access=access,
        device_jobs=devices,
        conversations=PostgresConversationStore(task_db, world.events),
        runtime=AgentRuntime(
            model=model,
            tasks=world.tasks,
            service=service,
            registry=ToolRegistry(),
            clock=world.clock,
        ),
        model=model,
        transaction=task_db.unit_of_work,
        wake=wake,
    )
    inbox = PostgresInboxStore(task_db, world.events)
    await inbox.save(ALICE, Preferences(version=0, quiet_hours=QuietHours(enabled=True)))
    channels = PostgresChannelStore(task_db, world.events)
    await channels.activity(
        ALICE, now(), world.id(), settings=Schedule(zone="UTC", hour=8, away_hours=6)
    )
    notifications = inbox_worker(task_db, world.clock)
    mornings = channel_worker(task_db, world.clock, Settings())

    async def drain():
        for _ in range(20):
            if not await notifications.run_once():
                return
        pytest.fail("inbox failed to clear")

    last = None
    for night in range(7):
        bridge.asleep = False
        world.clock.advance(evening + timedelta(days=night, hours=1) - now())
        fired = await engine.tick(ALICE, trigger.id)
        (active,) = await service.fill(ALICE, bot)
        await supervisor.wait_idle()
        assert active.task_id == fired.task_id and previous[active.id] == last
        [first] = await access.approvals(ALICE)
        assert first.device_id == laptop and first.task_id == fired.task_id
        allowed = await supervisor.decide_approval(ALICE, first.id, APPROVE_ONCE)
        assert allowed
        await supervisor.wait_idle()
        [second] = await access.approvals(ALICE)
        assert second.device_id == server and second.task_id == fired.task_id
        waiting = await world.tasks.get_run(ALICE, active.id)
        assert waiting.checkpoint["next_step"] == 1 and waiting.status == "waiting"
        await drain()
        later, _ = await inbox.page(ALICE, "later", now())
        assert any(n.source.approval_id == second.id for n in later)
        world.clock.advance(timedelta(hours=10))
        processed = await mornings.run_once()
        assert processed >= 1
        rows, _ = await inbox.page(ALICE, "digest", now())
        reports = [n for n in rows if n.kind == "digest.ready"]
        assert (
            len(reports) == night + 1
            and Summary.model_validate_json(reports[0].body).questions == 1
        )
        allowed = await supervisor.decide_approval(ALICE, second.id, APPROVE_ONCE)
        assert allowed
        await supervisor.wait_idle()
        await drain()
        done = await world.tasks.get_run(ALICE, active.id)
        assert done.status == "done" and done.lease_epoch > waiting.lease_epoch
        assert done.checkpoint["next_step"] == 2 and done.device_id == server
        assert bridge.calls[-2:] == [(active.id, laptop, "train"), (active.id, server, "evaluate")]
        last = done.id
    assert len(bridge.calls) == 14
