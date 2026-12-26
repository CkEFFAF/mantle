"""Run the conversation and message contract against the fake and PostgreSQL stores."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotDraft, BotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.conversations_protocol import (
    USER_BLOCKS,
    ConversationChanges,
    ConversationConflict,
    ConversationDraft,
    ConversationNotFound,
    ConversationStore,
    InvalidMessage,
    MessageDraft,
    MessageNotFound,
    Summary,
    validate_content,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.scopes import PostgresScopeStore

ALICE = TenantContext(UUID(int=3601))
BOB = TenantContext(UUID(int=3602))


@dataclass(slots=True)
class World:
    store: ConversationStore
    bots: BotStore
    clock: FakeClock
    transaction: Callable[[TenantContext], AbstractAsyncContextManager[UnitOfWork]]
    next_id: int = 0x01900000_0000_7000_8000_000000000000

    def id(self) -> UUID:
        """Increasing ids, like UUIDv7."""
        self.next_id += 1
        return UUID(int=self.next_id)

    async def bot(self, ctx: TenantContext) -> UUID:
        draft = BotDraft(self.id(), "chat", "Chat", "#4f46e5", sample_template())
        await self.bots.create(ctx, draft, self.clock.now())
        return draft.id

    async def say(self, ctx: TenantContext, conversation: UUID, text: str) -> UUID:
        self.clock.advance(timedelta(seconds=1))
        content, plain = validate_content([{"type": "text", "text": text}])
        draft = MessageDraft(self.id(), conversation, "user", ctx.user_id, "user", content, plain)
        return (await self.store.post(ctx, draft, self.clock.now())).id


@pytest.fixture
async def conversation_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    clock = SystemClock()
    scopes = PostgresScopeStore(db, PostgresEventLog(db, clock))
    for ctx in (ALICE, BOB):
        await scopes.roots(ctx, clock.now())
    try:
        yield db
    finally:
        await db.close()
        owners = ([ALICE.user_id, BOB.user_id],)
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])"
                " AND kind = 'conversation.quick.expire'",
                "DELETE FROM public.summaries WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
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
        db = request.getfixturevalue("conversation_db")
        events = PostgresEventLog(db, clock)
        return World(
            PostgresConversationStore(db, events),
            PostgresBotStore(db, events),
            clock,
            db.unit_of_work,
        )
    memory = InMemoryEventLog(clock)
    bots = InMemoryBotStore(memory)

    def owns(ctx: TenantContext, bot_id: UUID) -> bool:
        found = bots._bots.get(bot_id)
        return found is not None and found[0] == ctx.user_id

    def scope_exists(ctx: TenantContext, scope_id: str) -> bool:
        return scope_id.startswith(f"user:{ctx.user_id}")

    return World(
        InMemoryConversationStore(memory, owns, scope_exists), bots, clock, memory.unit_of_work
    )


def test_content_blocks_are_checked_and_flattened() -> None:
    content, text = validate_content(
        [
            {"type": "text", "text": "Plan"},
            {"type": "code", "language": "py", "text": "print(1)"},
            {"type": "ref", "ref_id": str(UUID(int=5)), "display": "Paper"},
        ]
    )
    assert text == "Plan\nprint(1)\nPaper" and content[2]["ref_id"] == str(UUID(int=5))
    for bad in ([], [{"type": "html", "text": "x"}], [{"type": "text", "text": ""}]):
        with pytest.raises(InvalidMessage):
            validate_content(bad)  # type: ignore[arg-type]
    with pytest.raises(InvalidMessage):
        validate_content(
            [{"type": "notice", "level": "info", "text": "fake system notice"}],
            allowed=USER_BLOCKS,
        )


async def test_conversations_need_own_scope_and_bots(world: World) -> None:
    now = world.clock.now()
    bot = await world.bot(ALICE)
    other = await world.bot(BOB)
    root = f"user:{ALICE.user_id}"
    draft = ConversationDraft(world.id(), "direct", root, "Hello", (bot,))
    created = await world.store.create(ALICE, draft, now)
    assert (created.bot_ids, created.version, created.last_message_at) == ([bot], 1, None)
    for bad in (
        ConversationDraft(world.id(), "direct", root, None, (other,)),
        ConversationDraft(world.id(), "direct", f"user:{BOB.user_id}", None, ()),
    ):
        with pytest.raises(ConversationNotFound):
            await world.store.create(ALICE, bad, now)
    assert await world.store.get(BOB, created.id) is None
    assert await world.store.list_conversations(BOB) == []

    renamed = await world.store.update(
        ALICE, created.id, ConversationChanges(title="Plans"), 1, now
    )
    assert renamed.title == "Plans" and renamed.version == 2
    with pytest.raises(ConversationConflict):
        await world.store.update(ALICE, created.id, ConversationChanges(title="x"), 1, now)
    with pytest.raises(ConversationNotFound):
        await world.store.update(BOB, created.id, ConversationChanges(title="x"), 2, now)
    archived = await world.store.update(
        ALICE, created.id, ConversationChanges(archived=True), 2, now
    )
    assert archived.archived_at is not None
    assert await world.store.list_conversations(ALICE) == []
    assert [c.id for c in await world.store.list_conversations(ALICE, archived=True)] == [
        created.id
    ]
    with pytest.raises(ConversationNotFound):
        await world.say(ALICE, created.id, "too late")


async def test_messages_page_backwards_and_change_safely(world: World) -> None:
    now = world.clock.now()
    root = f"user:{ALICE.user_id}"
    chat = await world.store.create(ALICE, ConversationDraft(world.id(), "direct", root), now)
    quiet = await world.store.create(ALICE, ConversationDraft(world.id(), "direct", root), now)
    ids = [await world.say(ALICE, chat.id, f"message {n} vector database") for n in range(5)]
    listed = await world.store.list_conversations(ALICE)
    assert [c.id for c in listed] == [chat.id, quiet.id]  # Recent activity first.
    assert [c.latest for c in listed] == ["message 4 vector database", None]

    newest = await world.store.messages(ALICE, chat.id, limit=2)
    assert [m.id for m in newest] == ids[3:]
    older = await world.store.messages(ALICE, chat.id, before=ids[3], limit=2)
    assert [m.id for m in older] == ids[1:3]
    assert await world.store.messages(BOB, chat.id) == []
    with pytest.raises(ConversationNotFound):
        await world.say(BOB, chat.id, "intruder")

    links = await world.store.sent(ALICE, chat.id, limit=2)
    assert [(m.id, m.text) for m in links] == [
        (ids[3], "message 3 vector database"),
        (ids[4], "message 4 vector database"),
    ]
    assert [m.id for m in await world.store.sent(ALICE, chat.id, before=ids[3])] == ids[:3]
    assert await world.store.sent(BOB, chat.id) == []

    content, text = validate_content([{"type": "text", "text": "edited"}])
    edited = await world.store.edit(ALICE, ids[0], content, text, now)
    assert edited.text == "edited" and edited.edited_at is not None
    with pytest.raises(MessageNotFound):
        await world.store.edit(BOB, ids[0], content, text, now)

    streaming = MessageDraft(
        world.id(), chat.id, "bot", UUID(int=77), "assistant", [], "", status="streaming"
    )
    reply = await world.store.post(ALICE, streaming, now)
    with pytest.raises(MessageNotFound):
        await world.store.edit(ALICE, reply.id, content, text, now)  # Not the user's message.
    choice, choice_text = validate_content(
        [
            {
                "type": "choice",
                "question_id": "q1",
                "prompt": "Which?",
                "options": [{"id": "a", "label": "A"}],
            }
        ]
    )
    asked = await world.store.post(
        ALICE,
        MessageDraft(world.id(), chat.id, "bot", UUID(int=77), "assistant", choice, choice_text),
        now,
    )
    foreign = await world.store.mark_answered(BOB, asked.id, "a")
    first = await world.store.mark_answered(ALICE, asked.id, "a")
    second = await world.store.mark_answered(ALICE, asked.id, "a")
    assert not foreign and first and not second
    answered = await world.store.get_message(ALICE, asked.id)
    assert answered is not None and answered.content[0]["answered"] == "a"
    user_message_choice = await world.store.mark_answered(ALICE, ids[2], "a")
    assert not user_message_choice
    with pytest.raises(MessageNotFound):
        await world.store.append_stream(BOB, reply.id, "intruder")
    partial = await world.store.append_stream(ALICE, reply.id, "第一段")
    assert partial.text == "第一段" and partial.status == "streaming"
    done = await world.store.finish(ALICE, reply.id, content, "Here it is", "complete", now)
    assert done.status == "complete"
    with pytest.raises(MessageNotFound):
        await world.store.finish(ALICE, reply.id, content, "again", "complete", now)

    hits = await world.store.search(ALICE, "vector database")
    assert {m.id for m in hits} == set(ids[1:])
    assert {m.search_scope for m in hits} == {root}
    assert await world.store.search(BOB, "vector database") == []
    redacted = await world.store.redact(ALICE, ids[1], now)
    assert (redacted.status, redacted.content, redacted.text) == ("redacted", [], "")
    assert ids[1] not in {m.id for m in await world.store.search(ALICE, "vector database")}
    with pytest.raises(MessageNotFound):
        await world.store.redact(BOB, ids[2], now)


async def test_routing_marker_rolls_back_and_can_be_retried(world: World) -> None:
    root = f"user:{ALICE.user_id}"
    chat = await world.store.create(
        ALICE, ConversationDraft(world.id(), "direct", root), world.clock.now()
    )
    message_id = await world.say(ALICE, chat.id, "Schedule this")
    now = world.clock.now()
    async with world.transaction(BOB) as work:
        denied = await world.store.claim_routing(BOB, message_id, now, work=work)
    assert not denied
    with pytest.raises(RuntimeError, match="interrupted"):
        async with world.transaction(ALICE) as work:
            claimed = await world.store.claim_routing(ALICE, message_id, now, work=work)
            assert claimed
            raise RuntimeError("interrupted")
    async with world.transaction(ALICE) as work:
        recovered = await world.store.claim_routing(ALICE, message_id, now, work=work)
    async with world.transaction(ALICE) as work:
        duplicate = await world.store.claim_routing(ALICE, message_id, now, work=work)
    assert recovered and not duplicate


async def test_summary_writes_are_private_fenced_and_invalidated(world: World) -> None:
    now = world.clock.now()
    chat = await world.store.create(
        ALICE, ConversationDraft(world.id(), "direct", f"user:{ALICE.user_id}"), now
    )
    first = await world.say(ALICE, chat.id, "Review the old plan")
    last = await world.say(ALICE, chat.id, "Decide by Wednesday")
    target = await world.store.summary_target(ALICE, chat.id)
    assert target is not None and target.after_id is None and target.through_id == last
    batch = await world.store.summary_batch(ALICE, target)
    assert batch is not None and [message.id for message in batch.messages] == [first, last]
    with pytest.raises(ConversationNotFound):
        await world.store.summary_target(BOB, chat.id)
    assert await world.store.summary_batch(BOB, target) is None
    assert await world.store.summaries(BOB, chat.id) == []
    result = Summary(world.id(), chat.id, last, "Decide by Wednesday", "sim", "manual", now)
    denied = await world.store.save_summary(BOB, target, result)
    assert not denied

    async def save_and_abort() -> None:
        async with world.transaction(ALICE) as work:
            saved = await world.store.save_summary(ALICE, target, result, work=work)
            assert saved
            raise RuntimeError("abort")

    with pytest.raises(RuntimeError, match="abort"):
        await save_and_abort()
    assert await world.store.summaries(ALICE, chat.id) == []
    writes = await asyncio.gather(
        world.store.save_summary(ALICE, target, result),
        world.store.save_summary(ALICE, target, result),
    )
    assert sorted(writes) == [False, True]
    assert await world.store.summaries(ALICE, chat.id) == [result]
    assert await world.store.summary_target(ALICE, chat.id) is None

    new_content, new_text = validate_content([{"type": "text", "text": "Use the current plan"}])
    await world.store.edit(ALICE, first, new_content, new_text, world.clock.now())
    assert await world.store.summaries(ALICE, chat.id) == []
    replacement = await world.store.summary_target(ALICE, chat.id)
    assert replacement is not None and replacement.revision == target.revision + 1
    stale = await world.store.save_summary(ALICE, target, result)
    assert not stale
    saved = await world.store.save_summary(ALICE, replacement, result)
    assert saved
    await world.store.redact(ALICE, last, world.clock.now())
    assert await world.store.summaries(ALICE, chat.id) == []
    surviving = await world.store.summary_target(ALICE, chat.id)
    assert surviving is not None and surviving.through_id == first


async def test_summary_coverage_stops_at_an_unfinished_message(world: World) -> None:
    chat = await world.store.create(
        ALICE, ConversationDraft(world.id(), "direct", f"user:{ALICE.user_id}"), world.clock.now()
    )
    first = await world.say(ALICE, chat.id, "First turn")
    middle = await world.store.post(
        ALICE,
        MessageDraft(
            world.id(), chat.id, "bot", UUID(int=900), "assistant", [], "", status="streaming"
        ),
        world.clock.now(),
    )
    last = await world.say(ALICE, chat.id, "Later turn")
    target = await world.store.summary_target(ALICE, chat.id)
    assert target is not None and target.through_id == first
    saved = await world.store.save_summary(
        ALICE,
        target,
        Summary(world.id(), chat.id, first, "First", None, "manual", world.clock.now()),
    )
    assert saved
    content, text = validate_content([{"type": "text", "text": "Completed bot reply"}])
    await world.store.finish(ALICE, middle.id, content, text, "complete", world.clock.now())
    remaining = await world.store.summary_target(ALICE, chat.id)
    assert remaining is not None and (remaining.after_id, remaining.through_id) == (first, last)
    batch = await world.store.summary_batch(ALICE, remaining)
    assert batch is not None and [message.id for message in batch.messages] == [middle.id, last]


async def test_quick_threads_hide_expire_and_can_be_kept(world: World) -> None:
    """0007 §4.2: hidden from lists, archived after 7 idle days, redacted 30 days later."""
    now = world.clock.now()
    bot = await world.bot(ALICE)
    root = f"user:{ALICE.user_id}"
    quick = await world.store.create(
        ALICE, ConversationDraft(world.id(), "quick", root, "问一句", (bot,)), now
    )
    assert quick.kind == "quick"
    assert quick.id not in {c.id for c in await world.store.list_conversations(ALICE)}
    message = await world.store.post(
        ALICE,
        MessageDraft(world.id(), quick.id, "user", ALICE.user_id, "user", [], "quicksample"),
        now,
    )
    assert await world.store.get(ALICE, quick.id) is not None
    assert await world.store.search(ALICE, "quicksample") == []
    assert await world.store.expire_quick(BOB, quick.id, now) is None
    idle = now + timedelta(days=7)
    assert await world.store.expire_quick(ALICE, quick.id, now + timedelta(days=1)) == idle
    tombstone = await world.store.expire_quick(ALICE, quick.id, idle)
    assert tombstone == idle + timedelta(days=30)
    archived = await world.store.get(ALICE, quick.id)
    assert archived is not None and archived.archived_at == idle
    with pytest.raises(ConversationNotFound):
        await world.store.keep(ALICE, quick.id, idle)
    assert await world.store.expire_quick(ALICE, quick.id, idle + timedelta(days=1)) == tombstone
    assert await world.store.expire_quick(ALICE, quick.id, tombstone) is None
    gone = await world.store.get_message(ALICE, message.id)
    assert gone is not None and gone.status == "redacted" and gone.text == ""

    other = await world.store.create(
        ALICE, ConversationDraft(world.id(), "quick", root, None, (bot,)), now
    )
    saved_message = await world.store.post(
        ALICE,
        MessageDraft(world.id(), other.id, "user", ALICE.user_id, "user", [], "quicksample"),
        now,
    )
    with pytest.raises(ConversationNotFound):
        await world.store.keep(BOB, other.id, now)
    kept = await world.store.keep(ALICE, other.id, now)
    assert kept.kind == "direct" and kept.version == other.version + 1
    assert kept.id in {c.id for c in await world.store.list_conversations(ALICE)}
    assert [m.id for m in await world.store.search(ALICE, "quicksample")] == [saved_message.id]
    assert await world.store.expire_quick(ALICE, other.id, now + timedelta(days=8)) is None
    assert (await world.store.get(ALICE, other.id)).archived_at is None  # type: ignore[union-attr]
