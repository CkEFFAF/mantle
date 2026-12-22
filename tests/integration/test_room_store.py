"""Shared chats: the store contract on both implementations, and the message relay on top."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.convo.rooms import RoomRelay
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotDraft, BotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.conversations_protocol import (
    ConversationChanges,
    ConversationDraft,
    ConversationStore,
    Message,
    MessageDraft,
    mentioned,
    validate_content,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.rooms import PostgresRoomStore
from mantle.substrate.rooms_fakes import InMemoryRoomStore
from mantle.substrate.rooms_protocol import (
    InvitationDraft,
    InvitationLimit,
    InvitationNotFound,
    PersonNotFound,
    RoomNotFound,
    RoomStore,
)
from mantle.substrate.scopes import PostgresScopeStore

ALICE, BOB, CAROL = (TenantContext(UUID(int=n)) for n in (9801, 9802, 9803))
PEOPLE = {ALICE.user_id: "r98_alice", BOB.user_id: "r98_bob", CAROL.user_id: "r98_carol"}


@dataclass(slots=True)
class World:
    rooms: RoomStore
    chats: ConversationStore
    bots: BotStore
    clock: FakeClock
    transaction: Callable[[TenantContext], AbstractAsyncContextManager[UnitOfWork]]
    routed: list[tuple[UUID, UUID]] = field(default_factory=list)
    next_id: int = 0x01900000_0000_7000_8000_000000980000

    def id(self) -> UUID:
        self.next_id += 1
        return UUID(int=self.next_id)

    async def bot(self, ctx: TenantContext, name: str) -> UUID:
        draft = BotDraft(self.id(), f"b{self.next_id % 10000}", name, "#4f46e5", sample_template())
        await self.bots.create(ctx, draft, self.clock.now())
        return draft.id

    async def chat(self, *bots: UUID) -> UUID:
        draft = ConversationDraft(self.id(), "group", f"user:{ALICE.user_id}", "论文讨论", bots)
        return (await self.chats.create(ALICE, draft, self.clock.now())).id

    def draft(self, chat: UUID, username: str | None = None, *, uses: int = 1) -> InvitationDraft:
        code = None if username else self.next_id.to_bytes(32, "big")
        later = self.clock.now() + timedelta(days=1)
        return InvitationDraft(self.id(), chat, later, uses, username, code)

    async def bring(self, ctx: TenantContext, chat: UUID) -> UUID:
        invited = await self.rooms.invite(
            ALICE, self.draft(chat, PEOPLE[ctx.user_id]), self.clock.now()
        )
        return await self.rooms.join(ctx, self.id(), self.clock.now(), invitation_id=invited.id)

    async def add_bots(self, ctx: TenantContext, chat: UUID, *bots: UUID) -> None:
        found = await self.chats.get(ctx, chat)
        assert found is not None
        await self.chats.update(
            ctx, chat, ConversationChanges(bot_ids=bots), found.version, self.clock.now()
        )
        await self.rooms.publish(ctx, chat, self.clock.now())

    async def say(
        self,
        ctx: TenantContext,
        chat: UUID,
        text: str,
        *,
        bot: UUID | None = None,
        reply_to: UUID | None = None,
    ) -> Message:
        self.clock.advance(timedelta(seconds=1))
        content, plain = validate_content([{"type": "text", "text": text}])
        draft = MessageDraft(
            self.id(),
            chat,
            "user" if bot is None else "bot",
            bot or ctx.user_id,
            "user" if bot is None else "assistant",
            content,
            plain,
            reply_to=reply_to,
        )
        return await self.chats.post(ctx, draft, self.clock.now())

    async def relay(self, ctx: TenantContext, message: UUID) -> int:
        async def route(there: TenantContext, _: UUID, copy: UUID, work: UnitOfWork) -> None:
            self.routed.append((there.user_id, copy))

        relay = RoomRelay(self.rooms, self.chats, self.transaction, self.id, route, TenantContext)
        return await relay.relay(ctx, message, self.clock.now())

    async def texts(self, ctx: TenantContext, chat: UUID) -> list[str]:
        return [m.text for m in await self.chats.messages(ctx, chat, limit=50)]


@pytest.fixture
async def room_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    users = list(PEOPLE)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for user, name in PEOPLE.items():
            conn.execute(
                "INSERT INTO auth.users (id, username, email, password_hash, status, created_at)"
                " VALUES (%s, %s, %s, 'fixture-only', 'active', CURRENT_TIMESTAMP)",
                (user, name, f"{name}@example.test"),
            )
    db = await Database.open(migrated_database.app, min_size=1, max_size=4)
    clock = SystemClock()
    for user in users:
        scopes = PostgresScopeStore(db, PostgresEventLog(db, clock))
        await scopes.roots(TenantContext(user), clock.now())
    try:
        yield db
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.chat_invitations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM auth.users WHERE id = ANY(%s::uuid[])",
            ):
                conn.execute(statement, (users,))
            conn.execute("DELETE FROM auth.rate_buckets WHERE key LIKE 'chat:invite:%'")


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def world(request: pytest.FixtureRequest) -> World:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("room_db")
        events = PostgresEventLog(db, clock)
        return World(
            PostgresRoomStore(db, events, TenantContext),
            PostgresConversationStore(db, events),
            PostgresBotStore(db, events),
            clock,
            lambda ctx: db.unit_of_work(ctx, None),
        )
    memory = InMemoryEventLog(clock)
    bots = InMemoryBotStore(memory)

    def owns(ctx: TenantContext, bot_id: UUID) -> bool:
        found = bots._bots.get(bot_id)
        return found is not None and found[0] == ctx.user_id

    chats = InMemoryConversationStore(
        memory, owns, lambda ctx, scope: scope.startswith(f"user:{ctx.user_id}")
    )
    return World(
        InMemoryRoomStore(chats, bots, PEOPLE, TenantContext),
        chats,
        bots,
        clock,
        memory.unit_of_work,
    )


async def test_inviting_someone_by_name(world: World) -> None:
    chat = await world.chat(await world.bot(ALICE, "研究伙伴"))
    alone = await world.rooms.room(ALICE, chat)
    assert [(p.name, p.role) for p in alone.people] == [("r98_alice", "host")]
    assert [b.name for b in alone.people[0].bots] == ["研究伙伴"]
    assert not alone.conversation.shared

    now = world.clock.now()
    with pytest.raises(PersonNotFound):
        await world.rooms.invite(ALICE, world.draft(chat, "r98_nobody"), now)
    with pytest.raises(PersonNotFound):
        await world.rooms.invite(ALICE, world.draft(chat, "r98_alice"), now)
    invited = await world.rooms.invite(ALICE, world.draft(chat, "R98_Bob"), now)
    assert (invited.title, invited.host_name, invited.invitee_name) == (
        "论文讨论",
        "r98_alice",
        "r98_bob",
    )
    assert [i.id for i in await world.rooms.received(BOB, now)] == [invited.id]
    assert await world.rooms.received(CAROL, now) == []
    assert await world.rooms.invitations(BOB, chat, now) == []
    with pytest.raises(InvitationNotFound):
        await world.rooms.join(CAROL, world.id(), now, invitation_id=invited.id)

    copy = await world.rooms.join(BOB, world.id(), now, invitation_id=invited.id)
    assert await world.rooms.received(BOB, now) == []
    assert await world.rooms.invitations(ALICE, chat, now) == []
    for ctx, mine in ((ALICE, chat), (BOB, copy)):
        room = await world.rooms.room(ctx, mine)
        assert [(p.name, p.role) for p in room.people] == [
            ("r98_alice", "host"),
            ("r98_bob", "member"),
        ]
        assert room.conversation.shared and room.conversation.title == "论文讨论"
    assert await world.chats.get(BOB, chat) is None
    with pytest.raises(RoomNotFound):
        await world.rooms.room(CAROL, chat)
    with pytest.raises(InvitationLimit):
        await world.rooms.invite(ALICE, world.draft(chat, "r98_bob"), now)
    with pytest.raises(RoomNotFound):  # Only the host invites.
        await world.rooms.invite(BOB, world.draft(copy, "r98_carol"), now)


async def test_codes_expire_run_out_and_can_be_taken_back(world: World) -> None:
    chat, now = await world.chat(), world.clock.now()
    draft = world.draft(chat)
    await world.rooms.invite(ALICE, draft, now)
    copy = await world.rooms.join(BOB, world.id(), now, code_hash=draft.code_hash)
    with pytest.raises(InvitationNotFound):  # Used up.
        await world.rooms.join(CAROL, world.id(), now, code_hash=draft.code_hash)

    twice = world.draft(chat, uses=2)
    await world.rooms.invite(ALICE, twice, now)
    # Someone already here opens their chat and does not use up a place.
    assert await world.rooms.join(BOB, world.id(), now, code_hash=twice.code_hash) == copy
    assert (await world.rooms.invitations(ALICE, chat, now))[0].uses == 0
    with pytest.raises(InvitationNotFound):
        await world.rooms.join(CAROL, world.id(), twice.expires_at, code_hash=twice.code_hash)
    with pytest.raises(InvitationNotFound):
        await world.rooms.revoke(BOB, twice.id, now)
    await world.rooms.revoke(ALICE, twice.id, now)
    with pytest.raises(InvitationNotFound):
        await world.rooms.join(CAROL, world.id(), now, code_hash=twice.code_hash)

    named = await world.rooms.invite(ALICE, world.draft(chat, "r98_carol"), now)
    with pytest.raises(InvitationNotFound):
        await world.rooms.decline(BOB, named.id, now)
    await world.rooms.decline(CAROL, named.id, now)
    assert await world.rooms.received(CAROL, now) == []


async def test_guessing_codes_is_limited(world: World) -> None:
    for _ in range(20):
        with pytest.raises(InvitationNotFound):
            await world.rooms.join(BOB, world.id(), world.clock.now(), code_hash=b"x" * 32)
    with pytest.raises(InvitationLimit):
        await world.rooms.join(BOB, world.id(), world.clock.now(), code_hash=b"x" * 32)


async def test_messages_reach_everyone_once(world: World) -> None:
    helper = await world.bot(ALICE, "研究伙伴")
    chat = await world.chat(helper)
    bob, carol = await world.bring(BOB, chat), await world.bring(CAROL, chat)

    first = await world.say(ALICE, chat, "看下这篇")
    assert await world.relay(ALICE, first.id) == 2
    assert await world.relay(ALICE, first.id) == 2  # A repeated job adds nothing.
    assert await world.texts(BOB, bob) == ["看下这篇"] == await world.texts(CAROL, carol)
    [seen] = await world.chats.messages(BOB, bob, limit=5)
    assert (seen.author_kind, seen.author_id, seen.trust) == ("user", ALICE.user_id, "untrusted")
    assert seen.provenance["author_name"] == "r98_alice"
    assert await world.relay(BOB, seen.id) == 0  # Copies do not travel on.

    answer = await world.say(BOB, bob, "我看过", reply_to=seen.id)
    assert await world.relay(BOB, answer.id) == 2
    [_, back] = sorted(await world.chats.messages(ALICE, chat, limit=5), key=lambda m: m.id)
    assert back.reply_to == first.id and back.provenance["author_name"] == "r98_bob"
    [_, there] = sorted(await world.chats.messages(CAROL, carol, limit=5), key=lambda m: m.id)
    assert there.reply_to != first.id and there.reply_to is not None

    reply = await world.say(ALICE, chat, "结论是…", bot=helper)
    await world.relay(ALICE, reply.id)
    copy = max(await world.chats.messages(BOB, bob, limit=5), key=lambda m: m.id)
    assert copy.author_kind == "bot" and copy.provenance["author_name"] == "研究伙伴"
    assert copy.provenance["author_of"] == "r98_alice"

    content, plain = validate_content([{"type": "text", "text": "看下那篇"}])
    await world.chats.edit(ALICE, first.id, content, plain, world.clock.now())
    await world.relay(ALICE, first.id)
    assert "看下那篇" in await world.texts(BOB, bob)
    await world.chats.redact(ALICE, first.id, world.clock.now())
    await world.relay(ALICE, first.id)
    gone = await world.chats.get_message(BOB, seen.id)
    assert gone is not None and gone.status == "redacted" and gone.text == ""


async def test_other_peoples_bots_answer_only_when_open_and_named(world: World) -> None:
    mine, theirs = await world.bot(ALICE, "研究伙伴"), await world.bot(BOB, "研究伙伴")
    writer = await world.bot(BOB, "写作助手")
    chat = await world.chat(mine)
    bob = await world.bring(BOB, chat)
    await world.add_bots(BOB, bob, theirs, writer)
    room = await world.rooms.room(ALICE, chat)
    assert [b.name for b in room.people[1].bots] == ["研究伙伴", "写作助手"]

    async def routed(text: str, reply_to: UUID | None = None) -> bool:
        world.routed.clear()
        message = await world.say(ALICE, chat, text, reply_to=reply_to)
        await world.relay(ALICE, message.id)
        return bool(world.routed)

    assert not await routed("@写作助手 改一下摘要")
    opened = await world.rooms.set_open(BOB, bob, True, world.clock.now())
    assert next(p for p in opened.people if p.name == "r98_bob").bots_open
    assert (await world.rooms.room(ALICE, chat)).people[1].bots_open
    assert await routed("@写作助手改一下摘要")
    assert not await routed("大家觉得呢")
    # Both people have a 研究伙伴, so the bare name means the speaker's own.
    assert not await routed("@研究伙伴 查一下")
    assert await routed("@r98_bob/研究伙伴 查一下")

    said = await world.say(BOB, bob, "改好了", bot=writer)
    await world.relay(BOB, said.id)
    copy = max(await world.chats.messages(ALICE, chat, limit=9), key=lambda m: m.id)
    assert copy.text == "改好了"
    assert await routed("再短一点", reply_to=copy.id)


async def test_leaving_and_removing(world: World) -> None:
    chat = await world.chat()
    bob, carol = await world.bring(BOB, chat), await world.bring(CAROL, chat)
    now = world.clock.now()
    with pytest.raises(RoomNotFound):
        await world.rooms.remove(BOB, bob, CAROL.user_id, now)
    with pytest.raises(RoomNotFound):  # The host closes the chat instead of leaving it.
        await world.rooms.remove(ALICE, chat, ALICE.user_id, now)
    await world.rooms.remove(BOB, bob, BOB.user_id, now)
    await world.rooms.remove(ALICE, chat, CAROL.user_id, now)
    for ctx, copy in ((BOB, bob), (CAROL, carol)):
        found = await world.chats.get(ctx, copy)
        assert found is not None and found.archived_at is not None
        with pytest.raises(RoomNotFound):
            await world.rooms.set_open(ctx, copy, True, now)
    assert [p.name for p in (await world.rooms.room(ALICE, chat)).people] == ["r98_alice"]
    late = await world.say(ALICE, chat, "只剩我了")
    assert await world.relay(ALICE, late.id) == 0

    assert await world.bring(BOB, chat) == bob  # The old copy continues.
    back = await world.chats.get(BOB, bob)
    assert back is not None and back.archived_at is None and back.shared


async def test_the_host_renames_and_closes_for_everyone(world: World) -> None:
    chat = await world.chat()
    bob = await world.bring(BOB, chat)

    async def change(changes: ConversationChanges, *, reopen: bool = False) -> None:
        found = await world.chats.get(ALICE, chat)
        assert found is not None
        await world.chats.update(ALICE, chat, changes, found.version, world.clock.now())
        await world.rooms.publish(ALICE, chat, world.clock.now(), reopen=reopen)

    await change(ConversationChanges(title="新名字"))
    copy = await world.chats.get(BOB, bob)
    assert copy is not None and copy.title == "新名字"
    await change(ConversationChanges(archived=True))
    copy = await world.chats.get(BOB, bob)
    assert copy is not None and copy.archived_at is not None
    await change(ConversationChanges(archived=False), reopen=True)
    copy = await world.chats.get(BOB, bob)
    assert copy is not None and copy.archived_at is None


async def test_two_people_joining_at_once_are_both_listed(world: World) -> None:
    chat, now = await world.chat(), world.clock.now()
    draft = world.draft(chat, uses=5)
    await world.rooms.invite(ALICE, draft, now)
    await asyncio.gather(
        *(world.rooms.join(ctx, world.id(), now, code_hash=draft.code_hash) for ctx in (BOB, CAROL))
    )
    names = {p.name for p in (await world.rooms.room(ALICE, chat)).people}
    assert names == set(PEOPLE.values())


def test_mentions_read_chinese_names_and_prefer_the_longest() -> None:
    names = [("研究", 1), ("研究伙伴", 2), ("Ann", 3), ("bob/研究伙伴", 4)]
    assert mentioned("@研究伙伴帮我看看", names) == [2]
    assert mentioned("＠研究 和 @ann, 你们看", names) == [1, 3]
    assert mentioned("@Anna 不是 Ann", names) == []
    assert mentioned("@bob/研究伙伴 你来", names) == [4]
