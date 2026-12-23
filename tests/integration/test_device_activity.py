"""What ran on a device, over the fake and PostgreSQL."""

from datetime import timedelta
from uuid import UUID

import pytest
from test_device_access_store import ALICE, BOB, BOT, LAPTOP, NOW
from test_device_access_store import access_db as access_db

from mantle.core.fakes import FakeClock
from mantle.substrate.database import Database
from mantle.substrate.device_activity import PostgresDeviceActivity
from mantle.substrate.device_activity_fakes import InMemoryDeviceActivity
from mantle.substrate.device_activity_protocol import DeviceActivityStore, DeviceWork, LinkChange
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.protocol import Owner
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft

TASK, RUN = UUID(int=7801), UUID(int=7802)
RUNNING, FAILED, COPY = UUID(int=7803), UUID(int=7804), UUID(int=7805)
MINUTE = timedelta(minutes=1)


async def _postgres(db: Database) -> PostgresDeviceActivity:
    clock = FakeClock(NOW)
    log = PostgresEventLog(db, clock)
    await PostgresTaskStore(db, log).create(
        ALICE, TaskDraft(TASK, BOT, "Weekly table", {"kind": "user"}), NOW
    )
    async with db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            """
            INSERT INTO public.runs (id, owner_kind, owner_id, task_id, bot_id, attempt, status,
                                     device_id, started_at, ended_at)
            VALUES ($1, 'user', $2, $3, $4, 1, 'lost', $5, $6, $7)
            """,
            RUN,
            ALICE.user_id,
            TASK,
            BOT,
            LAPTOP,
            NOW,
            NOW + MINUTE,
        )
        for key, name, status, start, end in (
            (FAILED, "baseline", "crashed", NOW + MINUTE, NOW + 2 * MINUTE),
            (RUNNING, "edge-pool", "running", NOW + 2 * MINUTE, None),
        ):
            await conn.execute(
                """
                INSERT INTO public.experiments (id, owner_kind, owner_id, project, name, status,
                    config, summary, tags, device_id, created_at, updated_at, last_seen_at,
                    finished_at)
                VALUES ($1, 'user', $2, 'p', $3, $4, '{}', '{}', '{}', $5, $6, $6, $6, $7)
                """,
                key,
                ALICE.user_id,
                name,
                status,
                LAPTOP,
                start,
                end,
            )
        await conn.execute(
            """
            INSERT INTO public.transfers (owner_kind, owner_id, id, source, dest, source_device,
                dest_device, chunk_size, status, route, on_conflict, bytes_done, revision,
                created_at, updated_at)
            VALUES ('user', $1, $2, jsonb_build_object('device', $3::text, 'path', '/data/run/model.pt'),
                    '{"path": "/tmp/m.pt"}', $3::text::uuid,
                    $3::text::uuid, 8388608, 'paused', 'via_server', 'rename', 0, 0, $4, $4)
            """,
            ALICE.user_id,
            COPY,
            str(LAPTOP),
            NOW + 3 * MINUTE,
        )
    for kind in ("device.online", "device.offline"):
        await log.append(
            ALICE,
            EventDraft(
                Owner.user(ALICE.user_id),
                EventActor("device", LAPTOP),
                kind,
                {"device_id": str(LAPTOP)},
            ),
        )
        clock.advance(MINUTE)
    return PostgresDeviceActivity(db)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def activity_db(request: pytest.FixtureRequest) -> Database | None:
    return request.getfixturevalue("access_db") if request.param == "postgres" else None


@pytest.fixture
async def store(activity_db: Database | None) -> DeviceActivityStore:
    if activity_db:
        return await _postgres(activity_db)
    fake = InMemoryDeviceActivity()
    for work in (
        DeviceWork(RUN, LAPTOP, "task", "Weekly table", "failed", NOW, NOW + MINUTE),
        DeviceWork(
            FAILED, LAPTOP, "experiment", "baseline", "failed", NOW + MINUTE, NOW + 2 * MINUTE
        ),
        DeviceWork(RUNNING, LAPTOP, "experiment", "edge-pool", "running", NOW + 2 * MINUTE),
        DeviceWork(COPY, LAPTOP, "transfer", "model.pt", "paused", NOW + 3 * MINUTE),
    ):
        fake.work.append((ALICE.user_id, work))
    for change in (LinkChange(NOW, True), LinkChange(NOW + MINUTE, False)):
        fake.changes.append((ALICE.user_id, LAPTOP, change))
    return fake


async def test_recent_work_running_job_and_isolation(store: DeviceActivityStore) -> None:
    rows = await store.recent(ALICE, LAPTOP)
    assert [(row.kind, row.title, row.state) for row in rows] == [
        ("transfer", "model.pt", "paused"),
        ("experiment", "edge-pool", "running"),
        ("experiment", "baseline", "failed"),
        ("task", "Weekly table", "failed"),
    ]
    assert [row.id for row in await store.recent(ALICE, LAPTOP, 1)] == [COPY]
    assert await store.recent(ALICE, UUID(int=7899)) == []
    running = await store.running(ALICE)
    assert set(running) == {LAPTOP} and running[LAPTOP].id == RUNNING
    assert [row.online for row in await store.link_changes(ALICE, LAPTOP)] == [False, True]
    assert await store.recent(BOB, LAPTOP) == []
    assert await store.link_changes(BOB, LAPTOP) == []
    assert await store.running(BOB) == {}
