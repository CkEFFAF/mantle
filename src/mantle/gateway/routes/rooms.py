"""People in a chat: members, invitations and whose bots answer (m20 §4.1)."""

import hashlib
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.tenancy import TenantContext
from mantle.substrate.conversations_protocol import (
    ConversationChanges,
    ConversationConflict,
    ConversationNotFound,
)
from mantle.substrate.rooms_protocol import (
    ChatInvitation,
    InvitationDraft,
    InvitationLimit,
    InvitationNotFound,
    PersonNotFound,
    Room,
    RoomNotFound,
)

from ..authentication import BrowserPrincipal
from .conversations import Found, Stores

router = APIRouter(tags=["conversations"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Permission or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Chat, person or invitation unavailable"},
    409: {"model": ErrorEnvelope, "description": "Already a member, or a limit was reached"},
    422: {"model": ErrorEnvelope, "description": "Invalid request"},
    503: {"model": ErrorEnvelope, "description": "Conversation storage unavailable"},
}
_STANDARD = {"x-mantle-idempotent": False}
Username = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=3, max_length=32, pattern=r"^[^\x00]+$"),
]


class RoomBotReply(BaseModel):
    id: UUID
    name: str
    color: str


class PersonReply(BaseModel):
    user_id: UUID
    name: str
    role: Literal["host", "member"]
    joined_at: datetime
    me: bool
    bots_open: bool
    """Whether other people may put this person's bots to work."""
    bots: list[RoomBotReply]


class RoomInvitationReply(BaseModel):
    id: UUID
    title: str
    host_name: str
    invitee_name: str | None
    created_at: datetime
    expires_at: datetime
    max_uses: int
    uses: int
    code: str | None = None
    """Shown once, when the invitation is created."""


class MembersReply(BaseModel):
    conversation_id: UUID
    title: str | None
    version: int
    archived: bool
    host: bool
    """Whether the caller may invite, remove and rename."""
    people: list[PersonReply]
    invitations: list[RoomInvitationReply]


class CreateInvitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username | None = None
    """An account on this server. Without one the reply carries a code anyone can use."""
    ttl_hours: int = Field(default=168, ge=1, le=720)
    max_uses: int = Field(default=1, ge=1, le=20)


class BringBots(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bot_ids: list[UUID] = Field(default_factory=list, max_length=20)
    """The caller's own bots to bring along."""
    bots_open: bool = False


class AcceptCode(BringBots):
    code: SecretStr = Field(min_length=1, max_length=128)


class UpdateMe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bots_open: bool


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (RoomNotFound, InvitationNotFound, PersonNotFound, ConversationNotFound) as error:
        message = {
            RoomNotFound: "This chat is unavailable",
            PersonNotFound: "There is no account with that name",
            InvitationNotFound: "The invitation is unknown, used or expired",
        }.get(type(error), "This chat is unavailable")
        raise MantleError(ErrorCode.NOT_FOUND, message, status_code=404) from None
    except InvitationLimit:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Already a member, or a limit was reached", status_code=409
        ) from None


def _invitation(item: ChatInvitation, code: str | None = None) -> RoomInvitationReply:
    return RoomInvitationReply(
        id=item.id,
        title=item.title,
        host_name=item.host_name,
        invitee_name=item.invitee_name,
        created_at=item.created_at,
        expires_at=item.expires_at,
        max_uses=item.max_uses,
        uses=item.uses,
        code=code,
    )


async def _members(stores: Found, tenant: TenantContext, room: Room) -> MembersReply:
    chat = room.conversation
    host = any(m.user_id == tenant.user_id and m.role == "host" for m in room.people)
    pending = await stores.rooms.invitations(tenant, chat.id, stores.clock.now()) if host else []
    return MembersReply(
        conversation_id=chat.id,
        title=chat.title,
        version=chat.version,
        archived=chat.archived_at is not None,
        host=host,
        people=[
            PersonReply(
                user_id=m.user_id,
                name=m.name,
                role=m.role,
                joined_at=m.joined_at,
                me=m.user_id == tenant.user_id,
                bots_open=m.bots_open,
                bots=[RoomBotReply(id=b.id, name=b.name, color=b.color) for b in m.bots],
            )
            for m in room.people
        ],
        invitations=[_invitation(item) for item in pending],
    )


@router.get(
    "/v1/conversations/{conversation_id}/members", openapi_extra=_STANDARD, responses=_ERRORS
)
async def list_members(
    conversation_id: UUID, response: Response, principal: BrowserPrincipal, stores: Stores
) -> MembersReply:
    """Everyone in the chat with their bots. A chat nobody was invited to lists its owner."""
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    with _errors():
        return await _members(stores, tenant, await stores.rooms.room(tenant, conversation_id))


@router.patch(
    "/v1/conversations/{conversation_id}/members/me", openapi_extra=_STANDARD, responses=_ERRORS
)
async def update_me(
    conversation_id: UUID, body: UpdateMe, principal: BrowserPrincipal, stores: Stores
) -> MembersReply:
    """Let other people's messages reach your bots here, or stop that."""
    tenant = principal.tenant()
    with _errors():
        room = await stores.rooms.set_open(
            tenant, conversation_id, body.bots_open, stores.clock.now()
        )
        return await _members(stores, tenant, room)


@router.delete(
    "/v1/conversations/{conversation_id}/members/{user_id}",
    status_code=204,
    openapi_extra=_STANDARD,
    responses=_ERRORS,
)
async def remove_member(
    conversation_id: UUID, user_id: UUID, principal: BrowserPrincipal, stores: Stores
) -> Response:
    """The host removes someone; anyone else may only leave."""
    with _errors():
        await stores.rooms.remove(principal.tenant(), conversation_id, user_id, stores.clock.now())
    return Response(status_code=204)


@router.post(
    "/v1/conversations/{conversation_id}/invitations",
    status_code=201,
    openapi_extra=_STANDARD,
    responses=_ERRORS,
)
async def invite(
    conversation_id: UUID,
    body: CreateInvitation,
    response: Response,
    principal: BrowserPrincipal,
    stores: Stores,
) -> RoomInvitationReply:
    response.headers["Cache-Control"] = "no-store"
    now = stores.clock.now()
    code = None if body.username else secrets.token_urlsafe(18)
    draft = InvitationDraft(
        stores.ids(),
        conversation_id,
        now + timedelta(hours=body.ttl_hours),
        1 if body.username else body.max_uses,
        body.username,
        None if code is None else hashlib.sha256(code.encode()).digest(),
    )
    with _errors():
        return _invitation(await stores.rooms.invite(principal.tenant(), draft, now), code)


@router.delete(
    "/v1/conversation-invitations/{invitation_id}",
    status_code=204,
    openapi_extra=_STANDARD,
    responses=_ERRORS,
)
async def revoke_invitation(
    invitation_id: UUID, principal: BrowserPrincipal, stores: Stores
) -> Response:
    with _errors():
        await stores.rooms.revoke(principal.tenant(), invitation_id, stores.clock.now())
    return Response(status_code=204)


@router.get("/v1/conversation-invitations", openapi_extra=_STANDARD, responses=_ERRORS)
async def received_invitations(
    response: Response, principal: BrowserPrincipal, stores: Stores
) -> list[RoomInvitationReply]:
    """Invitations that name the caller."""
    response.headers["Cache-Control"] = "no-store"
    found = await stores.rooms.received(principal.tenant(), stores.clock.now())
    return [_invitation(item) for item in found]


async def _join(
    stores: Found,
    tenant: TenantContext,
    bring: BringBots,
    *,
    code_hash: bytes | None = None,
    invitation_id: UUID | None = None,
) -> MembersReply:
    now = stores.clock.now()
    with _errors():
        # The bots are checked before the invitation is spent.
        mine = {bot.id for bot in await stores.bots.list_bots(tenant)}
        if not mine.issuperset(bring.bot_ids):
            raise MantleError(
                ErrorCode.VALIDATION_FAILED, "Bring only your own bots", status_code=422
            )
        joined = await stores.rooms.join(
            tenant, stores.ids(), now, code_hash=code_hash, invitation_id=invitation_id
        )
        for attempt in range(3):
            chat = await stores.store.get(tenant, joined)
            if chat is None:
                raise RoomNotFound
            bots = (*chat.bot_ids, *(b for b in bring.bot_ids if b not in chat.bot_ids))
            if len(bots) == len(chat.bot_ids):
                break
            try:
                await stores.store.update(
                    tenant, joined, ConversationChanges(bot_ids=bots), chat.version, now
                )
                break
            except ConversationConflict:
                if attempt == 2:
                    raise MantleError(
                        ErrorCode.STATE_CONFLICT,
                        "Joined, but the chat changed before your bots were added",
                        status_code=409,
                    ) from None
        room = await stores.rooms.set_open(tenant, joined, bring.bots_open, now)
        return await _members(stores, tenant, room)


@router.post("/v1/conversation-invitations/accept", openapi_extra=_STANDARD, responses=_ERRORS)
async def accept_code(
    body: AcceptCode, principal: BrowserPrincipal, stores: Stores
) -> MembersReply:
    digest = hashlib.sha256(body.code.get_secret_value().strip().encode()).digest()
    return await _join(stores, principal.tenant(), body, code_hash=digest)


@router.post(
    "/v1/conversation-invitations/{invitation_id}/accept",
    openapi_extra=_STANDARD,
    responses=_ERRORS,
)
async def accept_invitation(
    invitation_id: UUID, body: BringBots, principal: BrowserPrincipal, stores: Stores
) -> MembersReply:
    return await _join(stores, principal.tenant(), body, invitation_id=invitation_id)


@router.post(
    "/v1/conversation-invitations/{invitation_id}/decline",
    status_code=204,
    openapi_extra=_STANDARD,
    responses=_ERRORS,
)
async def decline_invitation(
    invitation_id: UUID, principal: BrowserPrincipal, stores: Stores
) -> Response:
    with _errors():
        await stores.rooms.decline(principal.tenant(), invitation_id, stores.clock.now())
    return Response(status_code=204)


def install(app: FastAPI) -> None:
    app.include_router(router)
