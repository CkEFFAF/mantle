"""Copy the messages of a shared chat to everyone in it (m20 §4.1)."""

from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.substrate.conversations_protocol import (
    ConversationArchived,
    ConversationNotFound,
    ConversationStore,
    Message,
    MessageDraft,
    mentioned,
)
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.rooms_protocol import RoomMember, RoomNotFound, RoomStore, TenantOf

type Transaction = Callable[[TenantContext], AbstractAsyncContextManager[UnitOfWork]]
type Route = Callable[[TenantContext, UUID, UUID, UnitOfWork], Awaitable[None]]
"""Queue routing for a message in someone's own copy: tenant, conversation, message."""


def shared_content(message: Message) -> list[JsonObject]:
    """What other people may see. Attachments, references and tool calls stay with the sender."""
    if message.status == "redacted":
        return []
    kept: list[JsonObject] = [b for b in message.content if b.get("type") in ("text", "code")]
    if any(b.get("type") == "attachment" for b in message.content):
        kept.append(
            {"type": "notice", "level": "info", "text": "附件只有发送者能打开"},
        )
    return kept or [{"type": "notice", "level": "info", "text": "这条消息的内容只有发送者能看到"}]


class RoomRelay:
    def __init__(
        self,
        rooms: RoomStore,
        conversations: ConversationStore,
        transaction: Transaction,
        ids: IdSource,
        route: Route,
        tenant: TenantOf,
    ) -> None:
        self._rooms, self._conversations = rooms, conversations
        self._transaction, self._ids, self._route = transaction, ids, route
        self._tenant = tenant

    async def relay(self, ctx: TenantContext, message_id: UUID, now: datetime) -> int:
        """Returns how many copies were written. Safe to repeat."""
        message = await self._conversations.get_message(ctx, message_id)
        if message is None or "room_message" in message.provenance:
            return 0
        try:
            room = await self._rooms.room(ctx, message.conversation_id)
        except RoomNotFound:
            return 0
        me = next((m for m in room.people if m.user_id == ctx.user_id), None)
        if me is None or message.author_id is None:
            return 0
        author = me.name
        names = Counter(bot.name for person in room.people for bot in person.bots)
        if message.author_kind == "bot":
            author = next((b.name for b in me.bots if b.id == message.author_id), "Bot")
        reply = None
        if message.reply_to is not None:
            parent = await self._conversations.get_message(ctx, message.reply_to)
            if parent is not None:
                reply = UUID(str(parent.provenance.get("room_message", parent.id)))
        done = 0
        for target in await self._rooms.targets(ctx, message):
            callable_as = [(f"{target.name}/{bot.name}", bot.id) for bot in target.bots]
            # Everyone starts with the same bots; a bare name counts only while it is unique.
            callable_as += [(b.name, b.id) for b in target.bots if names[b.name] == 1]
            named = bool(mentioned(message.text, callable_as))
            done += await self._copy(message, target, me.name, author, reply, named, now)
        return done

    async def _copy(
        self,
        message: Message,
        target: RoomMember,
        owner: str,
        author: str,
        reply: UUID | None,
        named: bool,
        now: datetime,
    ) -> int:
        there = self._tenant(target.user_id)
        content = shared_content(message)
        draft = MessageDraft(
            self._ids(),
            target.conversation_id,
            message.author_kind,
            message.author_id,
            message.role,
            content,
            message.text,
            status=message.status,
            trust="untrusted",
            provenance={
                **origin("peer", f"message:{message.id}"),
                "room_message": str(message.id),
                "author_name": author,
                "author_of": owner,
            },
            via="internal",
        )
        try:
            async with self._transaction(there) as work:
                written = await self._conversations.mirror(
                    there, draft, now, reply_to_room=reply, work=work
                )
                if written is None:
                    return 0
                copy, new = written
                # Bots answer other people only where their owner allowed it, and only
                # when the message names one or replies to it.
                if new and target.bots_open and message.author_kind == "user":
                    if not named and copy.reply_to is not None:
                        parent = await self._conversations.get_message(
                            there, copy.reply_to, work=work
                        )
                        named = parent is not None and parent.author_id in {
                            bot.id for bot in target.bots
                        }
                    if named:
                        await self._route(there, target.conversation_id, copy.id, work)
        except (ConversationNotFound, ConversationArchived):  # They left meanwhile.
            return 0
        return 1
