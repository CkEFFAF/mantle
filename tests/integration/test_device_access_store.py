"""Run the folder grant and approval contract against the fake and PostgreSQL stores."""

import asyncio
import secrets
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import SecretBytes

from mantle.core.clock import SystemClock
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft, BotStore
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.device_access_protocol import (
    AGENT_PERMISSION,
    AccessNotFound,
    ApprovalDraft,
    ApprovalUse,
    DeviceAccessStore,
    FolderGrant,
    Review,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import Run, TaskDraft, Transition

ALICE = TenantContext(UUID(int=4501))
BOB = TenantContext(UUID(int=4502))
LAPTOP = UUID(int=4520)
BOT = UUID(int=4530)
NOW = SystemClock().now()


@pytest.fixture
async def access_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    owners = [ALICE.user_id, BOB.user_id]
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for tenant, suffix in ((ALICE, "alice"), (BOB, "bob")):
            conn.execute(
                """
                INSERT INTO auth.users (id, username, email, password_hash, status, created_at)
                VALUES (%s, %s, %s, 'fixture-only', 'active', CURRENT_TIMESTAMP)
                """,
                (tenant.user_id, f"f01_{suffix}", f"f01-{suffix}@example.test"),
            )
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    db.action_keys = KeyRing(SecretBytes(secrets.token_bytes(32)), {})
    async with db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            """
            INSERT INTO public.devices (
                id, owner_kind, owner_id, name, labels, projects, inventory, inventory_hash,
                excluded, public_key, cert_serial, cert_expires_at, enrolled_at,
                last_inventory_at, protocol_version, client_version
            ) VALUES ($1, 'user', $2, 'Laptop', '{}', '{}', '{}', $3, '{}', $4, $5, $6, $7, $7,
                      4, '0.1.0')
            """,
            LAPTOP,
            ALICE.user_id,
            b"h" * 32,
            b"k" * 32,
            "f01",
            NOW + timedelta(days=30),
            NOW,
        )
    await PostgresBotStore(db, PostgresEventLog(db, SystemClock())).create(
        ALICE, BotDraft(BOT, "helper", "Helper", "#4f46e5", sample_template()), NOW
    )
    try:
        yield db
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.approvals WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.device_folder_grants WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM auth.users WHERE id = ANY(%s::uuid[])",
            ):
                conn.execute(statement, (owners,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> DeviceAccessStore:
    if request.param == "postgres":
        return PostgresDeviceAccessStore(request.getfixturevalue("access_db"))
    return InMemoryDeviceAccessStore(lambda ctx, thing: ctx == ALICE and thing in (LAPTOP, BOT))


def _grant(grant_id: int, root: str, **changes: object) -> FolderGrant:
    values: dict[str, object] = {
        "id": UUID(int=grant_id),
        "device_id": LAPTOP,
        "root": root,
        "op_class": "shell",
        "bot_id": None,
        "uses_left": None,
        "created_at": NOW,
        **changes,
    }
    return FolderGrant(**values)  # type: ignore[arg-type]


async def test_grants_cover_folders_and_counted_grants_run_out(store: DeviceAccessStore) -> None:
    await store.grant(ALICE, _grant(1, "/work"))
    await store.grant(ALICE, _grant(2, "/tmp", uses_left=2, bot_id=BOT))
    preview = await store.use(ALICE, LAPTOP, "shell", "/tmp/x", BOT, consume=False)
    assert preview == "/tmp"
    assert await store.use(BOB, LAPTOP, "shell", "/tmp/x", BOT, consume=False) is None
    assert await store.use(ALICE, LAPTOP, "files.read", "/tmp/x", BOT, consume=False) is None
    assert await store.use(ALICE, LAPTOP, "shell", "/work/project", BOT)
    assert not await store.use(ALICE, LAPTOP, "files.write", "/work/project", BOT)
    assert not await store.use(ALICE, LAPTOP, "shell", "/workshop", BOT)
    assert await store.use(ALICE, LAPTOP, "shell", "/tmp/a", BOT)
    assert await store.use(ALICE, LAPTOP, "shell", "/tmp/b", BOT)
    assert not await store.use(ALICE, LAPTOP, "shell", "/tmp/c", BOT)
    assert [g.root for g in await store.grants(ALICE, LAPTOP)] == ["/work"]

    assert not await store.use(BOB, LAPTOP, "shell", "/work/project", BOT)
    assert await store.grants(BOB, LAPTOP) == []
    with pytest.raises(AccessNotFound):
        await store.grant(BOB, _grant(3, "/"))
    with pytest.raises(AccessNotFound):
        await store.revoke(BOB, UUID(int=1))
    await store.revoke(ALICE, UUID(int=1))
    assert not await store.use(ALICE, LAPTOP, "shell", "/work/project", BOT)


async def test_one_approved_write_reaches_exactly_that_path(store: DeviceAccessStore) -> None:
    """A device never writes to its boundary itself, so the approved path can't be the boundary."""
    for n, path, top in ((1, "/work/new/a.txt", "/"), (2, "~/a.txt", "~"), (3, "C:/a.txt", "C:")):
        await store.grant(ALICE, _grant(n, path, op_class="files.write", uses_left=1, bot_id=BOT))
        assert not await store.use(ALICE, LAPTOP, "files.write", path + ".bak", BOT)
        assert not await store.use(ALICE, LAPTOP, "files.write", path + "/below", None)
        assert await store.use(ALICE, LAPTOP, "files.write", path, BOT) == top
        assert not await store.use(ALICE, LAPTOP, "files.write", path, BOT)
    await store.grant(ALICE, _grant(4, "/data", op_class="files.write"))
    assert await store.use(ALICE, LAPTOP, "files.write", "/data/a", BOT) == "/data"


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def trusting(request: pytest.FixtureRequest) -> tuple[DeviceAccessStore, BotStore]:
    if request.param == "postgres":
        db = request.getfixturevalue("access_db")
        return PostgresDeviceAccessStore(db), PostgresBotStore(
            db, PostgresEventLog(db, SystemClock())
        )
    bots = InMemoryBotStore(InMemoryEventLog(SystemClock()))
    return InMemoryDeviceAccessStore(
        lambda ctx, thing: ctx == ALICE and thing in (LAPTOP, BOT), bots
    ), bots


async def test_full_trust_needs_no_folder_grant(
    trusting: tuple[DeviceAccessStore, BotStore],
) -> None:
    store, bots = trusting
    if await bots.get(ALICE, BOT) is None:  # PostgreSQL has it from access_db.
        draft = BotDraft(BOT, "helper", "Helper", "#4f46e5", sample_template())
        await bots.create(ALICE, draft, NOW)
    assert await store.use(ALICE, LAPTOP, "files.write", "/srv/a", BOT) is None
    await bots.set_full_trust(ALICE, BOT, True, NOW)
    for op in ("files.read", "files.write", "shell", "agent"):
        assert await store.use(ALICE, LAPTOP, op, "/srv/a", BOT) == "/"
    assert await store.use(ALICE, LAPTOP, "files.write", "~/a", BOT) == "~"
    # The owner's rule to ask first still needs its own answer.
    explicit = ApprovalUse(UUID(int=1), "tool", "fp", explicit=True)
    assert await store.use(ALICE, LAPTOP, "files.write", "/srv/a", BOT, explicit) is None
    assert await store.use(BOB, LAPTOP, "files.write", "/srv/a", BOT) is None
    assert await store.use(ALICE, UUID(int=4599), "files.write", "/srv/a", BOT) is None
    assert await store.use(ALICE, LAPTOP, "files.write", "/srv/a", None) is None
    await bots.update(ALICE, BOT, BotChanges(status="paused"), None, NOW)
    assert await store.use(ALICE, LAPTOP, "files.write", "/srv/a", BOT) is None
    await bots.update(ALICE, BOT, BotChanges(status="active"), None, NOW)
    await bots.set_full_trust(ALICE, BOT, False, NOW)
    assert await store.use(ALICE, LAPTOP, "files.write", "/srv/a", BOT) is None


async def test_text_reply_is_once_only_and_cannot_create_a_standing_grant(
    store: DeviceAccessStore,
) -> None:
    draft = ApprovalDraft(UUID(int=4801), LAPTOP, BOT, "files.read", "/work")
    asked = await store.request(ALICE, draft, NOW)
    with pytest.raises(AccessNotFound):
        await store.decide(BOB, asked.id, True, False, UUID(int=4802), NOW, via_reply=True)
    with pytest.raises(AccessNotFound):
        await store.decide(ALICE, asked.id, True, True, UUID(int=4802), NOW, via_reply=True)
    assert await store.grants(ALICE, LAPTOP) == []
    denied = await store.decide(ALICE, asked.id, False, False, UUID(int=4803), NOW, via_reply=True)
    assert denied.decided_via == "reply" and denied.status == "denied" and not denied.remember
    assert await store.grants(ALICE, LAPTOP) == []
    with pytest.raises(AccessNotFound):
        await store.decide(ALICE, asked.id, True, False, UUID(int=4804), NOW, via_reply=True)


async def test_approvals_are_decided_once_and_grant_the_folder(store: DeviceAccessStore) -> None:
    use = ApprovalUse(UUID(int=40), "shell.exec", "approved arguments")
    detail = {"fingerprint": use.fingerprint}
    draft = ApprovalDraft(
        UUID(int=10), LAPTOP, BOT, "shell.exec", "/work", task_id=use.task_id, detail=detail
    )
    asked = await store.request(ALICE, draft, NOW)
    assert (asked.status, asked.op_class, asked.detail) == ("pending", "shell", detail)
    await store.attach_message(ALICE, asked.id, UUID(int=99))
    assert [a.id for a in await store.approvals(ALICE)] == [asked.id]
    assert await store.approvals(BOB) == []
    assert await store.get(BOB, asked.id) is None
    with pytest.raises(AccessNotFound):
        await store.request(BOB, replace(draft, id=UUID(int=15)), NOW)
    with pytest.raises(AccessNotFound):
        await store.decide(BOB, asked.id, True, True, UUID(int=11), NOW)

    decided = await store.decide(ALICE, asked.id, True, False, UUID(int=11), NOW)
    assert (decided.status, decided.message_id, decided.remember) == (
        "approved",
        UUID(int=99),
        False,
    )
    with pytest.raises(AccessNotFound):
        await store.decide(ALICE, asked.id, True, True, UUID(int=12), NOW)
    (once,) = await store.grants(ALICE, LAPTOP)
    assert (once.root, once.uses_left, once.bot_id) == ("/work", 1, BOT)
    assert not await store.use(ALICE, LAPTOP, "shell", "/work", BOT)
    assert not await store.use(ALICE, LAPTOP, "shell", "/work/child", BOT, use)
    another_task = replace(use, task_id=UUID(int=41))
    assert not await store.use(ALICE, LAPTOP, "shell", "/work", BOT, another_task)
    changed_command = replace(use, fingerprint="changed arguments")
    assert not await store.use(ALICE, LAPTOP, "shell", "/work", BOT, changed_command)
    assert await store.use(ALICE, LAPTOP, "shell", "/work", BOT, use) == "/work"
    assert await store.grants(ALICE, LAPTOP) == []

    again = await store.request(
        ALICE, ApprovalDraft(UUID(int=20), LAPTOP, BOT, "files.write", "/w"), NOW
    )
    await store.decide(ALICE, again.id, True, True, UUID(int=21), NOW)
    (standing,) = await store.grants(ALICE, LAPTOP)
    assert (standing.op_class, standing.uses_left) == ("files.write", None)
    denied = await store.request(
        ALICE, ApprovalDraft(UUID(int=30), LAPTOP, BOT, "files.read", "/r"), NOW
    )
    assert (
        await store.decide(ALICE, denied.id, False, False, UUID(int=31), NOW)
    ).status == "denied"
    assert len(await store.grants(ALICE, LAPTOP)) == 1
    assert [a.id for a in await store.approvals(ALICE, status=None)][0] in {
        denied.id,
        again.id,
        asked.id,
    }


TASK_ID = UUID(int=4601)
RUN_ID = UUID(int=4602)


async def _running(store: DeviceAccessStore) -> PostgresTaskStore | None:
    if not isinstance(store, PostgresDeviceAccessStore):
        return None
    db = store._database
    tasks = PostgresTaskStore(db, PostgresEventLog(db, SystemClock()))
    await tasks.create(ALICE, TaskDraft(TASK_ID, BOT, "Save a note", {}), NOW)
    assert await tasks.start_next(ALICE, BOT, RUN_ID, NOW, user_limit=3)
    return tasks


def _review(number: int = 4603) -> ApprovalDraft:
    scope = f"user:{ALICE.user_id}/agent:helper"
    return ApprovalDraft(
        UUID(int=number),
        None,
        BOT,
        "tool.execute",
        scope,
        TASK_ID,
        RUN_ID,
        {"fingerprint": "bound", "lease_epoch": 0},
        Review(
            {"class": "record.write", "scope": scope, "bot_version": 1},
            "Save one record",
            NOW + timedelta(minutes=1),
            ("file:11",),
        ),
    )


async def test_generic_review_atomic_decision_and_consumption(store: DeviceAccessStore) -> None:
    await _running(store)
    invocation = {"name": "records.put", "arguments": "private original body"}
    asked = await store.request(ALICE, replace(_review(), invocation=invocation), NOW)
    assert "private original body" not in str(asked)
    if isinstance(store, PostgresDeviceAccessStore):
        async with store._database.tenant_transaction(ALICE) as conn:
            sealed = await conn.fetchval(
                "SELECT invocation FROM public.approvals WHERE id=$1", asked.id
            )
        assert set(sealed) == {"kid", "sealed"} and "private original body" not in str(sealed)
    run = Run(RUN_ID, TASK_ID, BOT, 1, "running", 0, {}, None, None, NOW, None)
    assert await store.take_invocation(ALICE, run, asked.id, NOW) is None
    assert asked.review == _review().review and asked.device_id is None
    assert await store.get(BOB, asked.id) is None
    assert await store.expire(BOB, asked.id, NOW + timedelta(minutes=2)) is None
    with pytest.raises(AccessNotFound):
        await store.decide(BOB, asked.id, True, False, UUID(int=4604), NOW)
    with pytest.raises(AccessNotFound):
        await store.decide(ALICE, asked.id, True, True, UUID(int=4604), NOW)
    decisions = await asyncio.gather(
        *(store.decide(ALICE, asked.id, True, False, UUID(int=n), NOW) for n in (4604, 4605)),
        return_exceptions=True,
    )
    assert sum(isinstance(d, AccessNotFound) for d in decisions) == 1
    assert await store.grants(ALICE, LAPTOP) == []
    assert await store.take_invocation(BOB, run, asked.id, NOW) is None
    assert await store.take_invocation(ALICE, replace(run, id=UUID(int=3)), asked.id, NOW) is None
    assert await store.take_invocation(ALICE, run, asked.id, NOW + timedelta(minutes=1)) is None
    taken = await asyncio.gather(
        *(store.take_invocation(ALICE, run, asked.id, NOW) for _ in range(3))
    )
    assert taken.count(invocation) == 1 and taken.count(None) == 2
    use = ApprovalUse(TASK_ID, "tool.execute", "bound", True, RUN_ID, NOW)
    assert not await store.consume_review(BOB, BOT, use)
    for bad in (
        replace(use, run_id=UUID(int=1)),
        replace(use, task_id=UUID(int=1)),
        replace(use, at=NOW + timedelta(minutes=1)),
        replace(use, fingerprint="changed"),
    ):
        assert not await store.consume_review(ALICE, BOT, bad)
    consumed = await asyncio.gather(*(store.consume_review(ALICE, BOT, use) for _ in range(3)))
    assert sum(consumed) == 1
    expired = await store.request(ALICE, _review(4606), NOW)
    deadline = NOW + timedelta(minutes=1)
    with pytest.raises(AccessNotFound):
        await store.decide(ALICE, expired.id, True, False, UUID(int=4607), deadline)
    closed = await store.expire(ALICE, expired.id, deadline)
    assert closed and closed.status == "expired" and closed.decided_via == "rule"
    assert closed == await store.expire(ALICE, expired.id, deadline)


def _agent_request(number: int, request: str) -> ApprovalDraft:
    return ApprovalDraft(
        UUID(int=number),
        LAPTOP,
        BOT,
        AGENT_PERMISSION,
        "/work",
        TASK_ID,
        RUN_ID,
        {"request": request, "fingerprint": request, "lease_epoch": 0},
    )


async def test_agent_permission_requests_are_once_only_and_never_grant(
    store: DeviceAccessStore,
) -> None:
    await _running(store)
    asked = await store.request(ALICE, _agent_request(4620, "r1"), NOW)
    assert asked.op_class == "agent"
    assert await store.agent_request(ALICE, RUN_ID, "r1") == asked
    assert await store.agent_request(BOB, RUN_ID, "r1") is None
    assert await store.agent_request(ALICE, RUN_ID, "r2") is None
    assert await store.agent_request(ALICE, UUID(int=1), "r1") is None
    # "Always" would widen the agent's folder grant; it is refused.
    with pytest.raises(AccessNotFound):
        await store.decide(ALICE, asked.id, True, True, UUID(int=4621), NOW)
    approved = await store.decide(ALICE, asked.id, True, False, UUID(int=4622), NOW)
    assert approved.status == "approved"
    assert await store.grants(ALICE, LAPTOP) == []
    assert (await store.agent_request(ALICE, RUN_ID, "r1")) == approved

    waiting = await store.request(ALICE, _agent_request(4623, "r2"), NOW)
    denied = await store.request(ALICE, _agent_request(4624, "r3"), NOW)
    await store.decide(ALICE, denied.id, False, False, UUID(int=4625), NOW)
    assert await store.close_agent_requests(BOB, RUN_ID, NOW) == []
    assert await store.close_agent_requests(ALICE, RUN_ID, NOW, request="another") == []
    closed = await store.close_agent_requests(ALICE, RUN_ID, NOW, request="r2")
    assert [(a.id, a.status, a.decided_via) for a in closed] == [(waiting.id, "cancelled", "rule")]
    assert (await store.get(ALICE, denied.id)).status == "denied"  # type: ignore[union-attr]
    assert (await store.get(ALICE, approved.id)).status == "approved"  # type: ignore[union-attr]
    assert await store.close_agent_requests(ALICE, RUN_ID, NOW) == []


async def test_an_undecided_request_can_be_withdrawn_once(store: DeviceAccessStore) -> None:
    await _running(store)
    asked = await store.request(ALICE, _agent_request(4630, "w1"), NOW)
    assert await store.withdraw(BOB, asked.id, NOW) is None
    closed = await store.withdraw(ALICE, asked.id, NOW)
    assert closed is not None and (closed.status, closed.decided_via) == ("cancelled", "rule")
    assert await store.withdraw(ALICE, asked.id, NOW) is None
    with pytest.raises(AccessNotFound):
        await store.decide(ALICE, asked.id, True, False, UUID(int=4631), NOW)


@pytest.mark.integration
async def test_cancellation_closes_reviews_and_rejects_old_lease(access_db: Database) -> None:
    access = PostgresDeviceAccessStore(access_db)
    tasks = await _running(access)
    assert tasks is not None
    item = await access.request(ALICE, _review(), NOW)
    await tasks.transition(ALICE, TASK_ID, Transition("cancelled"), None, NOW)
    cancelled = await access.get(ALICE, item.id)
    assert cancelled and cancelled.status == "cancelled"
    with pytest.raises(AccessNotFound):
        await access.request(ALICE, _review(4610), NOW)
    with pytest.raises(AccessNotFound):
        await access.decide(ALICE, item.id, True, False, UUID(int=4611), NOW)


@pytest.mark.integration
async def test_device_placement_and_epoch_are_tenant_scoped(access_db: Database) -> None:
    from mantle.substrate.devices import PostgresDeviceRegistry
    from mantle.substrate.tasks_protocol import DEVICE_RECHECK, RunNotFound

    events = PostgresEventLog(access_db, SystemClock())
    registry = PostgresDeviceRegistry(access_db, events)
    tasks = PostgresTaskStore(access_db, events)
    assert await registry.placement_options(BOB, (LAPTOP,), NOW) == []
    [option] = await registry.placement_options(ALICE, (LAPTOP,), NOW)
    assert option.id == LAPTOP and not option.ads and not option.live_features
    assert await registry.placement_options(ALICE, (LAPTOP,), NOW + timedelta(days=31)) == []
    plan = {"op": "compute.job", "cwd": "/project", "steps": [["private-argument"]]}
    draft = TaskDraft(UUID(int=4540), BOT, "Device work", {}, device_job=plan)
    task = await tasks.create(ALICE, draft, NOW)
    assert task.has_device_job and "private-argument" not in repr(task) + repr(draft)
    assert await tasks.device_job(ALICE, task.id) == plan
    assert await tasks.device_job(BOB, task.id) is None
    async with access_db.tenant_transaction(ALICE) as conn:
        stored = await conn.fetchval("SELECT device_job FROM public.tasks WHERE id=$1", task.id)
        assert set(stored) == {"kid", "sealed"} and "private-argument" not in str(stored)
    saved = access_db.action_keys
    access_db.action_keys = KeyRing(SecretBytes(secrets.token_bytes(32)), {})
    assert await tasks.device_job(ALICE, task.id) is None
    access_db.action_keys = saved
    run = await tasks.start_next(ALICE, BOT, UUID(int=4541), NOW, user_limit=3)
    assert run and await tasks.claim_run(BOB, run.id, NOW, device_id=LAPTOP) is None
    assert await tasks.claim_run(ALICE, run.id, NOW, device_id=UUID(int=112)) is None
    wins = await asyncio.gather(
        *(tasks.claim_run(ALICE, run.id, NOW, epoch=0, device_id=LAPTOP) for _ in range(2))
    )
    assert wins.count(None) == 1
    first = next(x for x in wins if x)
    assert first.lease_epoch == 1 and first.device_id == LAPTOP
    assert not await tasks.renew_run(ALICE, replace(first, device_id=None), NOW)
    with pytest.raises(RunNotFound):
        await tasks.checkpoint(ALICE, run.id, {}, None, fence=(replace(first, device_id=None), NOW))
    await tasks.transition(
        ALICE, task.id, Transition("waiting", "device", "offline"), None, NOW, lease=first
    )
    from mantle.substrate.jobs import PostgresJobQueue

    queue = PostgresJobQueue(access_db, kinds=(DEVICE_RECHECK,))
    assert not await queue.claim("background", 1, 30, NOW)
    [job] = await queue.claim("background", 1, 30, NOW + timedelta(seconds=16))
    assert job.owner_id == ALICE.user_id and job.payload == {"run_id": str(run.id), "epoch": "1"}
    await tasks.transition(ALICE, task.id, Transition("running"), None, NOW)
    second = await tasks.claim_run(ALICE, run.id, NOW, device_id=LAPTOP)
    assert second and second.lease_epoch > first.lease_epoch
    with pytest.raises(RunNotFound):
        await tasks.checkpoint(ALICE, run.id, {"late": True}, None, fence=(first, NOW))
    assert not await tasks.renew_run(ALICE, first, NOW)
    await tasks.transition(ALICE, task.id, Transition("done"), None, NOW, lease=second)


@pytest.mark.integration
async def test_late_device_messages_are_fenced_once_without_payload(access_db: Database) -> None:
    from mantle_protocol import ResultPayload

    from mantle.core.fakes import FakeClock
    from mantle.fabric.links import InvokeEvent
    from mantle.gateway.device_work import LinkBridge
    from mantle.runtime.protocol import DeviceOffline
    from mantle.substrate.devices import PostgresDeviceRegistry
    from mantle.substrate.devices_protocol import DeviceLink

    clock = FakeClock(NOW)
    events = PostgresEventLog(access_db, clock)
    store = PostgresTaskStore(access_db, events)
    registry = PostgresDeviceRegistry(access_db, events)
    link = DeviceLink(LAPTOP, UUID(int=8910), "f01", ("jobs.v1", "invoke.v1"))
    assert await registry.change_link(link, "attach", NOW)
    [remote] = await LinkBridge(lambda: None, access_db, clock).candidates(ALICE, (LAPTOP,))
    assert remote.remote and remote.online and "jobs.v1" in remote.features
    [stale] = await registry.placement_options(ALICE, (LAPTOP,), NOW + timedelta(seconds=76))
    assert not stale.live_features
    assert await registry.change_link(link, "detach", NOW)
    task = await store.create(ALICE, TaskDraft(UUID(int=8911), BOT, "Device", {}), NOW)
    run = await store.start_next(ALICE, BOT, UUID(int=8912), NOW, user_limit=3)
    assert run
    first = await store.claim_run(ALICE, run.id, NOW, epoch=run.lease_epoch, device_id=LAPTOP)
    assert first
    observed = []

    class LateDevice:
        async def invoke(self, *args, listener, **kwargs):
            await listener(InvokeEvent("progress", None, percent=10))
            await store.transition(ALICE, task.id, Transition("cancelled"), None, NOW)
            await listener(InvokeEvent("progress", None, percent=80))
            await listener(InvokeEvent("log", "untrusted text"))
            return ResultPayload(ok=True, data="untrusted text")

    async def progress(value):
        observed.append(value)

    async def log(level, value):
        observed.append(value)

    bridge = LinkBridge(lambda: LateDevice(), access_db, clock)
    with pytest.raises(DeviceOffline):
        await bridge.invoke(
            ALICE,
            LAPTOP,
            "compute.job",
            {},
            run_id=first.id,
            lease_epoch=first.lease_epoch,
            on_log=log,
            on_progress=progress,
            timeout_s=5,
        )
    assert observed == [10]
    [event] = await events.list(ALICE, types={"outbox.fenced"})
    assert "untrusted text" not in repr(event) and event.payload["lease_epoch"] == first.lease_epoch
    assert (await store.get_run(ALICE, run.id)).status == "cancelled"
