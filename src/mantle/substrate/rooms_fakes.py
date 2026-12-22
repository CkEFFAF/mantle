"""In-memory group chats, behaving like ``rooms.PostgresRoomStore``."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .bots_protocol import BotStore
from .conversations_fakes import InMemoryConversationStore
from .conversations_protocol import Conversation, Message
from .rooms_protocol import (
    MAX_OPEN_INVITATIONS,
    MAX_PEOPLE,
    ChatInvitation,
    InvitationDraft,
    InvitationLimit,
    InvitationNotFound,
    PersonNotFound,
    Room,
    RoomBot,
    RoomMember,
    RoomNotFound,
    TenantOf,
    active,
    dump_members,
    host_of,
    read_members,
    with_member,
    without_member,
)


class InMemoryRoomStore:
    def __init__(
        self,
        conversations: InMemoryConversationStore,
        bots: BotStore,
        people: Mapping[UUID, str],
        tenant: TenantOf,
    ) -> None:
        self._tenant = tenant
        self._chats, self._bots, self._people = conversations, bots, people
        self._invitations: dict[UUID, tuple[UUID, UUID | None, bytes | None, ChatInvitation]] = {}
        self._misses: dict[tuple[UUID, datetime], int] = {}

    def _load(self, owner: UUID, conversation_id: UUID) -> Conversation:
        chat = self._chats._mine(self._tenant(owner), conversation_id)
        if chat is None or chat.kind == "quick":
            raise RoomNotFound
        return chat

    async def _me(self, ctx: TenantContext, chat: Conversation) -> RoomMember:
        name = self._people.get(ctx.user_id)
        if name is None:
            raise RoomNotFound
        bots = []
        for bot_id in chat.bot_ids:
            bot = await self._bots.get(ctx, bot_id)
            if bot is not None:
                bots.append(RoomBot(bot.id, bot.name, bot.avatar_color))
        mine = active(read_members(chat.members), ctx.user_id)
        if mine is None:
            if chat.members:
                raise RoomNotFound
            mine = RoomMember(ctx.user_id, name, "host", chat.id, chat.created_at)
        return replace(mine, name=name, bots=tuple(bots))

    async def _host(
        self, ctx: TenantContext, conversation_id: UUID
    ) -> tuple[RoomMember, Conversation]:
        mine = self._load(ctx.user_id, conversation_id)
        me = await self._me(ctx, mine)
        host = host_of(read_members(mine.members)) or me
        truth = self._load(host.user_id, host.conversation_id)
        entry = active(read_members(truth.members), ctx.user_id)
        if truth.members and (entry is None or entry.conversation_id != conversation_id):
            raise RoomNotFound
        return (me if entry is None else replace(entry, name=me.name, bots=me.bots)), truth

    def _put(self, owner: UUID, chat: Conversation) -> None:
        self._chats._conversations[chat.id] = (owner, chat)

    def _save(
        self,
        truth: Conversation,
        members: tuple[RoomMember, ...],
        now: datetime,
        *,
        gone: RoomMember | None = None,
    ) -> None:
        for person in (*(m for m in members if m.left_at is None), *([gone] if gone else [])):
            chat = self._load(person.user_id, person.conversation_id)
            closed = person is gone or truth.archived_at is not None
            self._put(
                person.user_id,
                replace(
                    chat,
                    members=dump_members(members),
                    title=truth.title or chat.title,
                    archived_at=(chat.archived_at or now) if closed else chat.archived_at,
                    version=chat.version + 1,
                    updated_at=now,
                ),
            )

    async def room(self, ctx: TenantContext, conversation_id: UUID) -> Room:
        chat = self._load(ctx.user_id, conversation_id)
        members = read_members(chat.members)
        if chat.archived_at is None or not members:
            members = with_member(members, await self._me(ctx, chat))
        return Room(chat, members)

    async def targets(self, ctx: TenantContext, message: Message) -> tuple[RoomMember, ...]:
        mine = self._load(ctx.user_id, message.conversation_id)
        host = host_of(read_members(mine.members))
        if host is None:
            return ()
        try:
            truth = self._load(host.user_id, host.conversation_id)
        except RoomNotFound:
            return ()
        people = read_members(truth.members)
        me = active(people, ctx.user_id)
        if truth.archived_at or me is None or me.conversation_id != message.conversation_id:
            return ()
        return tuple(m for m in people if m.left_at is None and m.user_id != ctx.user_id)

    async def set_open(
        self, ctx: TenantContext, conversation_id: UUID, bots_open: bool, now: datetime
    ) -> Room:
        me, truth = await self._host(ctx, conversation_id)
        members = with_member(read_members(truth.members), replace(me, bots_open=bots_open))
        self._save(truth, members, now)
        return await self.room(ctx, conversation_id)

    async def publish(
        self, ctx: TenantContext, conversation_id: UUID, now: datetime, *, reopen: bool = False
    ) -> None:
        me, truth = await self._host(ctx, conversation_id)
        if not truth.members:
            return
        members = with_member(read_members(truth.members), me)
        if reopen and me.role == "host":
            for person in members:
                if person.left_at is None:
                    chat = self._load(person.user_id, person.conversation_id)
                    self._put(person.user_id, replace(chat, archived_at=None))
        self._save(truth, members, now)

    async def remove(
        self, ctx: TenantContext, conversation_id: UUID, user_id: UUID, now: datetime
    ) -> None:
        me, truth = await self._host(ctx, conversation_id)
        members = read_members(truth.members)
        gone = active(members, user_id)
        if gone is None or gone.role == "host" or (me.role != "host" and user_id != ctx.user_id):
            raise RoomNotFound
        self._save(truth, without_member(members, user_id, now), now, gone=gone)

    @staticmethod
    def _usable(item: ChatInvitation, now: datetime) -> bool:
        return item.revoked_at is None and item.expires_at > now and item.uses < item.max_uses

    async def invite(
        self, ctx: TenantContext, draft: InvitationDraft, now: datetime
    ) -> ChatInvitation:
        chat = self._load(ctx.user_id, draft.conversation_id)
        me = await self._me(ctx, chat)
        if me.role != "host" or chat.archived_at is not None:
            raise RoomNotFound
        invitee: UUID | None = None
        if draft.username is not None:
            wanted = draft.username.lower()
            invitee = next((i for i, n in self._people.items() if n.lower() == wanted), None)
            if invitee is None or invitee == ctx.user_id:
                raise PersonNotFound
            if active(read_members(chat.members), invitee) is not None:
                raise InvitationLimit
            for key, (owner, who, code, item) in list(self._invitations.items()):
                if who == invitee and item.conversation_id == chat.id and not item.revoked_at:
                    self._invitations[key] = (owner, who, code, replace(item, revoked_at=now))
        if len(await self.invitations(ctx, chat.id, now)) >= MAX_OPEN_INVITATIONS:
            raise InvitationLimit
        item = ChatInvitation(
            draft.id,
            chat.id,
            chat.title or me.name,
            me.name,
            None if invitee is None else self._people[invitee],
            now,
            draft.expires_at,
            draft.max_uses,
            0,
        )
        self._invitations[draft.id] = (ctx.user_id, invitee, draft.code_hash, item)
        return item

    async def invitations(
        self, ctx: TenantContext, conversation_id: UUID, now: datetime
    ) -> list[ChatInvitation]:
        found = [
            item
            for owner, _, _, item in self._invitations.values()
            if owner == ctx.user_id
            and item.conversation_id == conversation_id
            and self._usable(item, now)
        ]
        return sorted(found, key=lambda item: item.id, reverse=True)

    async def revoke(self, ctx: TenantContext, invitation_id: UUID, now: datetime) -> None:
        owner, who, code, item = self._invitations.get(invitation_id, (None, None, None, None))
        if owner != ctx.user_id or item is None or item.revoked_at is not None:
            raise InvitationNotFound
        self._invitations[invitation_id] = (owner, who, code, replace(item, revoked_at=now))

    async def received(self, ctx: TenantContext, now: datetime) -> list[ChatInvitation]:
        found = [
            item
            for _, who, _, item in self._invitations.values()
            if who == ctx.user_id and self._usable(item, now)
        ]
        return sorted(found, key=lambda item: item.id, reverse=True)[:50]

    def _find(
        self, ctx: TenantContext, now: datetime, code: bytes | None, invitation_id: UUID | None
    ) -> UUID:
        window = (ctx.user_id, now.replace(minute=0, second=0, microsecond=0))
        if self._misses.get(window, 0) >= 20:
            raise InvitationLimit
        for key, (owner, who, digest, item) in self._invitations.items():
            named = key == invitation_id and who == ctx.user_id
            coded = code is not None and digest == code
            if (named or coded) and owner != ctx.user_id and self._usable(item, now):
                return key
        self._misses[window] = self._misses.get(window, 0) + 1
        raise InvitationNotFound

    async def decline(self, ctx: TenantContext, invitation_id: UUID, now: datetime) -> None:
        owner, who, code, item = self._invitations[self._find(ctx, now, None, invitation_id)]
        self._invitations[item.id] = (owner, who, code, replace(item, revoked_at=now))

    async def join(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        now: datetime,
        *,
        code_hash: bytes | None = None,
        invitation_id: UUID | None = None,
    ) -> UUID:
        key = self._find(ctx, now, code_hash, invitation_id)
        owner, who, code, item = self._invitations[key]
        truth = self._load(owner, item.conversation_id)
        if truth.archived_at is not None:
            raise InvitationNotFound
        members = read_members(truth.members) or (await self._me(self._tenant(owner), truth),)
        before = next((m for m in members if m.user_id == ctx.user_id), None)
        if before is not None and before.left_at is None:
            return before.conversation_id
        if sum(m.left_at is None for m in members) >= MAX_PEOPLE:
            raise InvitationLimit
        if before is not None:
            conversation_id = before.conversation_id
            chat = self._load(ctx.user_id, conversation_id)
            self._put(ctx.user_id, replace(chat, archived_at=None))
        else:
            self._put(
                ctx.user_id,
                Conversation(
                    conversation_id,
                    "group",
                    f"user:{ctx.user_id}",
                    truth.title,
                    [],
                    [],
                    None,
                    None,
                    1,
                    now,
                    now,
                ),
            )
        joined = RoomMember(ctx.user_id, self._people[ctx.user_id], "member", conversation_id, now)
        self._save(truth, with_member(members, joined), now)
        self._invitations[key] = (owner, who, code, replace(item, uses=item.uses + 1))
        return conversation_id
