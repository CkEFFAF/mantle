"""Device selection, approval, migration and lease recovery without live machines."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from time import perf_counter_ns
from uuid import UUID

import pytest
from pydantic import ValidationError

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent import AgentRuntime
from mantle.runtime.device_jobs import DeviceJobs
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.placement import Candidate, DeviceJob, choose
from mantle.runtime.protocol import DeviceOffline, InvokeOutcome
from mantle.runtime.supervisor import APPROVE_ONCE, DENY, Supervisor
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import ToolRegistry
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.devices_protocol import CapabilityAd
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import RunNotFound, TaskDraft

NOW = datetime(2026, 1, 1, tzinfo=UTC)
OWNER = TenantContext(UUID(int=1))
OTHER = TenantContext(UUID(int=2))
BOT, H, AWAY, RESIDENT, TASK = [UUID(int=i) for i in range(10, 15)]
BASE = {"op": "compute.job", "cwd": "/work", "steps": [["program", "private-value"]]}
STEPS = [["first"], ["second"], ["third"]]


def candidate(key, *, labels=("env:py",), features=("invoke.v1", "jobs.v1", "shell")):
    return Candidate(
        key,
        OWNER.user_id,
        True,
        frozenset(features),
        (
            CapabilityAd(
                "compute.job",
                1,
                {"containers": ["podman"], "gpus": [{"vendor": "NVIDIA", "vram_gb": 12}]},
                {"mode": "ask"},
                "ok",
                NOW,
            ),
            CapabilityAd("shell.exec", 1, {}, {"mode": "ask"}, "ok", NOW),
        ),
        labels,
    )


class Bridge:
    def __init__(self):
        self.online = {H, AWAY, RESIDENT}
        self.revoked = set()
        self.remote = set()
        self.executions = []
        self.lose = False
        self.home_returns = False
        self.fail = False

    async def candidates(self, ctx, ids):
        assert ctx == OWNER
        return tuple(
            replace(candidate(i), online=i in self.online, remote=i in self.remote)
            for i in ids
            if i not in self.revoked
        )

    async def invoke(
        self, ctx, device_id, op, args, *, run_id, lease_epoch, timeout_s, on_progress
    ):
        await on_progress(20)
        await on_progress(19)
        assert device_id in self.online and lease_epoch > 0 and ctx == OWNER
        assert args["allowed_root"] == "/work" and timeout_s > 0
        self.executions.append((device_id, args["argv"][0], lease_epoch))
        if self.lose:
            self.online.remove(device_id)
            self.lose = False
            raise DeviceOffline
        if self.home_returns:
            self.online.add(H)
        return InvokeOutcome(
            True, {"exit_code": int(self.fail), "timed_out": False, "stdout_tail": "private-output"}
        )


class World:
    def __init__(self):
        seq = count(100)

        def ids():
            return UUID(int=next(seq))

        self.clock = FakeClock(NOW)
        events = InMemoryEventLog(self.clock)
        self.bots = InMemoryBotStore(events)
        self.tasks = InMemoryTaskStore(
            events, lambda ctx, bot: (3, "active") if ctx == OWNER else None
        )
        self.service = TaskService(self.tasks, self.clock, ids)
        self.bridge = Bridge()
        self.access = InMemoryDeviceAccessStore(lambda ctx, key: ctx == OWNER, self.bots)
        model = ScriptedModel([])
        self.jobs = DeviceJobs(
            self.tasks,
            self.service,
            self.bots,
            self.bridge,
            self.bridge.candidates,
            self.access,
            ToolPermissions(
                PermissionEngine(self.bots, events, self.clock), self.access, self.clock, ids, 600
            ),
            self.clock,
            ids,
        )
        self.supervisor = Supervisor(
            clock=self.clock,
            ids=ids,
            tasks=self.tasks,
            service=self.service,
            bots=self.bots,
            access=self.access,
            device_jobs=self.jobs,
            conversations=InMemoryConversationStore(events, lambda *_: True, lambda *_: True),
            runtime=AgentRuntime(
                model=model,
                tasks=self.tasks,
                service=self.service,
                registry=ToolRegistry(),
                clock=self.clock,
            ),
            model=model,
        )

    async def start(self, **kwargs):
        draft = TaskDraft(
            TASK,
            BOT,
            "job",
            {},
            device_job=DeviceJob.model_validate({**BASE, **kwargs}).model_dump(mode="json"),
        )
        await self.tasks.create(OWNER, draft, NOW)
        assert await self.tasks.device_job(OTHER, TASK) is None
        await self.service.fill(OWNER, BOT)
        await self.supervisor.wait_idle()
        return await self.last()

    async def last(self):
        return (await self.tasks.runs(OWNER, TASK))[-1]

    async def decide(self, device, decision=APPROVE_ONCE):
        [approval] = await self.access.approvals(OWNER)
        assert approval.device_id == device and approval.review
        assert "private-value" not in str(approval)
        assert await self.supervisor.decide_approval(OWNER, approval.id, decision)
        await self.supervisor.wait_idle()
        return await self.last()


@pytest.fixture
async def world():
    w = World()
    await w.bots.create(OWNER, BotDraft(BOT, "helper", "Helper", "#112233", sample_template()), NOW)
    w.bot = await w.bots.update(
        OWNER, BOT, BotChanges(home_device=H, allowed_devices=(RESIDENT, AWAY)), 1, NOW
    )
    return w


@pytest.mark.parametrize(
    ("params", "migration", "offline"),
    [
        ({}, "stateless", AWAY),
        ({"steps": STEPS, "environment": "py"}, "checkpointable", AWAY),
        ({"data_devices": [H, RESIDENT]}, "data_bound", RESIDENT),
        ({"op": "shell.exec", "device_id": H}, "device_bound", None),
    ],
)
async def test_online_matrix_and_migration_classes(world, params, migration, offline):
    spec = DeviceJob.model_validate({**BASE, **params})
    assert spec.migration == migration
    backup = (candidate(RESIDENT, labels=("always-on", "env:py")), candidate(AWAY))

    def select(*devices):
        return choose(OWNER.user_id, world.bot, spec, devices, NOW).device_id

    assert select(*backup, candidate(H)) == H
    assert select(*backup) == offline
    assert select() is None
    assert select(replace(candidate(H), owner_id=OTHER.user_id), candidate(UUID(int=900))) is None
    assert select(replace(candidate(H), online=False)) is None
    assert select(candidate(H, features=("invoke.v1",))) is None


@pytest.mark.parametrize(
    "invalid",
    [
        {"op": "shell.exec"},
        {"steps": STEPS},
        {"cwd": "~other"},
        {"cwd": "D:folder"},
        {"cwd": "/root/../tmp"},
        {"steps": [["a\x00b"]]},
        {"image": "latest", "container": "podman"},
        {"image": "x@sha256:" + "a" * 64},
        {"device_id": H, "data_devices": [AWAY]},
        {"return_home": True},
        {"timeout_s": True},
    ],
)
def test_invalid_jobs(invalid):
    with pytest.raises(ValidationError):
        DeviceJob.model_validate({**BASE, **invalid})


async def test_capability_limits_deadline_and_resident_ties(world):
    def pick(params, *devices):
        return choose(
            OWNER.user_id, world.bot, DeviceJob.model_validate({**BASE, **params}), devices, NOW
        )

    for constraints in (
        {"environment": "other"},
        {"gpu": "amd"},
        {"vram_gb": 13},
        {"container": "docker", "image": "local@sha256:" + "a" * 64},
    ):
        assert pick(constraints, candidate(H)).reason == "offline"
    assert pick({"gpu": "nvidia", "vram_gb": 12}, candidate(H)).device_id == H
    assert pick({"deadline": NOW}, candidate(H)).reason == "deadline"
    assert pick({"device_id": TASK}, candidate(TASK)).reason == "forbidden"
    ad = candidate(H).ads[0]
    for bad in (replace(ad, policy={"mode": "deny"}), replace(ad, health="unavailable")):
        assert pick({}, replace(candidate(H), ads=(bad,))).device_id is None
    first = candidate(RESIDENT, labels=("always-on",))
    other = candidate(AWAY, labels=("always-on",))
    assert pick({}, first, replace(other, bandwidth_mbps=100)).device_id == AWAY
    assert pick({}, first, replace(other, hops=1, bandwidth_mbps=100)).device_id == RESIDENT


async def test_placement_latency(world):
    ids = [UUID(int=i) for i in range(100, 132)]
    bot = replace(world.bot, home_device=None, allowed_devices=ids)
    devices = tuple(candidate(i, labels=("always-on",)) for i in ids)
    spec = DeviceJob.model_validate({**BASE, "gpu": "nvidia", "vram_gb": 8})
    samples = []
    for _ in range(300):
        start = perf_counter_ns()
        assert choose(OWNER.user_id, bot, spec, devices, NOW).device_id == ids[0]
        samples.append((perf_counter_ns() - start) / 1e6)
    p95 = sorted(samples)[284]
    print(f"placement p95 = {p95:.3f} ms")
    assert (
        p95
        < json.loads((Path(__file__).parents[2] / "bench/budgets.json").read_text())[
            "placement_p95_ms"
        ]
    )


async def test_reconnection_reaches_an_older_device_wait_beyond_the_first_page(world):
    world.bridge.online.remove(H)
    run = await world.start(op="shell.exec", device_id=H)
    assert run.status == "waiting"
    # More recent waits for other devices and user replies all have the same timestamp.
    task = await world.tasks.get(OWNER, TASK)
    for number in range(401):
        key = UUID(int=1000 + number)
        world.tasks._tasks[key] = (
            OWNER,
            replace(
                task, id=key, has_device_job=False, waiting_on="device" if number < 201 else "user"
            ),
        )
    world.bridge.online.add(H)
    assert await world.supervisor.resume_waiting(OWNER, "device", H) == 1
    await world.supervisor.wait_idle()
    assert not world.bridge.executions
    assert (await world.decide(H)).status == "done"


async def test_pinned_waits_and_never_falls_back(world):
    world.bridge.online.remove(H)
    run = await world.start(op="shell.exec", device_id=H)
    assert run.status == "waiting" and run.device_id is None
    assert not await world.supervisor.resume_device_job(OWNER, run.id, run.lease_epoch)
    assert not world.bridge.executions
    world.bridge.online.add(H)
    assert await world.supervisor.resume_waiting(OWNER, "device", H) == 1
    await world.supervisor.wait_idle()
    assert await world.supervisor.resume_device_job(OWNER, run.id, run.lease_epoch)
    done = await world.decide(H)
    assert done.status == "done" and done.device_id == H
    assert "private-output" not in repr(done) and "private-value" not in repr(done)
    assert len(world.bridge.executions) == 1


@pytest.mark.parametrize("go_home", [True, False])
async def test_checkpoint_migration_does_not_replay_committed_steps(world, go_home):
    world.bridge.online.remove(H)
    world.bridge.home_returns = True
    # Prefer AWAY over the other configured backup.
    world.bridge.online.remove(RESIDENT)
    await world.start(steps=STEPS, environment="py", return_home=go_home)
    after_first = await world.decide(AWAY)
    destination = H if go_home else AWAY
    assert after_first.device_id == destination and after_first.checkpoint["next_step"] == 1
    world.bridge.lose = True
    lost = await world.decide(destination)
    assert lost.status == "running" and lost.checkpoint["in_flight"]
    assert not await world.access.approvals(OWNER)
    world.clock.advance(timedelta(seconds=31))
    await world.supervisor.recover(OWNER, lost.id)
    await world.supervisor.wait_idle()
    new = await world.last()
    assert new.id != lost.id and new.lease_epoch > lost.lease_epoch
    assert (await world.tasks.get_run(OWNER, lost.id)).status == "lost"
    with pytest.raises(RunNotFound):
        await world.tasks.checkpoint(OWNER, lost.id, {}, None, fence=(lost, world.clock.now()))
    [pending] = await world.access.approvals(OWNER)
    assert "unknown" in pending.review.summary
    fallback = AWAY if go_home else H
    await world.decide(fallback)
    done = await world.decide(H)
    assert done.status == "done" and done.checkpoint["next_step"] == 3
    assert [(d, x) for d, x, _ in world.bridge.executions] == [
        (AWAY, "first"),
        (destination, "second"),
        (fallback, "second"),
        (H, "third"),
    ]


async def test_offline_deadline(world):
    world.bridge.online.clear()
    run = await world.start(deadline=NOW + timedelta(seconds=5))
    world.clock.advance(timedelta(seconds=6))
    assert await world.supervisor.resume_device_job(OWNER, run.id, run.lease_epoch)
    await world.supervisor.wait_idle()
    assert (await world.last()).error_code == "placement_deadline"
    assert not world.bridge.executions


async def test_approval_denied(world):
    await world.start()
    run = await world.decide(H, DENY)
    assert run.status == "failed" and not world.bridge.executions


async def test_device_failure_is_terminal(world):
    world.bridge.fail = True
    await world.start()
    run = await world.decide(H)
    assert run.error_code == "device_step_failed" and len(world.bridge.executions) == 1


async def test_remote_gateway_with_home_link_claims_before_local_backup(world):
    world.bridge.remote.add(H)
    unattended = await world.start()
    assert unattended.status == "running" and unattended.lease_expires_at is None
    assert not await world.access.approvals(OWNER)
    world.bridge.remote.clear()
    await world.supervisor.recover(OWNER, unattended.id)
    await world.supervisor.wait_idle()
    done = await world.decide(H)
    assert done.status == "done" and len(world.bridge.executions) == 1


async def test_revoked_target_frees_a_waiting_slot(world):
    world.bridge.online.remove(H)
    waiting = await world.start(device_id=H)
    assert waiting.status == "waiting"
    world.bridge.revoked.add(H)
    assert await world.supervisor.resume_device_job(OWNER, waiting.id, waiting.lease_epoch)
    await world.supervisor.wait_idle()
    assert (await world.last()).error_code == "placement_forbidden"
    assert not world.bridge.executions


@pytest.mark.parametrize("category", ["device.exec", "job.launch"])
async def test_policy_change_cannot_be_bypassed_by_an_earlier_approval(world, category):
    await world.start(device_id=H)
    await world.bots.update(
        OWNER,
        BOT,
        BotChanges(
            permission_mode={
                "preset": "custom",
                "rules": [{"class": category, "decision": "deny", "device": str(H)}],
            }
        ),
        None,
        NOW,
    )
    failed = await world.decide(H)
    assert failed.error_code == "placement_forbidden" and not world.bridge.executions


async def test_movement_policy_rechecked_before_fallback(world):
    await world.start()
    world.bridge.lose = True
    lost = await world.decide(H)
    await world.bots.update(
        OWNER,
        BOT,
        BotChanges(
            permission_mode={
                "preset": "custom",
                "rules": [{"class": "job.move", "decision": "deny"}],
            }
        ),
        None,
        NOW,
    )
    world.clock.advance(timedelta(seconds=31))
    await world.supervisor.recover(OWNER, lost.id)
    await world.supervisor.wait_idle()
    assert (await world.tasks.get(OWNER, TASK)).waiting_on == "device"
    assert len(world.bridge.executions) == 1 and not await world.access.approvals(OWNER)


async def test_seven_experiments_resume_on_backup_after_laptop_sleeps(world, monkeypatch):
    # In addition to the database journey, exercise actual supervisor dispatch
    # with a simulated device disappearing immediately after the first response.
    invoke = world.bridge.invoke

    async def sleep_after_step(*args, **kwargs):
        result = await invoke(*args, **kwargs)
        if world.bridge.executions[-1][1] == "first":
            world.bridge.online.remove(H)
        return result

    monkeypatch.setattr(world.bridge, "invoke", sleep_after_step)
    world.bridge.online.remove(RESIDENT)
    world.clock.advance(timedelta(hours=22))
    for night in range(7):
        world.bridge.online.add(H)
        key = UUID(int=50000 + night)
        plan = DeviceJob.model_validate({**BASE, "steps": STEPS, "environment": "py"})
        draft = TaskDraft(
            key, BOT, f"Trial {night + 1}", {}, device_job=plan.model_dump(mode="json")
        )
        await world.tasks.create(OWNER, draft, world.clock.now())
        await world.service.fill(OWNER, BOT)
        await world.supervisor.wait_idle()
        for number, device in enumerate((H, AWAY, AWAY), 1):
            [pending] = await world.access.approvals(OWNER)
            assert pending.device_id == device
            decided = await world.supervisor.decide_approval(OWNER, pending.id, APPROVE_ONCE)
            assert decided
            await world.supervisor.wait_idle()
            [run] = await world.tasks.runs(OWNER, key)
            assert run.checkpoint["next_step"] == number
        assert run.status == "done"
        assert [(d, step) for d, step, _ in world.bridge.executions[-3:]] == [
            (H, "first"),
            (AWAY, "second"),
            (AWAY, "third"),
        ]
        world.clock.advance(timedelta(days=1))
    assert len(world.bridge.executions) == 21
