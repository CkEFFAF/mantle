"""Shared PostgreSQL/fake contracts for bot-set reminders and their single wake-up (0080, 0091)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import timedelta
from unittest.mock import AsyncMock

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from research_fixtures import NOW, uid
from test_research_candidates_store import BOT, EXPIRES, NESTED, PROJECT, RUN
from test_research_candidates_store import candidate_db as candidate_db
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.reminders_fakes import InMemoryReminderStore
from mantle.substrate.reminders_protocol import WAKE_LIMIT, Reminder, ReminderStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_protocol import Idea, Variant
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft

DUE = NOW + timedelta(hours=2)
REF, OTHER, ID, TASK, LEASE = (uid(i) for i in range(810, 815))
CHAT, ELSEWHERE = uid(816), uid(817)
IDEAS = (uid(820), uid(821))
DRAFT = Reminder(
    ID, PROJECT, BOT, RUN, DUE, "Check the held-out result", (REF,), NOW, conversation_id=CHAT
)
SDK = replace(DRAFT, id=uid(818), run_id=None, origin="sdk", note="From the local agent")
THEIRS = f"user:{BOB.user_id}/project:vision"


@dataclass
class World:
    reminders: ReminderStore
    db: Database | None = None


class Mailbox:
    """Stands in for the worker's chat delivery: creates the bot's task in the same unit."""

    def __init__(self, db: Database | None = None, accept: bool = True) -> None:
        self.db = db
        self.accept = accept
        self.sent: list[Reminder] = []

    async def __call__(self, row: Reminder, work: UnitOfWork | None) -> bool:
        if not self.accept:
            return False
        if self.db is not None:
            assert row.task_id is not None
            tasks = PostgresTaskStore(self.db, PostgresEventLog(self.db, FakeClock(NOW)))
            await tasks.create(
                ALICE,
                TaskDraft(row.task_id, row.bot_id, "wake", {"kind": "user"}, scope_id=PROJECT),
                NOW,
                work=work,
            )
        self.sent.append(row)
        return True


@pytest.fixture
async def reminder_db(
    candidate_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        async with candidate_db.tenant_transaction(ALICE) as conn:
            await conn.execute("UPDATE public.bots SET tools=ARRAY['bot.remind'] WHERE id=$1", BOT)
        chats = PostgresConversationStore(
            candidate_db, PostgresEventLog(candidate_db, FakeClock(NOW))
        )
        await chats.create(ALICE, ConversationDraft(CHAT, "project", PROJECT, None, (BOT,)), NOW)
        async with candidate_db.tenant_transaction(ALICE) as conn:
            await conn.execute(
                """UPDATE public.tasks SET conversation_id=$1
                   WHERE id=(SELECT task_id FROM public.runs WHERE id=$2)""",
                CHAT,
                RUN,
            )
        await chats.create(
            ALICE, ConversationDraft(ELSEWHERE, "project", NESTED, None, (BOT,)), NOW
        )
        archive = PostgresResearchStore(candidate_db)
        for i, (idea, project, ref) in enumerate(
            zip(IDEAS, (PROJECT, NESTED), (REF, OTHER), strict=True)
        ):
            variant = uid(825 + i)
            await archive.save_idea(ALICE, Idea(idea, project, "tail", "Tail"), NOW)
            await archive.save_variant(ALICE, Variant(variant, idea, "v1", "Baseline"), NOW)
            await PostgresExperimentStore(candidate_db).create(
                ALICE, ExperimentDraft(ref, "vision", "run", {}, ()), NOW
            )
            await PostgresRunInfoStore(candidate_db).save(ALICE, RunInfo(ref, variant), NOW)
        yield candidate_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                """DELETE FROM admin.jobs AS job USING public.bot_reminders AS reminder
                   WHERE job.owner_id=reminder.owner_id AND reminder.owner_id=%s
                     AND reminder.bot_id=%s AND reminder.scope_id=%s AND (
                       (job.kind='bot.reminder.wake'
                        AND job.payload->>'reminder_id'=reminder.id::text)
                       OR (job.kind='duty.run' AND job.payload->>'task_id'=reminder.task_id::text)
                     )""",
                (ALICE.user_id, BOT, PROJECT),
            )
            conn.execute(
                "DELETE FROM public.experiments WHERE owner_id=%s AND id=ANY(%s::uuid[])",
                (ALICE.user_id, [REF, OTHER]),
            )
            conn.execute(
                "DELETE FROM public.research_ideas WHERE owner_id=%s AND id=ANY(%s::uuid[])",
                (ALICE.user_id, list(IDEAS)),
            )
        # task_db deletes these conversations after the tasks referencing them.


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def world(request: pytest.FixtureRequest) -> World:
    if request.param == "postgres":
        db = request.getfixturevalue("reminder_db")
        return World(PostgresReminderStore(db), db)
    store = InMemoryReminderStore()
    store.activate(ALICE, PROJECT, BOT, RUN, 0, 1, EXPIRES, conversation_id=CHAT)
    store.chat(ALICE, CHAT, PROJECT, BOT)
    store.chat(ALICE, ELSEWHERE, NESTED, BOT)
    store.refs[ALICE.user_id, REF] = PROJECT
    store.refs[ALICE.user_id, OTHER] = NESTED
    return World(store)


async def propose(store: ReminderStore, draft: Reminder = DRAFT) -> Reminder:
    return await store.propose(ALICE, draft, lease_epoch=0, bot_version=1)


async def test_owner_lease_project_chat_and_reference_fencing(world: World) -> None:
    store = world.reminders
    for draft in (
        replace(DRAFT, scope_id=NESTED),
        replace(DRAFT, bot_id=uid(899)),
        replace(DRAFT, run_id=uid(899)),
        replace(DRAFT, context_refs=(REF, OTHER)),
        replace(DRAFT, context_refs=(uid(899),)),
        replace(DRAFT, created_at=EXPIRES),
        replace(DRAFT, conversation_id=ELSEWHERE),
        replace(DRAFT, conversation_id=uid(899)),
    ):
        with pytest.raises(DutyNotFound):
            await propose(store, draft)
    for epoch, version in ((0, 2), (2, 1)):
        with pytest.raises(DutyNotFound):
            await store.propose(ALICE, DRAFT, lease_epoch=epoch, bot_version=version)
    assert not await store.reminders(ALICE, PROJECT, BOT)
    # Scheduled at once: no owner confirmation (m32 §0.4).
    assert await propose(store) == DRAFT
    with pytest.raises(DutyNotFound):
        await store.propose(BOB, replace(DRAFT, scope_id=THEIRS), lease_epoch=0, bot_version=1)
    with pytest.raises(DutyNotFound):
        await store.schedule(BOB, replace(SDK, scope_id=THEIRS))
    for scope in (THEIRS, PROJECT):
        with pytest.raises(DutyNotFound):
            await store.reminders(BOB, scope, BOT)
        with pytest.raises(DutyNotFound):
            await store.decide(BOB, scope, ID, "cancel", 1, NOW)
    with pytest.raises(DutyNotFound):
        await store.decide(ALICE, NESTED, ID, "cancel", 1, NOW)
    with pytest.raises(DutyNotFound):
        await store.wake(BOB, ID, TASK, DUE, Mailbox(world.db))
    assert (await store.reminders(ALICE, PROJECT, BOT))[0].status == "scheduled"


async def test_local_agent_reminder_without_a_run(world: World) -> None:
    store = world.reminders
    if isinstance(store, InMemoryReminderStore):
        store.member(ALICE, PROJECT, BOT)
    with pytest.raises(DutyConflict):
        await propose(store, SDK)
    with pytest.raises(DutyConflict):
        await store.schedule(ALICE, DRAFT)
    for draft in (replace(SDK, conversation_id=ELSEWHERE), replace(SDK, bot_id=uid(899))):
        with pytest.raises(DutyNotFound):
            await store.schedule(ALICE, draft)
    made = await store.schedule(ALICE, SDK)
    assert made == SDK
    # A retry within the same minute is the same reminder.
    again = replace(SDK, id=uid(819), created_at=NOW + timedelta(seconds=5))
    assert await store.schedule(ALICE, again) == SDK
    mailbox = Mailbox(world.db)
    await store.wake(ALICE, SDK.id, TASK, SDK.due_at, mailbox)
    (sent,) = mailbox.sent
    assert sent.task_id == TASK and sent.conversation_id == CHAT and sent.run_id is None
    (row,) = await store.reminders(ALICE, PROJECT, BOT)
    assert (row.status, row.task_id, row.dispatched_at) == ("dispatched", TASK, SDK.due_at)


async def test_invalid_drafts_are_rejected(world: World) -> None:
    for draft in (
        replace(DRAFT, context_refs=(REF, REF)),
        replace(DRAFT, context_refs=tuple(uid(i) for i in range(9))),
        replace(DRAFT, due_at=NOW),
        replace(DRAFT, due_at=NOW + timedelta(days=31)),
        replace(DRAFT, note=" "),
        replace(DRAFT, note="x" * 601),
        replace(DRAFT, note="🧪" * 451),
        replace(DRAFT, status="pending"),
        replace(DRAFT, task_id=TASK),
        replace(DRAFT, after=3),
        replace(DRAFT, advice="forged"),
        replace(DRAFT, conversation_id=None),
        replace(DRAFT, version=2),
    ):
        with pytest.raises(DutyConflict):
            await propose(world.reminders, draft)
    assert not await world.reminders.reminders(ALICE, PROJECT, BOT)


async def test_replayed_relative_deadline_and_cancellation(world: World) -> None:
    store = world.reminders
    first = replace(DRAFT, after=7200)
    assert await propose(store, first) == DRAFT
    tick = timedelta(seconds=1)
    replay = replace(first, id=uid(877), created_at=NOW + tick, due_at=DUE + tick)
    assert await propose(store, replay) == DRAFT
    decisions = await asyncio.gather(
        *(store.decide(ALICE, PROJECT, ID, "cancel", 1, NOW) for _ in range(2)),
        return_exceptions=True,
    )
    assert sum(isinstance(x, DutyConflict) for x in decisions) == 1
    (cancelled,) = await store.reminders(ALICE, PROJECT, BOT)
    assert (cancelled.status, cancelled.version) == ("cancelled", 2)
    assert await propose(store, replay) == cancelled
    mailbox = Mailbox(world.db)
    await store.wake(ALICE, ID, TASK, DUE, mailbox)
    assert not mailbox.sent


async def test_single_wake_at_the_due_time(world: World) -> None:
    store = world.reminders
    await propose(store)
    mailbox = Mailbox(world.db)
    await store.wake(ALICE, ID, TASK, NOW, mailbox)
    assert not mailbox.sent
    ids = (TASK, uid(879))
    await asyncio.gather(*(store.wake(ALICE, ID, key, DUE, mailbox) for key in ids))
    (sent,) = mailbox.sent
    [row] = await store.reminders(ALICE, PROJECT, BOT)
    assert (row.status, row.version, row.task_id) == ("dispatched", 2, sent.task_id)
    assert sent.task_id in ids
    with pytest.raises(DutyConflict):
        await store.decide(ALICE, PROJECT, ID, "cancel", 2, DUE)


@pytest.mark.parametrize("revoke", ["tool", "reference", "chat", "no-deliver"])
async def test_wake_rechecks_grants_links_and_chat(world: World, revoke: str) -> None:
    store = world.reminders
    await propose(store)
    mailbox = Mailbox(world.db, accept=revoke != "chat")
    if isinstance(store, InMemoryReminderStore):
        if revoke == "tool":
            store.granted.clear()
        elif revoke == "reference":
            store.refs.clear()
    elif revoke in ("tool", "reference"):
        assert world.db
        async with world.db.tenant_transaction(ALICE) as conn:
            if revoke == "tool":
                await conn.execute("UPDATE public.bots SET tools='{}' WHERE id=$1", BOT)
            else:
                await conn.execute(
                    "UPDATE public.research_runs SET variant_id=NULL WHERE experiment_id=$1", REF
                )
    await store.wake(ALICE, ID, TASK, DUE, None if revoke == "no-deliver" else mailbox)
    (row,) = await store.reminders(ALICE, PROJECT, BOT)
    assert row.status == "failed" and row.task_id is None and not mailbox.sent


async def test_rolling_wake_budget(world: World) -> None:
    store = world.reminders
    mailbox = Mailbox(world.db)
    for i in range(WAKE_LIMIT + 1):
        draft = replace(DRAFT, id=uid(2000 + i), note=f"check {i}", context_refs=(), due_at=DUE)
        await propose(store, draft)
        await store.wake(ALICE, draft.id, uid(3000 + i), DUE, mailbox)
    assert len(mailbox.sent) == WAKE_LIMIT
    rows = {r.id: r for r in await store.reminders(ALICE, PROJECT, BOT)}
    assert rows[uid(2000 + WAKE_LIMIT)].status == "budget_exceeded"
    # A day later the allowance is fresh.
    later = replace(DRAFT, id=uid(2999), context_refs=(), due_at=DUE + timedelta(days=1))
    await propose(store, later)
    await store.wake(ALICE, later.id, uid(3999), later.due_at, mailbox)
    assert mailbox.sent[-1].id == later.id


@pytest.mark.integration
async def test_confirmed_0080_reminder_dispatches_after_the_upgrade(reminder_db: Database) -> None:
    async with reminder_db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            """INSERT INTO public.bot_reminders
               (owner_kind,owner_id,id,scope_id,bot_id,run_id,due_at,note,ref_count,created_at,
                fingerprint,status,version)
               VALUES ('user',$1,$2,$3,$4,$5,$6,$7,0,$8,$9,'scheduled',2)""",
            ALICE.user_id,
            ID,
            PROJECT,
            BOT,
            RUN,
            DUE,
            DRAFT.note,
            NOW,
            "a" * 64,
        )
    store = PostgresReminderStore(reminder_db)
    await store.wake(ALICE, ID, TASK, DUE)
    clock = FakeClock(DUE)
    duties = PostgresDutyStore(reminder_db, PostgresEventLog(reminder_db, clock))
    task = await duties.get(ALICE, TASK)
    assert task.duty == "bot.remind" and task.input["note"] == DRAFT.note
    (reminder,) = await store.reminders(ALICE, PROJECT, BOT)
    assert reminder.status == "dispatched" and reminder.task_id == TASK


async def test_active_cap_per_bot(world: World) -> None:
    store = world.reminders

    def draft(i: int) -> Reminder:
        return replace(DRAFT, id=uid(1100 + i), note=f"reminder {i}", context_refs=())

    for i in range(99):
        await propose(store, draft(i))
    results = await asyncio.gather(
        propose(store, draft(99)), propose(store, draft(100)), return_exceptions=True
    )
    assert sum(isinstance(x, DutyConflict) for x in results) == 1
    assert await propose(store, draft(1)) == draft(1)
    await store.decide(ALICE, PROJECT, draft(1).id, "cancel", 1, NOW)
    await propose(store, draft(101))
    rows = await store.reminders(ALICE, PROJECT, BOT)
    assert len(rows) == 100 and rows[0].status == "scheduled"


@pytest.mark.integration
async def test_outbox_failure_rolls_back_reminder_job_and_wake(
    reminder_db: Database,
    migrated_database: DatabaseUrls,
) -> None:
    unavailable = AsyncMock(spec=EventLog)
    unavailable.append.side_effect = RuntimeError("outbox unavailable")
    broken = PostgresReminderStore(reminder_db, unavailable)
    clock = FakeClock(SystemClock().now())
    log = PostgresEventLog(reminder_db, clock)
    store = PostgresReminderStore(reminder_db, log)

    def jobs() -> list[tuple[object, ...]]:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            return conn.execute(
                """SELECT kind,payload,run_after FROM admin.jobs
                   WHERE owner_id=%s AND kind='bot.reminder.wake' ORDER BY id""",
                (ALICE.user_id,),
            ).fetchall()

    with pytest.raises(RuntimeError, match="outbox unavailable"):
        await propose(broken)
    with pytest.raises(RuntimeError, match="abort"):
        async with reminder_db.unit_of_work(ALICE) as unit:
            await store.propose(ALICE, DRAFT, lease_epoch=0, bot_version=1, work=unit)
            raise RuntimeError("abort")
    assert not await store.reminders(ALICE, PROJECT, BOT) and not jobs()
    await propose(store)
    assert jobs() == [("bot.reminder.wake", {"reminder_id": str(ID)}, DUE)]
    mailbox = Mailbox(reminder_db)
    with pytest.raises(RuntimeError, match="outbox unavailable"):
        await broken.wake(ALICE, ID, TASK, DUE, mailbox)
    assert (await store.reminders(ALICE, PROJECT, BOT))[0].status == "scheduled"
    await store.wake(ALICE, ID, TASK, DUE, Mailbox(reminder_db, accept=False))
    changes = [
        e.payload
        for e in await log.list(ALICE, scope_id=PROJECT)
        if e.type == "research.reminder.changed"
    ]
    assert changes == [{"id": str(ID)}] * 2
    async with reminder_db.tenant_transaction(BOB) as conn:
        assert not await conn.fetch("SELECT id FROM public.bot_reminders WHERE id=$1", ID)
        assert not await conn.fetch(
            "SELECT position FROM public.bot_reminder_refs WHERE reminder_id=$1", ID
        )


@pytest.mark.integration
def test_upgrade_and_downgrade_reminder_tables(
    database_urls: DatabaseUrls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0079")
        command.upgrade(config, "0080")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("""
                SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,t.tgname
                FROM pg_class c JOIN pg_trigger t ON t.tgrelid=c.oid
                WHERE c.relname IN ('bot_reminders','bot_reminder_refs')
                    AND t.tgname=c.relname || '_owner_immutable'
                ORDER BY c.relname
            """).fetchall() == [
                ("bot_reminder_refs", True, True, "bot_reminder_refs_owner_immutable"),
                ("bot_reminders", True, True, "bot_reminders_owner_immutable"),
            ]
        command.downgrade(config, "0079")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("""
              SELECT to_regclass('public.bot_reminders'),to_regclass('public.bot_reminder_refs'),
                  to_regclass('public.tasks_research_budget_idx')
            """).fetchone() == (None, None, None)


@pytest.mark.integration
def test_upgrade_and_downgrade_bot_set_reminders(
    database_urls: DatabaseUrls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0091")
        with psycopg.connect(db.admin) as conn:
            columns = conn.execute("""
                SELECT column_name,is_nullable FROM information_schema.columns
                WHERE table_schema='public' AND table_name='bot_reminders'
                  AND column_name IN ('run_id','conversation_id','origin','dispatched_at')
                ORDER BY column_name
            """).fetchall()
            assert columns == [
                ("conversation_id", "YES"),
                ("dispatched_at", "YES"),
                ("origin", "NO"),
                ("run_id", "YES"),
            ]
            assert conn.execute(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_name='bot_reminders' AND column_name='status'"
            ).fetchone() == ("'scheduled'::text",)
        command.downgrade(config, "0090")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("""
                SELECT count(*) FROM information_schema.columns
                WHERE table_schema='public' AND table_name='bot_reminders'
                  AND column_name IN ('conversation_id','origin','dispatched_at')
            """).fetchone() == (0,)
        command.upgrade(config, "0091")
