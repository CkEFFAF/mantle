import asyncio
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from device_sync_support import seed_dispatches
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_device_access_store import ALICE, BOB, LAPTOP, NOW, RUN_ID, _running
from test_device_access_store import access_db as access_db
from test_device_store import registry_db as registry_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.sync import PostgresDeviceSync
from mantle.substrate.sync_fakes import InMemoryDeviceSync
from mantle.substrate.sync_protocol import DeviceSync, Dispatch, Report

STEP = Dispatch(UUID(int=718), RUN_ID, LAPTOP, 1, 0)
PROGRESS = Report(1, STEP.id, RUN_ID, 1, "run.progress", {"percent": 0})
DONE = Report(2, STEP.id, RUN_ID, 1, "run.result", {"exit_code": 0, "timed_out": False})


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def sync_db(request: pytest.FixtureRequest) -> Database | None:
    return request.getfixturevalue("access_db") if request.param == "postgres" else None


@pytest.fixture
async def sync_results(sync_db: Database | None) -> DeviceSync:
    if sync_db:
        tasks = await _running(PostgresDeviceAccessStore(sync_db))
        assert tasks
        run = await tasks.claim_run(ALICE, RUN_ID, NOW, device_id=LAPTOP)
        assert run and run.lease_epoch == 1
        await tasks.checkpoint(
            ALICE, RUN_ID, {"in_flight": True, "next_step": 0}, None, fence=(run, NOW)
        )
        return PostgresDeviceSync(sync_db, FakeClock(NOW))
    return InMemoryDeviceSync(
        lambda ctx, dev: ctx == ALICE and dev == LAPTOP,
        lambda ctx, d, t: (
            ctx == ALICE
            and (d.run_id, d.epoch, d.step) == (RUN_ID, 1, 0)
            and t < NOW + timedelta(seconds=30)
        ),
    )


async def test_receipts_are_bound_to_device_run_epoch_and_sequence(sync_results: DeviceSync):
    s = sync_results
    assert not await s.arm(BOB, STEP, NOW)
    assert not await s.arm(ALICE, replace(STEP, epoch=7), NOW)
    armed = await s.arm(ALICE, STEP, NOW)
    assert armed
    assert not await s.arm(ALICE, replace(STEP, id=UUID(int=512)), NOW)
    assert await s.receive(BOB, LAPTOP, [DONE], NOW) == ["rejected"]
    assert await s.receive(ALICE, UUID(int=999), [DONE], NOW) == ["rejected"]
    assert await s.receive(ALICE, LAPTOP, [replace(DONE, epoch=2)], NOW) == ["rejected"]
    first = await s.receive(ALICE, LAPTOP, [PROGRESS, DONE], NOW)
    assert first == ["applied", "applied"]
    assert await s.receive(ALICE, LAPTOP, [PROGRESS, DONE], NOW) == ["duplicate", "duplicate"]
    assert await s.receive(ALICE, LAPTOP, [replace(DONE, seq=3)], NOW) == ["rejected"]
    assert await s.receive(
        ALICE, LAPTOP, [replace(DONE, payload={"exit_code": 2, "timed_out": False})], NOW
    ) == ["rejected"]
    assert await s.outcome(ALICE, STEP, NOW) == DONE.payload
    assert await s.outcome(ALICE, STEP, NOW + timedelta(days=1)) is None
    assert await s.outcome(BOB, STEP, NOW) is None


async def test_fenced_result_needs_owner_review_and_never_advances_the_cursor(
    sync_results: DeviceSync,
):
    s = sync_results
    armed = await s.arm(ALICE, STEP, NOW)
    assert armed
    late = NOW + timedelta(days=1)
    observed = await s.receive(ALICE, LAPTOP, [DONE], late)
    assert observed == ["fenced"]
    assert not await s.outcome(ALICE, STEP, NOW)
    assert await s.receive(ALICE, LAPTOP, [DONE], late) == ["duplicate"]
    assert not await s.late(BOB, RUN_ID)
    (row,) = await s.late(ALICE, RUN_ID)
    assert row.dispatch == STEP and row.adopted_at is None
    denied = await s.adopt(BOB, RUN_ID, STEP.id, late)
    accepted = await s.adopt(ALICE, RUN_ID, STEP.id, late)
    duplicate = await s.adopt(ALICE, RUN_ID, STEP.id, late)
    assert not denied and accepted and not duplicate
    (reviewed,) = await s.late(ALICE, RUN_ID)
    assert reviewed.adopted_at == late and not await s.outcome(ALICE, STEP, NOW)


@pytest.mark.integration
async def test_bridge_recovers_a_job_result_from_a_reconnected_device_without_reissuing(
    access_db: Database,
):
    from mantle.fabric.links import DeviceUnavailable
    from mantle.gateway.device_work import LinkBridge

    clock = FakeClock(NOW)
    tasks = await _running(PostgresDeviceAccessStore(access_db))
    run = await tasks.claim_run(ALICE, RUN_ID, NOW, device_id=LAPTOP)
    await tasks.checkpoint(
        ALICE, RUN_ID, {"in_flight": True, "next_step": 0}, None, fence=(run, NOW)
    )
    store = PostgresDeviceSync(access_db, clock)

    class Reconnecting:
        sent = 0

        def online(self, owner, device):
            return frozenset({"invoke.v1", "jobs.v1", "outbox"})

        async def invoke(self, owner, device, op, args, **kwargs):
            assert bridge.receiving(RUN_ID, run.lease_epoch)
            self.sent += 1
            assert args["dispatch_id"] == str(KEY) and kwargs["lease_epoch"] == run.lease_epoch
            receipts = await store.receive(ALICE, LAPTOP, [DONE], NOW)
            assert receipts == ["applied"]
            raise DeviceUnavailable("Transport lost")

    KEY = STEP.id
    links = Reconnecting()
    bridge = LinkBridge(lambda: links, access_db, clock, dispatch_ids=lambda: KEY)
    result = await bridge.invoke(
        ALICE, LAPTOP, "compute.job", {}, run_id=RUN_ID, lease_epoch=run.lease_epoch, timeout_s=5
    )
    assert not bridge.receiving(RUN_ID, run.lease_epoch)
    assert result.ok and result.data == DONE.payload and links.sent == 1


async def test_progress_cannot_repeat_regress_or_replace_a_terminal_receipt(
    sync_results: DeviceSync,
):
    s = sync_results
    assert await s.arm(ALICE, STEP, NOW)
    first = replace(PROGRESS, payload={"percent": 35})
    decisions = await s.receive(
        ALICE,
        LAPTOP,
        [
            first,
            replace(first, seq=2),
            replace(PROGRESS, seq=3),
            replace(DONE, seq=4),
            replace(PROGRESS, seq=5, payload={"percent": 90}),
        ],
        NOW,
    )
    assert decisions == ["applied", "rejected", "rejected", "applied", "rejected"]


@pytest.mark.integration
@pytest.mark.parametrize("advanced", [True, False])
async def test_ack_before_supervisor_loss_preserves_uncheckpointed_result(
    access_db: Database, advanced: bool
):
    tasks = await _running(PostgresDeviceAccessStore(access_db))
    run = await tasks.claim_run(ALICE, RUN_ID, NOW, device_id=LAPTOP)
    await tasks.checkpoint(
        ALICE,
        RUN_ID,
        {"in_flight": True, "next_step": 0},
        {"total": 1, "completed": 0},
        fence=(run, NOW),
    )
    clock = FakeClock(NOW)
    store = PostgresDeviceSync(access_db, clock)
    assert await store.arm(ALICE, STEP, NOW)
    first = replace(PROGRESS, payload={"percent": 41})
    assert await store.receive(ALICE, LAPTOP, [first, DONE], NOW) == ["applied", "applied"]
    task = await tasks.get(ALICE, run.task_id)
    assert task.progress == {"total": 1, "completed": 0, "step_percent": 41}
    assert not await store.late(ALICE, RUN_ID)
    assert not await store.adopt(ALICE, RUN_ID, STEP.id, NOW)
    if advanced:
        await tasks.checkpoint(ALICE, RUN_ID, {"next_step": 1}, None, fence=(run, NOW))
    clock.advance(timedelta(days=1))
    assert await store.receive(ALICE, LAPTOP, [DONE], clock.now()) == ["duplicate"]
    assert not await store.outcome(ALICE, STEP, clock.now())
    late = await store.late(ALICE, RUN_ID)
    assert len(late) == (0 if advanced else 1)
    assert await store.adopt(ALICE, RUN_ID, STEP.id, clock.now()) is (not advanced)


@pytest.mark.integration
async def test_late_result_http_requires_owner_and_csrf(
    migrated_database: DatabaseUrls, access_db: Database, tmp_path: Path
) -> None:
    origin = "https://network.example.test"
    secrets = tmp_path / "keys"
    init_secrets(secrets)
    init_device_ca(secrets, SystemClock())
    tasks = await _running(PostgresDeviceAccessStore(access_db))
    run = await tasks.claim_run(ALICE, RUN_ID, NOW, device_id=LAPTOP)
    await tasks.checkpoint(
        ALICE, RUN_ID, {"in_flight": True, "next_step": 0}, None, fence=(run, NOW)
    )
    store = PostgresDeviceSync(access_db, FakeClock(NOW))
    assert await store.arm(ALICE, STEP, NOW)
    assert await store.receive(ALICE, LAPTOP, [DONE], NOW + timedelta(days=1)) == ["fenced"]
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m6"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.207", 12345))
    password = "synthetic fourteen green mountains"
    url = f"/v1/runs/{RUN_ID}/late-results"
    adopt = f"{url}/{STEP.id}/adopt"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as other,
        asyncio.timeout(30),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)

        async def login(client: AsyncClient, ctx: TenantContext) -> dict[str, str]:
            user = await auth.user_by_id(ctx.user_id)
            assert user
            digest = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.update_user(user.id, {"password_hash": digest})
            logged = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": password}
            )
            headers = {CSRF_HEADER: logged.json()["csrf_token"]}

            return headers

        assert (await owner.get(url)).status_code == 401
        alice = await login(owner, ALICE)
        bob = await login(other, BOB)
        assert (await other.get(url)).status_code == 404
        assert (await other.post(adopt, headers=bob)).status_code == 404
        assert (await owner.get(url)).json()[0]["adopted_at"] is None
        assert (await owner.post(adopt)).status_code == 403
        assert (await owner.post(adopt, headers=alice)).status_code == 204
        assert (await owner.get(url)).json()[0]["adopted_at"]
        assert (await owner.post(adopt, headers=alice)).status_code == 404


async def test_parallel_replay_applies_one_copy_and_rejects_wrong_dispatch(
    sync_results: DeviceSync,
):
    s = sync_results
    assert await s.arm(ALICE, STEP, NOW)
    reports = [
        replace(PROGRESS, dispatch_id=UUID(int=811)),
        replace(PROGRESS, seq=2, payload={"percent": 22}),
        replace(PROGRESS, seq=3, epoch=2),
        replace(PROGRESS, seq=4, payload={"percent": 40}),
        replace(DONE, seq=5),
    ]
    answers = await asyncio.gather(
        s.receive(ALICE, LAPTOP, reports, NOW), s.receive(ALICE, LAPTOP, reports, NOW)
    )
    assert sorted(answers) == [
        ["rejected", "applied", "rejected", "applied", "applied"],
        ["rejected", "duplicate", "rejected", "duplicate", "duplicate"],
    ]
    assert await s.outcome(ALICE, STEP, NOW) == DONE.payload
    assert await s.receive(ALICE, LAPTOP, [replace(DONE, seq=5, run_id=UUID(int=777))], NOW) == [
        "rejected"
    ]


async def test_replay_across_batches_keeps_the_latest_percent(sync_results: DeviceSync):
    s = sync_results
    assert await s.arm(ALICE, STEP, NOW)
    first = replace(PROGRESS, payload={"percent": 21})
    second = replace(PROGRESS, seq=2, payload={"percent": 57})
    assert await s.receive(ALICE, LAPTOP, [first, second], NOW) == ["applied", "applied"]
    assert await s.receive(
        ALICE,
        LAPTOP,
        [
            second,
            replace(first, seq=3),
            replace(first, seq=4, payload={"percent": 58}),
            replace(DONE, seq=5),
        ],
        NOW,
    ) == ["duplicate", "rejected", "applied", "applied"]


@pytest.mark.integration
@pytest.mark.parametrize("fault", ["event", "lease"])
async def test_batch_rollback_and_fencing_while_waiting_for_task_lock(
    access_db: Database, monkeypatch: pytest.MonkeyPatch, fault: str
):
    tasks = await _running(PostgresDeviceAccessStore(access_db))
    run = await tasks.claim_run(ALICE, RUN_ID, NOW, device_id=LAPTOP)
    await tasks.checkpoint(
        ALICE,
        RUN_ID,
        {"in_flight": True, "next_step": 0},
        {"total": 1, "completed": 0},
        fence=(run, NOW),
    )
    clock = FakeClock(NOW)
    store = PostgresDeviceSync(access_db, clock)
    assert await store.arm(ALICE, STEP, NOW)
    rows = [PROGRESS, replace(PROGRESS, seq=2, payload={"percent": 60}), replace(DONE, seq=3)]
    if fault == "lease":
        locking = asyncio.Event()
        original = store._tasks._locked_runs

        async def signal(*args):
            locking.set()
            return await original(*args)

        monkeypatch.setattr(store._tasks, "_locked_runs", signal)
        async with access_db.tenant_transaction(ALICE) as conn:
            await conn.fetchval(
                "SELECT id FROM public.tasks WHERE id=$1 FOR NO KEY UPDATE", run.task_id
            )
            waiting = asyncio.create_task(store.receive(ALICE, LAPTOP, rows, NOW))
            await asyncio.wait_for(locking.wait(), 5)
            clock.advance(timedelta(days=1))
        assert await asyncio.wait_for(waiting, 5) == ["fenced"] * 3
        assert len(await store.late(ALICE, RUN_ID)) == 1
    else:

        async def fail(*args, **kwargs):
            raise RuntimeError("lost event")

        with monkeypatch.context() as scope:
            scope.setattr(store._events, "append", fail)
            with pytest.raises(RuntimeError, match="lost event"):
                await store.receive(ALICE, LAPTOP, rows, NOW)
    assert not await store.outcome(ALICE, STEP, NOW)
    assert (await tasks.get(ALICE, run.task_id)).progress == {"total": 1, "completed": 0}
    if fault == "event":
        assert await store.receive(ALICE, LAPTOP, rows, NOW) == ["applied"] * 3
        assert (await tasks.get(ALICE, run.task_id)).progress["step_percent"] == 60


@pytest.mark.integration
async def test_two_devices_replay_reassigned_tasks_in_opposite_order(
    access_db: Database, monkeypatch: pytest.MonkeyPatch
):
    other = UUID(int=4550)
    old = [Dispatch(UUID(int=i + 1), UUID(int=i), LAPTOP, 1, 0) for i in (110, 120)]
    # Keep both the run UUID order and the wire order opposite for the same pair of tasks.
    new = [Dispatch(UUID(int=i + 1), UUID(int=i), other, 1, 0) for i in (220, 210)]
    await seed_dispatches(access_db, [d.run_id for d in old], [d.id for d in old])
    async with access_db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            """
            INSERT INTO public.devices (
                id, owner_kind, owner_id, name, labels, projects, inventory, inventory_hash,
                excluded, public_key, cert_serial, cert_expires_at, enrolled_at,
                last_inventory_at, protocol_version, client_version
            )
            SELECT $1, owner_kind, owner_id, 'Workstation', labels, projects, inventory, inventory_hash,
                excluded, $2, 'f02', cert_expires_at, enrolled_at, last_inventory_at,
                protocol_version, client_version FROM public.devices WHERE id=$3
            """,
            other,
            b"w" * 32,
            LAPTOP,
        )
        for previous, current in zip(old, new, strict=True):
            await conn.execute(
                "UPDATE public.runs SET status='lost',ended_at=now(),lease_expires_at=NULL WHERE id=$1",
                previous.run_id,
            )
            await conn.execute(
                """
                INSERT INTO public.runs(id,owner_kind,owner_id,task_id,bot_id,attempt,status,device_id,
                    lease_epoch,lease_expires_at,checkpoint,started_at)
                SELECT $1,owner_kind,owner_id,task_id,bot_id,2,'running',$2,
                    1,now()+interval '5 minutes',checkpoint,now() FROM public.runs WHERE id=$3
                """,
                current.run_id,
                other,
                previous.run_id,
            )

    store = PostgresDeviceSync(access_db, FakeClock(NOW))
    for item in new:
        assert await store.arm(ALICE, item, NOW)

    # Devices have independent advisory locks. Align the two transactions just
    # before they try to lock both parent tasks, with both DB connections in use.
    barrier = asyncio.Barrier(2)
    original = store._tasks._locked_runs

    async def together(conn, ids):
        assert len(ids) == 2
        await barrier.wait()
        return await original(conn, ids)

    monkeypatch.setattr(store._tasks, "_locked_runs", together)

    async def replay(device, entries):
        rows = [
            replace(DONE, seq=seq, run_id=item.run_id, dispatch_id=item.id)
            for seq, item in enumerate(entries, 1)
        ]
        return await store.receive(ALICE, device, rows, NOW)

    async with asyncio.timeout(8):
        a, b = await asyncio.gather(replay(LAPTOP, old), replay(other, reversed(new)))
    assert a == ["fenced", "fenced"]
    assert b == ["applied", "applied"]
    for previous, current in zip(old, new, strict=True):
        assert await store.outcome(ALICE, previous, NOW) is None
        assert [late.dispatch for late in await store.late(ALICE, previous.run_id)] == [previous]
        assert await store.outcome(ALICE, current, NOW) == DONE.payload
        assert not await store.late(ALICE, current.run_id)
