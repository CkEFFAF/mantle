"""Group chats shared between accounts (m20 §4.1).

Every person keeps their own copy of the conversation, owned by their account. The host's copy
holds the authoritative member list. Messages are copied from one account to the others by a
job, so bots, memories and files never cross an account boundary: a bot only ever runs for its
owner, on its owner's copy.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import TypeAdapter

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .conversations_protocol import Conversation, Message

MAX_PEOPLE = 20
MAX_OPEN_INVITATIONS = 20


type TenantOf = Callable[[UUID], TenantContext]
"""The background context of another person in the chat (``background_principal``)."""


class RoomNotFound(LookupError):
    """The chat is missing, belongs to someone else, or the caller is not in it."""


class InvitationNotFound(LookupError):
    """The invitation is unknown, used up, expired or meant for someone else."""


class PersonNotFound(LookupError):
    """There is no active account with that name."""


class InvitationLimit(RuntimeError):
    """Too many failed codes, open invitations or people."""


@dataclass(frozen=True, slots=True)
class RoomBot:
    id: UUID
    name: str
    color: str = ""


@dataclass(frozen=True, slots=True)
class RoomMember:
    user_id: UUID
    name: str
    role: Literal["host", "member"]
    conversation_id: UUID
    """This person's own copy of the chat."""
    joined_at: datetime
    bots_open: bool = False
    """Whether other people's messages may put this person's bots to work."""
    bots: tuple[RoomBot, ...] = ()
    left_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Room:
    conversation: Conversation
    members: tuple[RoomMember, ...]
    """Everyone who was ever here; the ones who left keep their name on old messages."""

    @property
    def people(self) -> tuple[RoomMember, ...]:
        return tuple(m for m in self.members if m.left_at is None)


@dataclass(frozen=True, slots=True)
class ChatInvitation:
    id: UUID
    conversation_id: UUID
    title: str
    host_name: str
    invitee_name: str | None
    created_at: datetime
    expires_at: datetime
    max_uses: int
    uses: int
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class InvitationDraft:
    id: UUID
    conversation_id: UUID
    expires_at: datetime
    max_uses: int = 1
    username: str | None = None
    """Invite one account by name, or anyone holding the code when empty."""
    code_hash: bytes | None = field(default=None, repr=False)


_MEMBERS = TypeAdapter(tuple[RoomMember, ...])


def read_members(raw: object) -> tuple[RoomMember, ...]:
    return _MEMBERS.validate_python(raw, strict=False)


def dump_members(members: Iterable[RoomMember]) -> list[JsonObject]:
    dumped: list[JsonObject] = _MEMBERS.dump_python(tuple(members), mode="json")
    return dumped


def active(members: Sequence[RoomMember], user_id: UUID) -> RoomMember | None:
    return next((m for m in members if m.user_id == user_id and m.left_at is None), None)


def host_of(members: Sequence[RoomMember]) -> RoomMember | None:
    return next((m for m in members if m.role == "host"), None)


def with_member(members: Sequence[RoomMember], member: RoomMember) -> tuple[RoomMember, ...]:
    """Add or replace one person, keeping everyone's place."""
    if any(m.user_id == member.user_id for m in members):
        return tuple(member if m.user_id == member.user_id else m for m in members)
    return (*members, member)


def without_member(
    members: Sequence[RoomMember], user_id: UUID, now: datetime
) -> tuple[RoomMember, ...]:
    return tuple(
        replace(m, left_at=now, bots_open=False) if m.user_id == user_id else m for m in members
    )


class RoomStore(Protocol):
    async def room(self, ctx: TenantContext, conversation_id: UUID) -> Room:
        """The chat and its people. A chat nobody was invited to has one: its owner."""
        ...

    async def invite(
        self, ctx: TenantContext, draft: InvitationDraft, now: datetime
    ) -> ChatInvitation:
        """Only the host may invite."""
        ...

    async def invitations(
        self, ctx: TenantContext, conversation_id: UUID, now: datetime
    ) -> list[ChatInvitation]:
        """Usable invitations of the caller's chat, newest first."""
        ...

    async def revoke(self, ctx: TenantContext, invitation_id: UUID, now: datetime) -> None: ...

    async def received(self, ctx: TenantContext, now: datetime) -> list[ChatInvitation]:
        """Usable invitations that name the caller."""
        ...

    async def join(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        now: datetime,
        *,
        code_hash: bytes | None = None,
        invitation_id: UUID | None = None,
    ) -> UUID:
        """Accept, creating the caller's copy under ``conversation_id``. Returns the copy to
        open, which is the existing one when the caller is already in the chat."""
        ...

    async def decline(self, ctx: TenantContext, invitation_id: UUID, now: datetime) -> None: ...

    async def set_open(
        self, ctx: TenantContext, conversation_id: UUID, bots_open: bool, now: datetime
    ) -> Room:
        """Let other people's messages reach the caller's bots, or stop that."""
        ...

    async def remove(
        self, ctx: TenantContext, conversation_id: UUID, user_id: UUID, now: datetime
    ) -> None:
        """The host removes someone, or a member leaves. The host cannot leave."""
        ...

    async def publish(
        self, ctx: TenantContext, conversation_id: UUID, now: datetime, *, reopen: bool = False
    ) -> None:
        """Tell the other copies about a changed title, bot list or archiving. ``reopen``
        brings back the copies that the host's archiving closed."""
        ...

    async def targets(self, ctx: TenantContext, message: Message) -> tuple[RoomMember, ...]:
        """Whose copies a message goes to, checked against the host's list."""
        ...
