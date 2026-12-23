"""Exercise the episode contract, queue hooks and evidence fences against PostgreSQL."""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from itertools import count
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.gateway.episode_jobs import episode_target
from mantle.memory.episodes import IDLE_FOR, EpisodeCutter, InvalidEpisodeOutput, topic_drafts
from mantle.models.embedding import QWEN
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
from mantle.substrate.database import Database
from mantle.substrate.episodes import PostgresEpisodeDiscovery, PostgresEpisodeStore
from mantle.substrate.episodes_fakes import InMemoryEpisodeStore
from mantle.substrate.episodes_protocol import (
    CLOSE_EPISODE,
    EpisodeBatch,
    EpisodeDraft,
    EpisodeEvidence,
    EpisodeNotIdle,
    EpisodeStore,
    EpisodeTarget,
    close_episode_job,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.memory_protocol import EMBED_MEMORY, Embedding
from mantle.substrate.memory_writer_protocol import WRITE_MEMORY
from mantle.substrate.protocol import InvalidUnitOfWork, Owner
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import Run, TaskChanges, TaskDraft, Transition

ALICE = TenantContext(UUID(int=55301))
BOB = TenantContext(UUID(int=55302))
CONVERSATION = UUID(int=55303)
FIRST = UUID(int=55304)
SECOND = UUID(int=55305)
SCOPE = f"user:{ALICE.user_id}"
TOPICS = json.dumps(
    {
        "episodes": [
            {"first": 1, "last": 1, "title": "检索实验", "summary": "比较模型的召回率。"},
            {"first": 2, "last": 2, "title": "Budget", "summary": "Review the vendor estimate."},
        ]
    },
    ensure_ascii=False,
)


@pytest.fixture
async def episode_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    db = await Database.open(migrated_database.app, min_size=1, max_size=3)
    try:
        yield db
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([ALICE.user_id, BOB.user_id],)
            for statement in (
                "DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.notifications WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.notification_settings WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.episodes WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.memory_items WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.summaries WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])",
            ):
                conn.execute(statement, owners)


@dataclass(frozen=True)
class World:
    store: EpisodeStore
    clock: FakeClock
    target: EpisodeTarget


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def episode_backend(request: pytest.FixtureRequest) -> Database | None:
    return request.getfixturevalue("episode_db") if request.param == "postgres" else None


async def _conversation(db: Database, clock: FakeClock) -> EpisodeTarget:
    store = PostgresConversationStore(db, PostgresEventLog(db, clock))
    await store.create(
        ALICE, ConversationDraft(CONVERSATION, "direct", SCOPE, "Fixture", ()), clock.now()
    )
    for message_id, text, trust in (
        (FIRST, "比较嵌入模型。", "trusted"),
        (SECOND, "Check the estimate.", "untrusted"),
    ):
        clock.advance(timedelta(seconds=1))
        await store.post(
            ALICE,
            MessageDraft(
                message_id,
                CONVERSATION,
                "user",
                ALICE.user_id,
                "user",
                [{"type": "text", "text": text}],
                text,
                trust=trust,
                provenance=origin("user", f"user:{ALICE.user_id}"),
            ),
            clock.now(),
        )
    return EpisodeTarget("conversation", CONVERSATION, 0, None, SECOND)


@pytest.fixture
async def episode_world(episode_backend: Database | None) -> World:
    clock = FakeClock(SystemClock().now())
    if episode_backend is not None:
        target = await _conversation(episode_backend, clock)
        return World(
            PostgresEpisodeStore(episode_backend, PostgresEventLog(episode_backend, clock)),
            clock,
            target,
        )
    target = EpisodeTarget("conversation", CONVERSATION, 0, None, SECOND)
    clock.advance(timedelta(seconds=2))
    batch = EpisodeBatch(
        target,
        Owner.user(ALICE.user_id),
        SCOPE,
        CONVERSATION,
        0,
        (
            EpisodeEvidence(
                FIRST, "user", "比较嵌入模型。", clock.now() - timedelta(seconds=1), "trusted"
            ),
            EpisodeEvidence(SECOND, "user", "Check the estimate.", clock.now(), "untrusted"),
        ),
    )
    return World(InMemoryEpisodeStore([batch]), clock, target)


async def test_topic_closure_is_atomic_idempotent_and_private(episode_world: World) -> None:
    world = episode_world
    assert await world.store.batch(ALICE, world.target, world.clock.now() - IDLE_FOR) is None
    world.clock.advance(IDLE_FOR + timedelta(seconds=1))
    cutoff = world.clock.now() - IDLE_FOR
    batch = await world.store.batch(ALICE, world.target, cutoff)
    assert batch is not None and [row.message_id for row in batch.evidence] == [FIRST, SECOND]
    assert await world.store.batch(BOB, world.target, cutoff) is None
    ids = count(55400)
    drafts = topic_drafts(TOPICS, batch, "internal", lambda: UUID(int=next(ids)))
    assert not await world.store.save_batch(BOB, batch, drafts, world.clock.now(), cutoff)
    contenders = await asyncio.gather(
        *(world.store.save_batch(ALICE, batch, drafts, world.clock.now(), cutoff) for _ in range(2))
    )
    assert sorted(map(len, contenders)) == [0, 2]
    first, second = next(value for value in contenders if value)
    assert (first.message_ids, first.trust, second.message_ids, second.trust) == (
        (FIRST,),
        "untrusted",
        (SECOND,),
        "untrusted",
    )
    assert await world.store.get(ALICE, first.id) == first
    assert await world.store.get(BOB, first.id) is None
    assert [item.id for item in await world.store.page(ALICE, scope=SCOPE, query="召回")] == [
        first.id
    ]
    assert [
        item.id for item in await world.store.page(ALICE, before=(second.ended_at, second.id))
    ] == [first.id]
    assert not await world.store.page(ALICE, scope_patterns=(f"user:{BOB.user_id}/**",))
    assert not await world.store.page(ALICE, scope_patterns=(SCOPE,), blocked_patterns=(SCOPE,))
    assert len(await world.store.page(ALICE, scope_patterns=(f"{SCOPE}/**",))) == 2
    assert not await world.store.page(
        ALICE, scope_patterns=(SCOPE,), blocked_patterns=(f"{SCOPE}/**",)
    )
    assert not await world.store.page(BOB)
    assert (await world.store.evidence(ALICE, first.id))[0].text == "比较嵌入模型。"
    assert not await world.store.evidence(BOB, first.id)
    vector = Embedding(QWEN, (1.0,) + (0.0,) * 1023)
    assert await world.store.waiting_embeddings(ALICE, QWEN) == 2
    assert not await world.store.store_embedding(BOB, first.id, vector, world.clock.now())
    assert await world.store.store_embedding(ALICE, first.id, vector, world.clock.now())
    assert await world.store.waiting_embeddings(ALICE, QWEN) == 1
    assert await world.store.waiting_embeddings(ALICE, "BAAI/bge-m3") == 2
    assert await world.store.waiting_embeddings(BOB, QWEN) == 0


@pytest.mark.parametrize(
    "raw", ("plain summary", '{"episodes":[{"first":2,"last":2,"title":"x","summary":"y"}]}')
)
async def test_cutter_rejects_outputs_that_lose_evidence(episode_world: World, raw: str) -> None:
    world = episode_world
    world.clock.advance(IDLE_FOR + timedelta(seconds=1))

    async def generate(_ctx, _batch, payload: str):
        assert [item["number"] for item in json.loads(payload)] == [1, 2]
        return raw, "internal"

    with pytest.raises(InvalidEpisodeOutput):
        await EpisodeCutter(world.store, generate, world.clock, lambda: UUID(int=55499)).close(
            ALICE, world.target
        )
    assert await world.store.page(ALICE) == []


@pytest.mark.integration
async def test_edited_evidence_invalidates_episode_and_old_embedding(episode_db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    target = await _conversation(episode_db, clock)
    store = PostgresEpisodeStore(episode_db, PostgresEventLog(episode_db, clock))
    clock.advance(IDLE_FOR + timedelta(seconds=1))
    cutoff = clock.now() - IDLE_FOR
    batch = await store.batch(ALICE, target, cutoff)
    assert batch is not None
    ids = count(55410)
    drafts = topic_drafts(TOPICS, batch, "internal", lambda: UUID(int=next(ids)))
    episode, following = await store.save_batch(ALICE, batch, drafts, clock.now(), cutoff)
    async with episode_db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            "UPDATE public.messages SET text = $2 WHERE id = $1", SECOND, "New material"
        )
    assert await store.get(ALICE, episode.id) is None
    assert await store.get(ALICE, following.id) is None
    assert not await store.save_batch(ALICE, batch, drafts, clock.now(), cutoff)
    assert not await store.store_embedding(ALICE, episode.id, Embedding(QWEN, (1.0,)), clock.now())
    owner, revised = next(
        pair
        for pair in await PostgresEpisodeDiscovery(episode_db).due(cutoff, 100)
        if pair[0] == ALICE.user_id
    )
    assert owner == ALICE.user_id and revised.revision == 1 and revised.after_id is None
    revised_batch = await store.batch(ALICE, revised, cutoff)
    assert revised_batch is not None
    assert [item.text for item in revised_batch.evidence] == ["比较嵌入模型。", "New material"]


@pytest.mark.integration
async def test_writer_counts_earlier_user_turns_across_episode_cuts(episode_db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    target = await _conversation(episode_db, clock)
    events = PostgresEventLog(episode_db, clock)
    episodes = PostgresEpisodeStore(episode_db, events)
    writer_jobs = PostgresJobQueue(episode_db, kinds=(WRITE_MEMORY,))
    clock.advance(IDLE_FOR + timedelta(seconds=1))
    cutoff = clock.now() - IDLE_FOR
    first = await episodes.batch(ALICE, target, cutoff)
    assert first is not None
    await episodes.save_batch(
        ALICE,
        first,
        [EpisodeDraft(UUID(int=95500), 0, 1, "Notes", "A", "internal")],
        clock.now(),
        cutoff,
    )
    assert await writer_jobs.claim("background", 1, 30, clock.now()) == []

    third = UUID(int=95501)
    await PostgresConversationStore(episode_db, events).post(
        ALICE,
        MessageDraft(
            third,
            CONVERSATION,
            "user",
            ALICE.user_id,
            "user",
            [{"type": "text", "text": "Add this to the report."}],
            "Add this to the report.",
        ),
        clock.now(),
    )
    clock.advance(IDLE_FOR + timedelta(seconds=1))
    cutoff = clock.now() - IDLE_FOR
    next_target = EpisodeTarget("conversation", CONVERSATION, 0, SECOND, third)
    next_batch = await episodes.batch(ALICE, next_target, cutoff)
    assert next_batch is not None and len(next_batch.evidence) == 1
    (episode,) = await episodes.save_batch(
        ALICE,
        next_batch,
        [EpisodeDraft(UUID(int=95502), 0, 0, "Report", "B", "internal")],
        clock.now(),
        cutoff,
    )
    (job,) = await writer_jobs.claim("background", 1, 30, clock.now())
    assert job.payload == {"episode_id": str(episode.id)}


async def _start_turn(
    tasks: PostgresTaskStore, bot_id: UUID, task_id: UUID, run_id: UUID, clock: FakeClock
) -> Run:
    await tasks.create(
        ALICE,
        TaskDraft(
            task_id,
            bot_id,
            "Task",
            {"kind": "user", "id": str(ALICE.user_id)},
            description="Prompt that may later be redacted.",
            scope_id=SCOPE,
            conversation_id=CONVERSATION,
        ),
        clock.now(),
    )
    run = await tasks.start_next(ALICE, bot_id, run_id, clock.now(), user_limit=3)
    assert run is not None
    return run


async def _post_turn_message(
    store: PostgresConversationStore,
    task_id: UUID,
    run_id: UUID,
    message_id: UUID,
    clock: FakeClock,
) -> None:
    text = f"Persisted message {message_id.int}"
    await store.post(
        ALICE,
        MessageDraft(
            message_id,
            CONVERSATION,
            "user",
            ALICE.user_id,
            "user",
            [{"type": "text", "text": text}],
            text,
            task_id=task_id,
            run_id=run_id,
        ),
        clock.now(),
    )


@pytest.mark.integration
async def test_episode_job_deferral_replaces_a_lease_and_keeps_failure_budget(
    episode_db: Database,
) -> None:
    clock = FakeClock(SystemClock().now())
    target = await _conversation(episode_db, clock)
    queue = PostgresJobQueue(episode_db, kinds=(CLOSE_EPISODE,))
    await queue.enqueue(close_episode_job(ALICE.user_id, target, clock.now()), clock.now())
    (first,) = await queue.claim("background", 2, 30, clock.now())
    with pytest.raises(InvalidUnitOfWork):
        await queue.defer_episode_job(BOB, first, clock.now(), clock.now() + timedelta(minutes=1))
    async with episode_db.tenant_transaction(BOB) as conn:
        assert not await conn.fetchval(
            "SELECT admin.defer_episode_job($1, $2, $3, $4)",
            first.id,
            first.attempts,
            clock.now(),
            clock.now() + timedelta(minutes=1),
        )
    assert await queue.defer_episode_job(
        ALICE, first, clock.now(), clock.now() + timedelta(minutes=1)
    )
    clock.advance(timedelta(minutes=1))
    (second,) = await queue.claim("background", 2, 30, clock.now())
    assert second.id != first.id and second.max_attempts == first.max_attempts
    assert episode_target(second) == target and not await queue.complete(first, clock.now())


@pytest.mark.integration
@pytest.mark.parametrize("agent_session", (False, True), ids=("native", "acp"))
async def test_terminal_runs_enqueue_an_episode_and_acp_waits_for_idle(
    episode_db: Database, agent_session: bool
) -> None:
    clock = FakeClock(SystemClock().now())
    await _conversation(episode_db, clock)
    events = PostgresEventLog(episode_db, clock)
    bots = PostgresBotStore(episode_db, events)
    bot = await bots.create(
        ALICE,
        BotDraft(UUID(int=55511), "episode", "Episode", "#345678", sample_template()),
        clock.now(),
    )
    tasks = PostgresTaskStore(episode_db, events, close_episodes=True)
    task_id = UUID(int=55512)
    run = await _start_turn(tasks, bot.id, task_id, UUID(int=55513), clock)
    conv = PostgresConversationStore(episode_db, events)
    message_id = UUID(int=55515)
    await _post_turn_message(conv, task_id, run.id, message_id, clock)
    if agent_session:
        await tasks.checkpoint(ALICE, run.id, {"acp_session": "device-session-1"}, None)
    await tasks.transition(
        ALICE,
        task_id,
        Transition("done", summary="The task is complete."),
        None,
        clock.now(),
        lease=run,
    )
    queue = PostgresJobQueue(episode_db, kinds=(CLOSE_EPISODE,))
    if agent_session:
        assert not await queue.claim("background", 1, 60, clock.now())
        clock.advance(IDLE_FOR)
    (job,) = await queue.claim("background", 1, 60, clock.now())
    expected = "agent_session" if agent_session else "run"
    target = episode_target(job)
    assert (target.kind, target.source_id) == (expected, run.id)
    episodes = PostgresEpisodeStore(episode_db, events)
    batch = await episodes.batch(ALICE, target, clock.now() - IDLE_FOR)
    assert batch is not None
    (episode,) = await episodes.save_batch(
        ALICE,
        batch,
        [
            EpisodeDraft(
                UUID(int=55514),
                0,
                len(batch.evidence) - 1,
                "Finished task",
                "The task is complete.",
                "internal",
            )
        ],
        clock.now(),
        clock.now() - IDLE_FOR,
    )
    assert (
        episode.source_kind == expected
        and await episodes.batch(ALICE, target, clock.now() - IDLE_FOR) is None
    )
    (embedding,) = await PostgresJobQueue(episode_db, kinds=(EMBED_MEMORY,)).claim(
        "interactive", 4, 60, clock.now()
    )
    assert embedding.payload == {"episode_id": str(episode.id)}
    assert episode.message_ids == (message_id,)
    assert episode.scope_id == bot.scope_id
    assert await queue.complete(job, clock.now())
    async with episode_db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            "UPDATE public.messages SET text = '', status = 'redacted' WHERE id = $1", message_id
        )
    assert await episodes.get(ALICE, episode.id) is None
    (rebuild,) = await queue.claim("background", 1, 60, clock.now())
    revised = episode_target(rebuild)
    assert revised.revision == 1
    assert not await episodes.batch(ALICE, revised, clock.now() - IDLE_FOR)


@pytest.mark.integration
async def test_acp_continuation_preserves_evidence_after_a_partial_idle_close(
    episode_db: Database,
) -> None:
    clock = FakeClock(SystemClock().now())
    await _conversation(episode_db, clock)
    events = PostgresEventLog(episode_db, clock)
    bots = PostgresBotStore(episode_db, events)
    conv = PostgresConversationStore(episode_db, events)
    tasks = PostgresTaskStore(episode_db, events, close_episodes=True)
    episodes = PostgresEpisodeStore(episode_db, events)
    bot = await bots.create(
        ALICE, BotDraft(UUID(int=55520), "acp", "ACP", "#345678", sample_template()), clock.now()
    )
    first_task, second_task = UUID(int=55521), UUID(int=55522)
    first = await _start_turn(tasks, bot.id, first_task, UUID(int=55523), clock)
    await tasks.checkpoint(ALICE, first.id, {"acp_session": "same-session"}, None)
    message_ids = [UUID(int=55700 + i) for i in range(50)]
    for message_id in message_ids[:-1]:
        await _post_turn_message(conv, first_task, first.id, message_id, clock)
    await tasks.transition(ALICE, first_task, Transition("done"), None, clock.now(), lease=first)
    clock.advance(IDLE_FOR + timedelta(seconds=1))
    target = EpisodeTarget("agent_session", first.id)
    cutoff = clock.now() - IDLE_FOR
    batch = await episodes.batch(ALICE, target, cutoff)
    assert batch is not None and len(batch.evidence) == 48
    (closed,) = await episodes.save_batch(
        ALICE,
        batch,
        (EpisodeDraft(UUID(int=55527), 0, 47, "Earlier", "Earlier turns", "internal"),),
        clock.now(),
        cutoff,
    )
    second = await _start_turn(tasks, bot.id, second_task, UUID(int=55524), clock)
    remaining = EpisodeTarget("agent_session", first.id, after_id=closed.message_ids[-1])
    assert await episodes.batch(ALICE, remaining, cutoff) is not None
    await tasks.checkpoint(ALICE, second.id, {"acp_pending_session": "same-session"}, None)
    with pytest.raises(EpisodeNotIdle):
        await episodes.batch(ALICE, remaining, cutoff)
    await tasks.checkpoint(ALICE, second.id, {"acp_session": "same-session"}, None)
    await _post_turn_message(conv, second_task, second.id, message_ids[-1], clock)
    await tasks.transition(ALICE, second_task, Transition("done"), None, clock.now(), lease=second)
    clock.advance(IDLE_FOR + timedelta(seconds=1))
    cutoff = clock.now() - IDLE_FOR
    assert not await episodes.batch(ALICE, remaining, cutoff)
    newest = await episodes.batch(ALICE, EpisodeTarget("agent_session", second.id), cutoff)
    assert newest is not None
    assert [item.message_id for item in newest.evidence] == message_ids[-2:]


@pytest.mark.integration
async def test_standalone_episode_uses_the_original_task_input(episode_db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    await _conversation(episode_db, clock)
    events = PostgresEventLog(episode_db, clock)
    bot = await PostgresBotStore(episode_db, events).create(
        ALICE,
        BotDraft(UUID(int=55570), "standalone", "Standalone", "#345678", sample_template()),
        clock.now(),
    )
    tasks = PostgresTaskStore(episode_db, events, close_episodes=True)
    task = await tasks.create(
        ALICE,
        TaskDraft(UUID(int=55571), bot.id, "Original title", {"kind": "user"}, scope_id=SCOPE),
        clock.now(),
    )
    run = await tasks.start_next(ALICE, bot.id, UUID(int=55572), clock.now(), user_limit=3)
    assert run is not None
    current = await tasks.get(ALICE, task.id)
    assert current is not None
    await tasks.update(ALICE, task.id, TaskChanges(title="New title"), current.version, clock.now())
    await tasks.transition(
        ALICE,
        task.id,
        Transition("done", summary="Result of the original task"),
        None,
        clock.now(),
        lease=run,
    )
    episodes = PostgresEpisodeStore(episode_db, events)
    batch = await episodes.batch(ALICE, EpisodeTarget("run", run.id), clock.now() - IDLE_FOR)
    assert batch is not None
    assert [(part.role, part.text) for part in batch.evidence] == [
        ("user", "Original title"),
        ("assistant", "Result of the original task"),
    ]


@pytest.mark.integration
async def test_first_large_message_keeps_all_its_content(episode_db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    old = await _conversation(episode_db, clock)
    text = "米" * 16_001 + "End of evidence"
    async with episode_db.tenant_transaction(ALICE) as conn:
        await conn.execute("UPDATE public.messages SET text = $2 WHERE id = $1", FIRST, text)
    clock.advance(IDLE_FOR + timedelta(seconds=1))
    store = PostgresEpisodeStore(episode_db, PostgresEventLog(episode_db, clock))
    source = EpisodeTarget("conversation", old.source_id, 1, None, SECOND)
    batch = await store.batch(ALICE, source, clock.now() - IDLE_FOR)
    assert batch is not None
    (message,) = batch.evidence
    assert message.message_id == FIRST and message.text == text
