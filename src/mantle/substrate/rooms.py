"""PostgreSQL group chats shared between accounts (m20 §4.1).

One transaction updates every copy. It claims one account at a time, so row-level security
still applies to each write; the host's row is always locked first.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .conversations import _CONVERSATION, _ROOT, _conversation
from .conversations_protocol import (
    Conversation,
    Message,
    conversation_event,
)
from .database import Connection, Database
from .events import PostgresEventLog
from .registry import tenant_query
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

_GET = f"SELECT {_CONVERSATION} FROM public.conversations WHERE id = $1 AND kind <> 'quick'"
_LOCK = _GET + " FOR UPDATE"
_BOTS = """
    SELECT b.id, b.name, b.avatar_color FROM pg_catalog.unnest($1::uuid[]) WITH ORDINALITY AS w(id, n)
    JOIN public.bots AS b ON b.id = w.id ORDER BY w.n
"""
_PERSON = "SELECT user_id, username FROM public.mantle_chat_user($1, $2)"
_SAVE = f"""
    UPDATE public.conversations SET members = $2, title = COALESCE($3, title),
      archived_at = CASE WHEN $4 THEN COALESCE(archived_at, $5) ELSE archived_at END,
      summary_revision = summary_revision + CASE WHEN $4 AND archived_at IS NULL THEN 1 ELSE 0 END,
      version = version + 1, updated_at = $5
    WHERE id = $1 RETURNING {_CONVERSATION}
"""
_REOPEN = """
    UPDATE public.conversations SET archived_at = NULL, summary_revision = summary_revision + 1
    WHERE id = $1 AND archived_at IS NOT NULL
"""
_COPY = """
    INSERT INTO public.conversations (
      id, owner_kind, owner_id, kind, scope_id, title, bot_ids, created_at, updated_at
    ) VALUES ($1, 'user', $2, 'group', $3, $4, '{}', $5, $5)
"""
_INVITATION = """id, conversation_id, title, host_name, invitee_name, created_at, expires_at,
      max_uses, uses, revoked_at"""
_USABLE = "revoked_at IS NULL AND expires_at > $2 AND uses < max_uses"
_INVITE = f"""
    INSERT INTO public.chat_invitations (
      id, owner_kind, owner_id, conversation_id, code_hash, invitee_id, invitee_name,
      host_name, title, created_at, expires_at, max_uses
    ) VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
    RETURNING {_INVITATION}
"""
_INVITATIONS = f"""
    SELECT {_INVITATION} FROM public.chat_invitations
    WHERE conversation_id = $1 AND {_USABLE} AND owner_id = $3 ORDER BY id DESC
"""
_RECEIVED = f"""
    SELECT {_INVITATION} FROM public.chat_invitations
    WHERE invitee_id = $1 AND {_USABLE} ORDER BY id DESC LIMIT 50
"""
_REVOKE = """
    UPDATE public.chat_invitations SET revoked_at = $2
    WHERE id = $1 AND owner_id = $3 AND revoked_at IS NULL RETURNING id
"""
_REPLACE_INVITE = """
    UPDATE public.chat_invitations SET revoked_at = $3
    WHERE conversation_id = $1 AND invitee_id = $2 AND revoked_at IS NULL
"""
_CLAIM = "SELECT * FROM public.mantle_claim_chat_invitation($1, $2, $3, $4, $5)"


class _AlreadyIn(Exception):
    def __init__(self, conversation_id: UUID) -> None:
        self.conversation_id = conversation_id


def _invitation(row: asyncpg.Record) -> ChatInvitation:
    return ChatInvitation(**dict(row))


class PostgresRoomStore:
    def __init__(self, database: Database, events: PostgresEventLog, tenant: TenantOf) -> None:
        self._database = database
        self._events = events
        self._tenant = tenant

    # Reading --------------------------------------------------------------------------

    async def _me(
        self, conn: Connection, ctx: TenantContext, conversation: Conversation
    ) -> RoomMember:
        """The caller's entry as it should be now: current name and bots."""
        person = await conn.fetchrow(_PERSON, None, ctx.user_id)
        if person is None:
            raise RoomNotFound
        bots = tuple(
            RoomBot(row["id"], row["name"], row["avatar_color"] or "")
            for row in await conn.fetch(_BOTS, conversation.bot_ids)
        )
        mine = active(read_members(conversation.members), ctx.user_id)
        if mine is None:
            if conversation.members:
                raise RoomNotFound
            mine = RoomMember(
                ctx.user_id, person["username"], "host", conversation.id, conversation.created_at
            )
        return replace(mine, name=person["username"], bots=bots)

    async def _load(
        self, conn: Connection, conversation_id: UUID, *, lock: bool = False
    ) -> Conversation:
        row = await conn.fetchrow(_LOCK if lock else _GET, conversation_id)
        if row is None:
            raise RoomNotFound
        return _conversation(row)

    @tenant_query
    async def room(self, ctx: TenantContext, conversation_id: UUID) -> Room:
        async with self._database.tenant_transaction(ctx) as conn:
            conversation = await self._load(conn, conversation_id)
            members = read_members(conversation.members)
            if conversation.archived_at is None or not members:
                members = with_member(members, await self._me(conn, ctx, conversation))
        return Room(conversation, members)

    @tenant_query
    async def targets(self, ctx: TenantContext, message: Message) -> tuple[RoomMember, ...]:
        async with self._database.unscoped_transaction() as conn:
            async with self._database.claimed_user(conn, ctx.user_id):
                mine = await self._load(conn, message.conversation_id)
            host = host_of(read_members(mine.members))
            if host is None:
                return ()
            async with self._database.claimed_user(conn, host.user_id):
                truth = await conn.fetchrow(_GET, host.conversation_id)
        if truth is None or truth["archived_at"] is not None:
            return ()
        people = read_members(_conversation(truth).members)
        me = active(people, ctx.user_id)
        if me is None or me.conversation_id != message.conversation_id:
            return ()
        return tuple(m for m in people if m.left_at is None and m.user_id != ctx.user_id)

    # Changing the member list ---------------------------------------------------------

    @asynccontextmanager
    async def _host(
        self, conn: Connection, ctx: TenantContext, conversation_id: UUID
    ) -> AsyncIterator[tuple[RoomMember, Conversation]]:
        """Lock the host's copy of a chat the caller is in."""
        async with self._database.claimed_user(conn, ctx.user_id):
            mine = await self._load(conn, conversation_id)
            me = await self._me(conn, ctx, mine)
        host = host_of(read_members(mine.members)) or me
        async with self._database.claimed_user(conn, host.user_id):
            truth = await self._load(conn, host.conversation_id, lock=True)
        entry = active(read_members(truth.members), ctx.user_id)
        if truth.members and (entry is None or entry.conversation_id != conversation_id):
            raise RoomNotFound
        if entry is not None:
            me = replace(entry, name=me.name, bots=me.bots)
        yield me, truth

    async def _save(
        self,
        conn: Connection,
        truth: Conversation,
        members: tuple[RoomMember, ...],
        now: datetime,
        *,
        gone: RoomMember | None = None,
    ) -> None:
        """Write one member list to every copy, and close the copy of whoever left."""
        raw = dump_members(members)
        for person in (*(m for m in members if m.left_at is None), *([gone] if gone else [])):
            closed = person is gone or truth.archived_at is not None
            async with self._database.claimed_user(conn, person.user_id):
                row = await conn.fetchrow(
                    _SAVE, person.conversation_id, raw, truth.title, closed, now
                )
                if row is None:
                    continue
                owner = self._tenant(person.user_id)
                await self._events._insert(
                    conn, conversation_event(owner, _conversation(row), "conversation.updated")
                )

    @tenant_query
    async def set_open(
        self, ctx: TenantContext, conversation_id: UUID, bots_open: bool, now: datetime
    ) -> Room:
        async with self._database.unscoped_transaction() as conn:
            async with self._host(conn, ctx, conversation_id) as (me, truth):
                members = with_member(read_members(truth.members), replace(me, bots_open=bots_open))
                await self._save(conn, truth, members, now)
        return await self.room(ctx, conversation_id)

    @tenant_query
    async def publish(
        self, ctx: TenantContext, conversation_id: UUID, now: datetime, *, reopen: bool = False
    ) -> None:
        async with self._database.unscoped_transaction() as conn:
            async with self._host(conn, ctx, conversation_id) as (me, truth):
                if not truth.members:
                    return
                members = with_member(read_members(truth.members), me)
                if reopen and me.role == "host":
                    for person in members:
                        if person.left_at is None:
                            async with self._database.claimed_user(conn, person.user_id):
                                await conn.execute(_REOPEN, person.conversation_id)
                await self._save(conn, truth, members, now)

    @tenant_query
    async def remove(
        self, ctx: TenantContext, conversation_id: UUID, user_id: UUID, now: datetime
    ) -> None:
        async with self._database.unscoped_transaction() as conn:
            async with self._host(conn, ctx, conversation_id) as (me, truth):
                members = read_members(truth.members)
                gone = active(members, user_id)
                if (
                    gone is None
                    or gone.role == "host"
                    or (me.role != "host" and user_id != ctx.user_id)
                ):
                    raise RoomNotFound
                left = without_member(members, user_id, now)
                await self._save(conn, truth, left, now, gone=gone)

    # Invitations ----------------------------------------------------------------------

    @tenant_query
    async def invite(
        self, ctx: TenantContext, draft: InvitationDraft, now: datetime
    ) -> ChatInvitation:
        async with self._database.unit_of_work(ctx, None) as unit:
            conn = unit.connection_for(self._database, ctx)
            conversation = await self._load(conn, draft.conversation_id, lock=True)
            me = await self._me(conn, ctx, conversation)
            if me.role != "host" or conversation.archived_at is not None:
                raise RoomNotFound
            person = None
            if draft.username is not None:
                person = await conn.fetchrow(_PERSON, draft.username, None)
                if person is None or person["user_id"] == ctx.user_id:
                    raise PersonNotFound
                if active(read_members(conversation.members), person["user_id"]) is not None:
                    raise InvitationLimit
                await conn.execute(_REPLACE_INVITE, draft.conversation_id, person["user_id"], now)
            usable = await conn.fetch(_INVITATIONS, draft.conversation_id, now, ctx.user_id)
            if len(usable) >= MAX_OPEN_INVITATIONS:
                raise InvitationLimit
            row = await conn.fetchrow(
                _INVITE,
                draft.id,
                ctx.user_id,
                draft.conversation_id,
                draft.code_hash,
                None if person is None else person["user_id"],
                None if person is None else person["username"],
                me.name,
                conversation.title or me.name,
                now,
                draft.expires_at,
                draft.max_uses,
            )
            assert row is not None
            return _invitation(row)

    @tenant_query
    async def invitations(
        self, ctx: TenantContext, conversation_id: UUID, now: datetime
    ) -> list[ChatInvitation]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_INVITATIONS, conversation_id, now, ctx.user_id)
        return [_invitation(row) for row in rows]

    @tenant_query
    async def revoke(self, ctx: TenantContext, invitation_id: UUID, now: datetime) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_REVOKE, invitation_id, now, ctx.user_id) is None:
                raise InvitationNotFound

    @tenant_query
    async def received(self, ctx: TenantContext, now: datetime) -> list[ChatInvitation]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_RECEIVED, ctx.user_id, now)
        return [_invitation(row) for row in rows]

    @tenant_query
    async def decline(self, ctx: TenantContext, invitation_id: UUID, now: datetime) -> None:
        async with self._database.unscoped_transaction() as conn:
            async with self._database.claimed_user(conn, ctx.user_id):
                row = await conn.fetchrow(_CLAIM, None, invitation_id, ctx.user_id, False, now)
        if row is None or row["outcome"] != "declined":
            raise InvitationNotFound

    @tenant_query
    async def join(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        now: datetime,
        *,
        code_hash: bytes | None = None,
        invitation_id: UUID | None = None,
    ) -> UUID:
        try:
            outcome = await self._join(ctx, conversation_id, now, code_hash, invitation_id)
        except _AlreadyIn as found:  # The transaction is gone, and with it the spent use.
            return found.conversation_id
        if isinstance(outcome, UUID):
            return outcome
        raise InvitationLimit if outcome == "rate_limited" else InvitationNotFound

    async def _join(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        now: datetime,
        code_hash: bytes | None,
        invitation_id: UUID | None,
    ) -> UUID | str:
        async with self._database.unscoped_transaction() as conn:
            async with self._database.claimed_user(conn, ctx.user_id):
                claim = await conn.fetchrow(
                    _CLAIM, code_hash, invitation_id, ctx.user_id, True, now
                )
            if claim is None or claim["outcome"] != "claimed":
                return "not_found" if claim is None else str(claim["outcome"])
            host = self._tenant(claim["host_id"])
            async with self._database.claimed_user(conn, host.user_id):
                truth = await self._load(conn, claim["conversation"], lock=True)
                if truth.archived_at is not None:
                    return "not_found"
                members = read_members(truth.members) or (await self._me(conn, host, truth),)
            before = next((m for m in members if m.user_id == ctx.user_id), None)
            if before is not None and before.left_at is None:
                raise _AlreadyIn(before.conversation_id)
            if sum(m.left_at is None for m in members) >= MAX_PEOPLE:
                raise InvitationLimit
            async with self._database.claimed_user(conn, ctx.user_id):
                person = await conn.fetchrow(_PERSON, None, ctx.user_id)
                assert person is not None
                if before is not None:  # Back again: the old copy continues.
                    conversation_id = before.conversation_id
                    await conn.execute(_REOPEN, conversation_id)
                else:
                    root = f"user:{ctx.user_id}"
                    await conn.execute(_ROOT, root, ctx.user_id, now)
                    await conn.execute(_COPY, conversation_id, ctx.user_id, root, truth.title, now)
                joined = RoomMember(ctx.user_id, person["username"], "member", conversation_id, now)
            await self._save(conn, truth, with_member(members, joined), now)
        return conversation_id
