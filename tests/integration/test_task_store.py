"""Run the task, run and steering contract against the fake and PostgreSQL stores."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.runtime.tasks import TaskService
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft, BotStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.tasks import PostgresSupervisionWork, PostgresTaskStore
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import (
    InvalidTask,
    RunNotFound,
    TaskConflict,
    TaskDraft,
    TaskFilter,
    TaskNotFound,
    TaskStore,
    Transition,
)
from mantle.substrate.teams_protocol import LATE_AFTER

ALICE = TenantContext(UUID(int=3101))
BOB = TenantContext(UUID(int=3102))
CREATOR = {"kind": "user", "id": str(ALICE.user_id)}


@dataclass(slots=True)
class World:
    tasks: TaskStore
    bots: BotStore
    events: EventLog
    clock: FakeClock
    next_id: int = 3200

    def id(self) -> UUID:
        self.next_id += 1
        return UUID(int=self.next_id)

    async def bot(self, ctx: TenantContext, slug: str, limit: int = 3) -> UUID:
        draft = BotDraft(self.id(), slug, slug.title(), "#4f46e5", sample_template())
        await self.bots.create(ctx, draft, self.clock.now())
        if limit != 3:
            await self.bots.update(
                ctx, draft.id, BotChanges(max_concurrent_runs=limit), None, self.clock.now()
            )
        return draft.id

    async def task(self, ctx: TenantContext, bot_id: UUID, title: str, priority: int = 0) -> UUID:
        self.clock.advance(timedelta(seconds=1))
        draft = TaskDraft(self.id(), bot_id, title, CREATOR, priority=priority)
        await self.tasks.create(ctx, draft, self.clock.now())
        return draft.id


@pytest.fixture
async def task_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    import secrets

    from pydantic import SecretBytes

    from mantle.core.secrets import KeyRing

    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    db.action_keys = KeyRing(SecretBytes(secrets.token_bytes(32)), {})
    try:
        yield db
    finally:
        await db.close()
        owners = ([ALICE.user_id, BOB.user_id],)
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM public.steering_messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.memory_items WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])",
            ):
                conn.execute(statement, owners)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def world(request: pytest.FixtureRequest) -> World:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("task_db")
        events = PostgresEventLog(db, clock)
        return World(PostgresTaskStore(db, events), PostgresBotStore(db, events), events, clock)
    memory = InMemoryEventLog(clock)
    bots = InMemoryBotStore(memory)

    def lookup(ctx: TenantContext, bot_id: UUID) -> tuple[int, str] | None:
        found = bots._bots.get(bot_id)
        if found is None or found[0] != ctx.user_id:
            return None
        return found[1].max_concurrent_runs, found[1].status

    return World(InMemoryTaskStore(memory, lookup), bots, memory, clock)


async def test_tasks_need_one_of_the_callers_bots(world: World) -> None:
    mine = await world.bot(ALICE, "helper")
    theirs = await world.bot(BOB, "helper")
    task_id = await world.task(ALICE, mine, "Read the paper")
    task = await world.tasks.get(ALICE, task_id)
    assert task is not None and (task.status, task.version) == ("queued", 1)
    assert await world.tasks.get(BOB, task_id) is None
    with pytest.raises(TaskNotFound):
        await world.task(ALICE, theirs, "Borrowed bot")
    with pytest.raises(TaskNotFound):
        await world.task(ALICE, UUID(int=1), "No bot")
    with pytest.raises(InvalidTask):
        TaskDraft(UUID(int=2), mine, "", CREATOR)
    listed = await world.tasks.list_tasks(ALICE, TaskFilter(bot_id=mine, status="queued"))
    assert [t.id for t in listed] == [task_id]
    assert await world.tasks.list_tasks(BOB, TaskFilter()) == []


async def test_active_page_cursor_preserves_ties_and_hides_completed_tasks(world: World) -> None:
    bot = await world.bot(ALICE, "runner")
    now = world.clock.now()
    ids = [world.id() for _ in range(3)]
    for task_id in ids:
        await world.tasks.create(ALICE, TaskDraft(task_id, bot, "Study", CREATOR), now)
    await world.tasks.transition(ALICE, ids[-1], Transition("cancelled"), None, now)
    first = await world.tasks.list_tasks(ALICE, TaskFilter(active_only=True), limit=1)
    assert [task.id for task in first] == [ids[1]]
    more = TaskFilter(active_only=True, cursor=(first[0].created_at, first[0].id))
    assert [task.id for task in await world.tasks.list_tasks(ALICE, more)] == [ids[0]]
    assert await world.tasks.list_tasks(BOB, more) == []


async def test_job_descriptor_is_private_immutable_and_tenant_scoped(world: World) -> None:
    bot = await world.bot(ALICE, "runner")
    descriptor = {"op": "compute.job", "cwd": "/work", "steps": [["program", "private-argument"]]}
    task = await world.tasks.create(
        ALICE, TaskDraft(world.id(), bot, "job", CREATOR, device_job=descriptor), world.clock.now()
    )
    assert task.has_device_job and "private-argument" not in repr(task)
    descriptor["cwd"] = "/changed"
    plan = await world.tasks.device_job(ALICE, task.id)
    assert plan and plan["cwd"] == "/work"
    plan.clear()
    assert await world.tasks.device_job(ALICE, task.id)
    assert await world.tasks.device_job(BOB, task.id) is None
    plain = await world.task(ALICE, bot, "plain")
    assert await world.tasks.device_job(ALICE, plain) is None


async def test_concurrency_limits_queue_extra_tasks_by_priority(world: World) -> None:
    bot = await world.bot(ALICE, "busy", limit=2)
    low = await world.task(ALICE, bot, "Low", priority=-5)
    first = await world.task(ALICE, bot, "First")
    urgent = await world.task(ALICE, bot, "Urgent", priority=10)
    service = TaskService(world.tasks, world.clock, world.id, user_limit=10)
    started = await service.fill(ALICE, bot)
    assert [run.task_id for run in started] == [urgent, first]
    assert all(run.attempt == 1 and run.status == "running" for run in started)
    queued = await world.tasks.get(ALICE, low)
    assert queued is not None and queued.status == "queued"

    await service.cancel(ALICE, urgent)  # Frees a slot: the low-priority task starts.
    running = await world.tasks.get(ALICE, low)
    assert running is not None and running.status == "running"
    (ended,) = await world.tasks.runs(ALICE, urgent)
    assert ended.status == "cancelled" and ended.ended_at is not None

    other = await world.bot(ALICE, "other")
    await world.task(ALICE, other, "Elsewhere")
    capped = TaskService(world.tasks, world.clock, world.id, user_limit=2)
    assert await capped.fill(ALICE, other) == []  # The user already has two running.


async def test_a_question_to_the_owner_leaves_its_place_to_the_next_task(world: World) -> None:
    bot = await world.bot(ALICE, "asking", limit=1)
    asked = await world.task(ALICE, bot, "Asked")
    following = await world.task(ALICE, bot, "Next")
    last = await world.task(ALICE, bot, "Last")
    service = TaskService(world.tasks, world.clock, world.id, user_limit=1)
    (run,) = await service.fill(ALICE, bot)
    now = world.clock.now()
    # What waits for anything else comes back by itself and keeps its place.
    await world.tasks.transition(
        ALICE, asked, Transition("waiting", "device", "Offline"), None, now
    )
    assert await service.fill(ALICE, bot) == []
    waiting = TaskFilter(status="waiting", waiting_on="device")
    assert [t.id for t in await world.tasks.list_tasks(ALICE, waiting)] == [asked]
    assert not await world.tasks.list_tasks(ALICE, TaskFilter(status="waiting", waiting_on="user"))
    # The supervisor asks the database which bots have a place left.
    found = (
        PostgresSupervisionWork(world.tasks._database)
        if isinstance(world.tasks, PostgresTaskStore)
        else None
    )
    assert found is None or (ALICE.user_id, bot) not in await found.queued_bots(1)
    await world.tasks.transition(ALICE, asked, Transition("running"), None, now)
    await world.tasks.transition(
        ALICE, asked, Transition("waiting", "user", "Which one?"), None, now
    )
    assert found is None or (ALICE.user_id, bot) in await found.queued_bots(1)
    (second,) = await service.fill(ALICE, bot)
    assert second.task_id == following
    assert await service.fill(ALICE, bot) == []
    # An answer lets it go on at once, although the next one is still at work.
    await world.tasks.transition(ALICE, asked, Transition("running"), None, now)
    resumed = await world.tasks.get_run(ALICE, run.id)
    assert resumed is not None and resumed.status == "running"
    await service.cancel(ALICE, following)
    waiting = await world.tasks.get(ALICE, last)
    assert waiting is not None and waiting.status == "queued"


async def test_state_machine_moves_task_and_run_together(world: World) -> None:
    bot = await world.bot(ALICE, "worker")
    task_id = await world.task(ALICE, bot, "Long job")
    service = TaskService(world.tasks, world.clock, world.id)
    (run,) = await service.fill(ALICE, bot)
    now = world.clock.now()

    with pytest.raises(InvalidTask):
        Transition("waiting")
    waiting = await world.tasks.transition(
        ALICE, task_id, Transition("waiting", "user", "Which dataset?"), None, now
    )
    assert (waiting.status, waiting.waiting_on, waiting.waiting_reason) == (
        "waiting",
        "user",
        "Which dataset?",
    )
    current = await world.tasks.get_run(ALICE, run.id)
    assert current is not None and current.status == "waiting" and current.ended_at is None
    with pytest.raises(TaskConflict) as stale:
        await world.tasks.transition(ALICE, task_id, Transition("running"), 1, now)
    assert stale.value.reason == "version"
    resumed = await world.tasks.transition(
        ALICE, task_id, Transition("running"), waiting.version, now
    )
    assert resumed.waiting_on is None

    await world.tasks.checkpoint(
        ALICE, run.id, {"native_pending": True, "approval_id": str(UUID(int=123)), "turn": 1}, None
    )
    paused = await service.pause(ALICE, task_id)
    assert paused.status == "paused"
    first = await world.tasks.get_run(ALICE, run.id)
    assert first is not None and first.status == "paused" and first.ended_at is not None
    again = await service.resume(ALICE, task_id)
    assert again.status == "running"  # Resumed into the queue and started at once.
    runs = await world.tasks.runs(ALICE, task_id)
    assert runs[1].checkpoint == {"turn": 1}
    assert [(r.attempt, r.lease_epoch, r.status) for r in runs] == [
        (1, 0, "paused"),
        (2, 1, "running"),
    ]

    done = await world.tasks.transition(
        ALICE, task_id, Transition("done", summary="Finished"), None, now
    )
    assert done.status == "done"
    assert (await world.tasks.runs(ALICE, task_id))[-1].summary == "Finished"
    with pytest.raises(TaskConflict) as final:
        await world.tasks.transition(ALICE, task_id, Transition("cancelled"), None, now)
    assert final.value.reason == "transition"
    with pytest.raises(TaskNotFound):
        await world.tasks.transition(BOB, task_id, Transition("cancelled"), None, now)

    events = await world.events.list(
        ALICE, types={"task.created", "task.updated", "run.started", "run.ended"}
    )
    types = [event.type for event in events]
    assert types.count("run.started") == 2 and types.count("run.ended") == 2
    for event in events:
        if event.type.startswith("run."):
            assert event.actor.kind == "system" and event.trust == "trusted"
            assert event.provenance["ref"] == f"run:{event.payload['run_id']}"


async def test_steering_reaches_only_active_runs_once(world: World) -> None:
    bot = await world.bot(ALICE, "steer")
    task_id = await world.task(ALICE, bot, "Draft")
    (run,) = await TaskService(world.tasks, world.clock, world.id).fill(ALICE, bot)
    now = world.clock.now()
    message = UUID(int=3999)
    await world.tasks.steer(ALICE, world.id(), run.id, "steer", message, now)
    await world.tasks.steer(ALICE, world.id(), run.id, "interrupt", None, now)
    with pytest.raises(RunNotFound):
        await world.tasks.steer(BOB, world.id(), run.id, "interrupt", None, now)
    await world.tasks.checkpoint(ALICE, run.id, {"turn": 2}, {"stage": "reading"})
    saved = await world.tasks.get_run(ALICE, run.id)
    assert saved is not None and saved.checkpoint == {"turn": 2}
    task = await world.tasks.get(ALICE, task_id)
    assert task is not None and task.progress == {"stage": "reading"}
    with pytest.raises(RunNotFound):
        await world.tasks.checkpoint(BOB, run.id, {}, None)
    taken = await world.tasks.take_steering(ALICE, run.id, now)
    assert [(s.kind, s.message_id) for s in taken] == [("steer", message), ("interrupt", None)]
    assert await world.tasks.take_steering(ALICE, run.id, now) == []
    assert await world.tasks.get_run(BOB, run.id) is None
    assert await world.tasks.runs(BOB, task_id) == []
    await world.tasks.transition(ALICE, task_id, Transition("cancelled"), None, now)
    with pytest.raises(RunNotFound):
        await world.tasks.steer(ALICE, world.id(), run.id, "interrupt", None, now)


async def test_run_lease_has_one_owner_and_fences_an_expired_attempt(world: World) -> None:
    bot = await world.bot(ALICE, "recovery")
    task_id = await world.task(ALICE, bot, "Restore")
    service = TaskService(world.tasks, world.clock, world.id)
    (run,) = await service.fill(ALICE, bot)
    now = world.clock.now()
    crossing = await world.tasks.claim_run(BOB, run.id, now)
    assert crossing is None
    claims = await asyncio.gather(
        world.tasks.claim_run(ALICE, run.id, now),
        world.tasks.claim_run(ALICE, run.id, now),
    )
    (lease,) = [claimed for claimed in claims if claimed is not None]
    assert lease.lease_expires_at == now + timedelta(seconds=30)

    world.clock.advance(timedelta(seconds=10))
    crossing_renewal = await world.tasks.renew_run(BOB, lease, world.clock.now())
    renewed = await world.tasks.renew_run(ALICE, lease, world.clock.now())
    assert not crossing_renewal and renewed
    source = f"message:{world.id()}"
    await world.tasks.checkpoint(
        ALICE, run.id, {"turn": 1}, None, fence=(lease, world.clock.now()), tainted_by=(source,)
    )
    await world.tasks.checkpoint(
        ALICE,
        run.id,
        {"turn": 2, "native_pending": True, "approval_id": str(UUID(int=124))},
        None,
        fence=(lease, world.clock.now()),
    )
    world.clock.advance(timedelta(seconds=31))
    with pytest.raises(RunNotFound):
        await world.tasks.transition(
            ALICE, task_id, Transition("done"), None, world.clock.now(), lease=lease
        )
    await service.move(ALICE, task_id, Transition("queued", lost=True), lease=lease)
    first, second = await world.tasks.runs(ALICE, task_id)
    assert (first.status, second.attempt, second.status) == ("lost", 2, "running")
    assert second.lease_epoch == first.lease_epoch + 1
    assert second.checkpoint == {"turn": 2}
    assert first.tainted_by == second.tainted_by == (source,)
    with pytest.raises(RunNotFound):
        await world.tasks.checkpoint(
            ALICE,
            run.id,
            {"stale": True},
            None,
            fence=(lease, world.clock.now()),
            tainted_by=(f"message:{world.id()}",),
        )


@pytest.mark.integration
async def test_agent_memory_write_rolls_back_when_the_lease_expires(
    task_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mantle.runtime.agent_tools import AgentToolCalls
    from mantle.runtime.core_tools import build_core_tools
    from mantle.runtime.tools import ToolRegistry
    from mantle.substrate.memory import PostgresMemoryStore
    from mantle.substrate.records import PostgresRecordStore
    from mantle.substrate.refs import PostgresRefStore

    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(task_db, clock)
    tasks, bots = PostgresTaskStore(task_db, events), PostgresBotStore(task_db, events)
    world = World(tasks, bots, events, clock)
    bot_id = await world.bot(ALICE, "local")
    device_id, memory_id = world.id(), world.id()
    runtime = {"kind": "acp", "device_id": str(device_id), "agent": "claude", "cwd": "/work"}
    bot = await bots.update(ALICE, bot_id, BotChanges(runtime=runtime), None, clock.now())
    await world.task(ALICE, bot_id, "Remember this")
    runs = await TaskService(tasks, clock, world.id).fill(ALICE, bot_id)
    lease = await tasks.claim_run(ALICE, runs[0].id, clock.now())
    assert lease is not None and lease.lease_expires_at is not None
    memory = PostgresMemoryStore(task_db, events)
    remember = memory.remember
    writes = []

    async def delayed_write(*args, **kwargs):
        assert kwargs["work"] is not None
        saved = await remember(*args, **kwargs)
        writes.append(saved)
        clock.advance(timedelta(seconds=31))
        return saved

    monkeypatch.setattr(memory, "remember", delayed_write)
    tools = build_core_tools(
        memory=memory,
        records=PostgresRecordStore(task_db, events),
        refs=PostgresRefStore(task_db, events),
        tasks=tasks,
        clock=clock,
        ids=lambda: memory_id,
    )
    calls = AgentToolCalls(ToolRegistry(tools), tasks, bots, clock, task_db.unit_of_work)
    result = await calls.call(
        ALICE,
        device_id,
        lease.id,
        lease.lease_epoch,
        "memory.remember",
        {"kind": "fact", "content": "The shelf has two trays."},
    )
    assert not result.ok and not result.content
    assert [(item.scope_id, item.trust) for item in writes] == [(bot.scope_id, "untrusted")]
    assert await memory.get(ALICE, memory_id) is None
    assert not await events.list(ALICE, types={"memory.written"})


@pytest.mark.integration
async def test_agent_observation_requires_the_same_users_current_explicit_request(
    task_db: Database,
) -> None:
    from mantle.runtime.agent_tools import AgentToolCalls
    from mantle.runtime.core_tools import build_core_tools
    from mantle.runtime.tools import ToolRegistry
    from mantle.substrate.conversations import PostgresConversationStore
    from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
    from mantle.substrate.memory import PostgresMemoryStore
    from mantle.substrate.records import PostgresRecordStore
    from mantle.substrate.refs import PostgresRefStore

    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(task_db, clock)
    tasks, bots = PostgresTaskStore(task_db, events), PostgresBotStore(task_db, events)
    conversations = PostgresConversationStore(task_db, events)
    world = World(tasks, bots, events, clock)
    bot_id = await world.bot(ALICE, "local")
    device, chat, task_id, message_id = (world.id() for _ in range(4))
    runtime = {"kind": "acp", "device_id": str(device), "agent": "adapter", "cwd": "/work"}
    bot = await bots.update(ALICE, bot_id, BotChanges(runtime=runtime), None, clock.now())
    await conversations.create(
        ALICE,
        ConversationDraft(chat, "direct", f"user:{ALICE.user_id}", None, (bot_id,)),
        clock.now(),
    )
    await tasks.create(
        ALICE, TaskDraft(task_id, bot_id, "Remember", CREATOR, conversation_id=chat), clock.now()
    )
    claim = "My weekly budget is six hours."
    prompt = "Remember that " + claim
    await conversations.post(
        ALICE,
        MessageDraft(
            message_id,
            chat,
            "user",
            ALICE.user_id,
            "user",
            [{"type": "text", "text": prompt}],
            prompt,
            task_id=task_id,
        ),
        clock.now(),
    )
    (run,) = await TaskService(tasks, clock, world.id).fill(ALICE, bot_id)
    lease = await tasks.claim_run(ALICE, run.id, clock.now())
    assert lease is not None
    await tasks.checkpoint(
        ALICE,
        run.id,
        {"acp_active_version": bot.version, "acp_user_message": str(message_id)},
        None,
        fence=(lease, clock.now()),
    )
    memory = PostgresMemoryStore(task_db, events)
    original, other = world.id(), world.id()
    ids = iter((original, other))
    tools = build_core_tools(
        memory=memory,
        records=PostgresRecordStore(task_db, events),
        refs=PostgresRefStore(task_db, events),
        tasks=tasks,
        clock=clock,
        ids=lambda: next(ids),
    )
    calls = AgentToolCalls(
        ToolRegistry(tools), tasks, bots, clock, task_db.unit_of_work, conversations
    )
    for text in (claim, "My weekly budget is ten hours."):
        response = await calls.call(
            ALICE,
            device,
            run.id,
            lease.lease_epoch,
            "memory.remember",
            {"kind": "fact", "content": text},
        )
        assert response.ok
    observation, assertion = await memory.get(ALICE, original), await memory.get(ALICE, other)
    assert observation is not None and (observation.tier, observation.trust) == (
        "observed",
        "internal",
    )
    assert assertion is not None and (assertion.tier, assertion.trust) == ("tentative", "untrusted")
    await bots.update(
        ALICE, bot_id, BotChanges(instructions="Different instructions"), None, clock.now()
    )
    stale = await calls.call(ALICE, device, run.id, lease.lease_epoch, "mantle.tools", {})
    assert not stale.ok and not stale.content


async def test_the_owner_is_heard_at_once_and_the_chat_shows_what_is_unread(world, request):
    from mantle.substrate.conversations import PostgresConversationStore
    from mantle.substrate.conversations_fakes import InMemoryConversationStore
    from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
    from mantle.substrate.scopes import PostgresScopeStore

    now = world.clock.now
    if isinstance(world.events, InMemoryEventLog):
        chats = InMemoryConversationStore(
            world.events, lambda ctx, bot: True, lambda ctx, scope: True
        )
        world.tasks.conversations = chats
    else:
        db = request.getfixturevalue("task_db")
        await PostgresScopeStore(db, world.events).roots(ALICE, now())
        chats = PostgresConversationStore(db, world.events)
    bot = await world.bot(ALICE, "chat")
    chat = await chats.create(
        ALICE, ConversationDraft(world.id(), "direct", f"user:{ALICE.user_id}", None, (bot,)), now()
    )
    draft = TaskDraft(world.id(), bot, "Chat", CREATOR, conversation_id=chat.id)
    task = await world.tasks.create(ALICE, draft, now())
    (queued,) = await world.tasks.work_in(ALICE, chat.id)
    assert (queued.task.id, queued.run_id, queued.unread) == (task.id, None, ())
    assert queued.started_at is None
    (run,) = await TaskService(world.tasks, world.clock, world.id).fill(ALICE, bot)

    async def said(kind, author):
        text = [{"type": "text", "text": "hi"}]
        item = MessageDraft(world.id(), chat.id, kind, author, "user", text, "hi")
        return (await chats.post(ALICE, item, now())).id

    from_bot = await said("bot", bot)
    await world.tasks.steer(ALICE, world.id(), run.id, "steer", from_bot, now())
    assert not await world.tasks.owner_waits(ALICE, run.id)  # A bot's words wait their turn.
    mine = await said("user", ALICE.user_id)
    world.clock.advance(timedelta(seconds=1))
    await world.tasks.steer(ALICE, world.id(), run.id, "steer", mine, now())
    assert await world.tasks.owner_waits(ALICE, run.id)
    assert not await world.tasks.owner_waits(BOB, run.id)
    (work,) = await world.tasks.work_in(ALICE, chat.id)
    assert (work.run_id, work.unread) == (run.id, (from_bot, mine))
    assert work.started_at == run.started_at
    assert await world.tasks.work_in(BOB, chat.id) == []
    await world.tasks.take_steering(ALICE, run.id, now())
    assert not await world.tasks.owner_waits(ALICE, run.id)
    (work,) = await world.tasks.work_in(ALICE, chat.id)
    assert work.unread == ()
    await world.tasks.steer(ALICE, world.id(), run.id, "interrupt", None, now())
    assert await world.tasks.owner_waits(ALICE, run.id)
    # An hour spent waiting for the owner, twice, is not time the bot worked.
    worked = now() - run.started_at
    for _ in range(2):
        world.clock.advance(timedelta(minutes=3))
        worked += timedelta(minutes=3)
        await world.tasks.transition(
            ALICE, task.id, Transition("waiting", "user", "Which one?"), None, now()
        )
        world.clock.advance(timedelta(hours=1))
        await world.tasks.transition(ALICE, task.id, Transition("running"), None, now())
        (work,) = await world.tasks.work_in(ALICE, chat.id)
        assert now() - work.started_at == worked
        assert work.resumed_at == now()
    await world.tasks.transition(ALICE, task.id, Transition("done"), None, now())
    assert await world.tasks.work_in(ALICE, chat.id) == []


async def test_setting_a_request_aside_keeps_the_work_but_not_the_pending_action(world):
    bot = await world.bot(ALICE, "aside")
    task_id = await world.task(ALICE, bot, "Draft")
    (run,) = await TaskService(world.tasks, world.clock, world.id).fill(ALICE, bot)
    now = world.clock.now()
    saved = {"completed_tools": ["a"], "approval_id": str(UUID(int=5)), "native_pending": True}
    await world.tasks.checkpoint(ALICE, run.id, saved, None)
    waiting = Transition("waiting", "approval", "May I?")
    await world.tasks.transition(ALICE, task_id, waiting, None, now)
    seen = (await world.tasks.get(ALICE, task_id)).version
    move = Transition("running", set_aside=True, note={"mcp_completed": "No"})
    await world.tasks.transition(ALICE, task_id, move, seen, now)
    after = await world.tasks.get_run(ALICE, run.id)
    assert after.status == "running" and after.checkpoint["completed_tools"] == ["a"]
    assert after.checkpoint["mcp_completed"] == "No"
    assert not {"approval_id", "native_pending"} & after.checkpoint.keys()
    # The same answer applied a second time changes nothing.
    with pytest.raises(TaskConflict):
        await world.tasks.transition(ALICE, task_id, replace(move, note={"late": 1}), seen, now)
    assert await world.tasks.get_run(ALICE, run.id) == after


async def test_scopeless_wake_only_counts_its_own_conversation(world, request):
    from mantle.substrate.conversations import PostgresConversationStore
    from mantle.substrate.conversations_fakes import InMemoryConversationStore
    from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
    from mantle.substrate.scopes import PostgresScopeStore

    now = world.clock.now
    if isinstance(world.events, InMemoryEventLog):
        chats = InMemoryConversationStore(
            world.events, lambda ctx, bot: True, lambda ctx, scope: True
        )
        world.tasks.conversations = chats
    else:
        db = request.getfixturevalue("task_db")
        await PostgresScopeStore(db, world.events).roots(ALICE, now())
        chats = PostgresConversationStore(db, world.events)
    bot = await world.bot(ALICE, "chat")
    root = f"user:{ALICE.user_id}"
    first, other = [
        await chats.create(
            ALICE, ConversationDraft(world.id(), "direct", root, name, (bot,)), now()
        )
        for name in ("First", "Other")
    ]
    task = await world.tasks.create(
        ALICE, TaskDraft(world.id(), bot, "Chat", CREATOR, conversation_id=first.id), now()
    )
    (run,) = await TaskService(world.tasks, world.clock, world.id).fill(ALICE, bot)
    await world.tasks.transition(
        ALICE, task.id, Transition("waiting", "user", "Plan?"), None, now()
    )
    world.clock.advance(timedelta(seconds=1))
    for chat in (first, other, other):
        await chats.post(
            ALICE,
            MessageDraft(
                world.id(),
                chat.id,
                "user",
                ALICE.user_id,
                "user",
                [{"type": "text", "text": "private reply"}],
                "private reply",
            ),
            now(),
        )
    await world.tasks.transition(ALICE, task.id, Transition("running"), None, now())
    lease = await world.tasks.claim_run(ALICE, run.id, now())

    async def choice(chat):
        message_id = world.id()
        await chats.post(
            ALICE,
            MessageDraft(
                message_id,
                chat.id,
                "bot",
                bot,
                "assistant",
                [
                    {
                        "type": "choice",
                        "question_id": str(message_id),
                        "prompt": "private question",
                        "options": [{"id": "false", "label": "No"}],
                    }
                ],
                "private question",
                provenance={"routing": "ask"},
            ),
            now(),
        )
        return message_id

    current = await choice(first)
    await choice(other)
    answered = await choice(first)
    assert await chats.mark_answered(ALICE, answered, "false")
    facts = await world.tasks.wake_facts(ALICE, lease, now())
    assert facts.questions == (current,)
    assert "private question" not in str(facts)
    assert facts.changes == (("user.message", False, 1),)
    assert "private reply" not in repr(facts)


@pytest.mark.integration
async def test_finished_handoff_queues_one_durable_reply(
    task_db: Database, migrated_database: DatabaseUrls
) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(task_db, clock)
    world = World(
        PostgresTaskStore(task_db, events), PostgresBotStore(task_db, events), events, clock
    )
    bot = await world.bot(ALICE, "helper")
    reply = {"source": "bot_handoff", "reply_task_id": str(UUID(int=3990))}
    outcomes = {"done": reply, "failed": reply, "cancelled": reply, "plain": {}}
    ids = {}
    for name, created_by in outcomes.items():
        ids[name] = world.id()
        await world.tasks.create(ALICE, TaskDraft(ids[name], bot, name, created_by), clock.now())
        assert await world.tasks.start_next(ALICE, bot, world.id(), clock.now(), user_limit=10)
        await world.tasks.transition(
            ALICE, ids[name], Transition("done" if name == "plain" else name), None, clock.now()
        )
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        query = "FROM admin.jobs WHERE kind = 'handoff.finished' AND owner_id = %s"
        rows = conn.execute(f"SELECT payload->>'task_id' {query}", (ALICE.user_id,)).fetchall()
        conn.execute(f"DELETE {query}", (ALICE.user_id,))
    # Cancelling is the user's decision, so nobody is woken to carry on.
    assert {row[0] for row in rows} == {str(ids["done"]), str(ids["failed"])}


async def test_only_a_teams_first_task_can_be_marked_stopped(world: World) -> None:
    bot = await world.bot(ALICE, "lead")
    team, plain = world.id(), await world.task(ALICE, bot, "plain")
    created = {**CREATOR, "team": [str(bot)]}
    await world.tasks.create(ALICE, TaskDraft(team, bot, "team", created), world.clock.now())
    for ctx, key in ((BOB, team), (ALICE, plain), (ALICE, world.id())):
        with pytest.raises(TaskNotFound):
            await world.tasks.stop_team(ctx, key, world.clock.now())
    stopped = await world.tasks.stop_team(ALICE, team, world.clock.now())
    assert stopped.created_by == {**created, "team_stopped": True} and stopped.version == 2
    kept = await world.tasks.get(ALICE, team)
    assert kept is not None and kept.created_by == stopped.created_by


@pytest.mark.integration
async def test_every_end_and_every_long_wait_in_a_team_queues_a_look(
    task_db: Database, migrated_database: DatabaseUrls
) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(task_db, clock)
    world = World(
        PostgresTaskStore(task_db, events), PostgresBotStore(task_db, events), events, clock
    )
    bot, ids = await world.bot(ALICE, "member"), {}
    moves = {
        "done": Transition("done"),
        "cancelled": Transition("cancelled"),
        "device": Transition("waiting", "device", "offline"),
        "user": Transition("waiting", "user", "which one?"),
    }
    for name, move in moves.items():
        ids[name] = world.id()
        draft = TaskDraft(ids[name], bot, name, {"team": [str(bot)]})
        await world.tasks.create(ALICE, draft, clock.now())
        assert await world.tasks.start_next(ALICE, bot, world.id(), clock.now(), user_limit=10)
        await world.tasks.transition(ALICE, ids[name], move, None, clock.now())
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        query = "FROM admin.jobs WHERE kind = 'handoff.finished' AND owner_id = %s"
        rows = conn.execute(
            f"SELECT payload->>'task_id', run_after {query}", (ALICE.user_id,)
        ).fetchall()
        conn.execute(f"DELETE {query}", (ALICE.user_id,))
    due = {key: at - clock.now() for key, at in rows}
    assert set(due) == {str(ids[name]) for name in ("done", "cancelled", "device")}
    assert due[str(ids["device"])] == LATE_AFTER and due[str(ids["done"])] <= timedelta()
