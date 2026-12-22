"""Exam plan store contract (0097), the queued occurrence and the HTTP routes."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db
from test_learning_exam_store import ME, NOW, THEM, _book, uid
from test_learning_exam_store import exam_db as exam_db
from test_learning_http import PASSWORD
from test_research_inbox import notice_db as notice_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.inbox_protocol import NoticeSource
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_exam import PostgresExamStore
from mantle.substrate.learning_exam_fakes import InMemoryExamStore
from mantle.substrate.learning_exam_plans import PostgresExamPlanStore
from mantle.substrate.learning_exam_plans_fakes import InMemoryExamPlanStore
from mantle.substrate.learning_exam_plans_protocol import ExamPlan, ExamPlanStore
from mantle.substrate.learning_exam_protocol import Question
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import LearningConflict, LearningNotFound
from mantle.worker import inbox_worker

DUE = NOW + timedelta(hours=10)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def database(request: pytest.FixtureRequest) -> Database | None:
    if request.param == "fake":
        return None
    request.getfixturevalue("jobs")
    return request.getfixturevalue("exam_db")


@pytest.fixture
def jobs(migrated_database: DatabaseUrls) -> Iterator[None]:
    yield
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("DELETE FROM admin.jobs WHERE owner_id=%s", (OWNER,))
        conn.execute("DELETE FROM public.learn_exam_plans WHERE owner_id=%s", (OWNER,))


@pytest.fixture
async def store(
    database: Database | None,
) -> AsyncIterator[tuple[ExamPlanStore, UUID, Database | None]]:
    if database is not None:
        db = database
        exams = PostgresExamStore(db)
        _, book = await _book((PostgresLearningStore(db), PostgresContentStore(db), exams))
        yield PostgresExamPlanStore(db, PostgresEventLog(db, FakeClock(NOW))), book, db
        return
    fake = InMemoryExamStore()
    _, book = await _book((InMemoryLearningStore(), InMemoryContentStore(), fake))
    yield InMemoryExamPlanStore(fake.books), book, None


async def test_plan_contract(store: tuple[ExamPlanStore, UUID, Database | None]) -> None:
    plans, book, db = store
    draft = ExamPlan(uid(80), "sprint", True, "20:00", "UTC", 10, None, book, date(2026, 12, 30))
    draft = replace(draft, next_due_at=DUE)
    with pytest.raises(LearningNotFound):
        await plans.save_plan(THEM, draft, NOW, expected=None)
    made = await plans.save_plan(ME, draft, NOW, expected=None)
    assert made == draft
    with pytest.raises(LearningConflict):
        await plans.save_plan(ME, replace(draft, id=uid(81)), NOW, expected=None)
    assert await plans.list_plans(ME) == [made] and await plans.list_plans(THEM) == []
    with pytest.raises(LearningNotFound):
        await plans.get_plan(THEM, made.id)
    with pytest.raises(LearningNotFound):
        await plans.save_plan(THEM, replace(made, book_id=None), NOW, expected=1)

    later = DUE + timedelta(days=1)
    assert not await plans.fire(THEM, made, 3, later, DUE)
    # Two workers hold the same occurrence. Only one settles it.
    done = await asyncio.gather(*(plans.fire(ME, made, 3, later, DUE) for _ in range(2)))
    assert sorted(done) == [False, True]
    waiting = await plans.get_plan(ME, made.id)
    assert (waiting.due_at, waiting.due_count, waiting.next_due_at) == (DUE, 3, later)
    await plans.clear_due(THEM, made.id, DUE)
    assert (await plans.get_plan(ME, made.id)).due_at == DUE
    await plans.clear_due(ME, made.id, DUE)
    assert (await plans.get_plan(ME, made.id)).due_count == 0

    with pytest.raises(LearningConflict):
        await plans.save_plan(ME, made, NOW, expected=2)
    off = await plans.save_plan(ME, replace(made, enabled=False, next_due_at=None), NOW, expected=1)
    assert off.version == 2 and not await plans.fire(ME, off, 1, later, DUE)
    if db is not None:
        log = PostgresEventLog(db, FakeClock(NOW))
        (event,) = await log.list(ME, types={"learning.exam.due"})
        assert event.payload["count"] == 3
        assert await log.list(THEM, types={"learning.exam.due"}) == []


@pytest.mark.integration
async def test_a_waiting_exam_reaches_only_its_owner(
    exam_db: Database, notice_db: Database, jobs: None
) -> None:
    clock = FakeClock(SystemClock().now())
    plans = PostgresExamPlanStore(notice_db, PostgresEventLog(notice_db, clock))
    due = clock.now()
    plan = ExamPlan(uid(82), "quiz", True, "20:00", "UTC", next_due_at=due)
    await plans.save_plan(ME, plan, due, expected=None)
    assert await plans.fire(ME, plan, 4, None, due)
    worker = inbox_worker(notice_db, clock)
    await worker.run_once()
    inbox = PostgresInboxStore(notice_db, PostgresEventLog(notice_db, clock))
    [item], count = await inbox.page(ME, "inbox", clock.now())
    assert count == 1 and item.kind == "learning.exam.due"
    assert item.source == NoticeSource(exam_plan_id=plan.id, event_id=item.source.event_id)
    assert await inbox.page(THEM, "inbox", clock.now()) == ([], 0)

    # Started before the reminder went out: nothing left to say.
    again = await plans.save_plan(ME, plan, due, expected=1)
    assert await plans.fire(ME, again, 4, None, due)
    await plans.clear_due(ME, plan.id, due)
    await worker.run_once()
    assert (await inbox.page(ME, "inbox", clock.now()))[0][0].count == 1


@pytest.mark.integration
async def test_plans_over_http(
    migrated_database: DatabaseUrls, exam_db: Database, jobs: None, tmp_path: Path
) -> None:
    origin = "https://mantle.example.test"
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, SystemClock())
    exams = PostgresExamStore(exam_db)
    _, book = await _book((PostgresLearningStore(exam_db), PostgresContentStore(exam_db), exams))
    asked = Question(
        uid(90), book, 0, None, "tf", {"q": "?", "statement": "s"}, {"value": True}, (), "",
        "approved",
    )  # fmt: skip
    await exams.save_question(ME, asked, NOW)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.171", 12345))
    auth = PostgresAuthStore(exam_db)
    root = "/v1/learning/exam/plans"
    today = datetime.now(UTC).date()
    body = {"enabled": True, "at_time": "20:00", "time_zone": "Asia/Shanghai"}
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as mine,
        AsyncClient(base_url=origin, transport=transport) as theirs,
        asyncio.timeout(20),
    ):
        while await app.state.databases.get() is None:
            await asyncio.sleep(0.01)
        assert (await mine.get(root)).status_code == 401
        for owner, client in ((OWNER, mine), (STRANGER, theirs)):
            user = await auth.user_by_id(owner)
            assert user is not None
            digest = await app.state.password_hasher.hash_new(
                PASSWORD, username=user.username, email=user.email
            )
            await auth.update_user(owner, {"password_hash": digest})
            login = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
            )
            assert login.status_code == 200
            token = login.json()["csrf_token"]
            if client is mine:
                assert (await mine.put(root + "/quiz", json=body)).status_code == 403
            client.headers[CSRF_HEADER] = token
        for bad in (
            {**body, "at_time": "25:00"},
            {**body, "time_zone": "Mars/Base"},
            {**body, "weekday": 9},
            {**body, "extra": 1},
        ):
            assert (await mine.put(root + "/quiz", json=bad)).status_code == 422
        assert (await mine.put(root + "/yearly", json=body)).status_code == 422
        made = await mine.put(root + "/quiz", json={**body, "weekday": 6})
        assert made.status_code == 200 and made.json()["next_due_at"]
        assert (await mine.put(root + "/quiz", json=body)).status_code == 409
        sprint = {
            **body,
            "book_id": str(book),
            "target_date": (today + timedelta(days=9)).isoformat(),
        }
        assert (await theirs.put(root + "/sprint", json=sprint)).status_code == 404
        plan = (await mine.put(root + "/sprint", json=sprint)).json()
        assert [p["kind"] for p in (await mine.get(root)).json()] == ["quiz", "sprint"]
        assert (await theirs.get(root)).json() == []
        start = f"{root}/{plan['id']}/start"
        assert (await theirs.post(start)).status_code == 404
        begun = await mine.post(start)
        assert begun.status_code == 201
        assert begun.json()["questions"][0]["id"] == str(uid(90))
        assert begun.json()["questions"][0]["answer"] is None
        # The quiz asks only about points due for review, and none is.
        assert (await mine.post(f"{root}/{made.json()['id']}/start")).status_code == 422
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            jobs = conn.execute(
                "SELECT count(*) FROM admin.jobs WHERE owner_id=%s AND kind='learning.exam.due'",
                (OWNER,),
            ).fetchone()
        assert jobs == (2,)
