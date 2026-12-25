"""Conversations and messages (M2-16, m20)."""

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal, NoReturn, cast
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from mantle.convo.activity import ActivityKind, activity_of
from mantle.convo.summaries import summary_job
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation, covers
from mantle.core.principal import PrincipalKind
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust, recorded_origin
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import (
    NEW_TOPIC,
    USER_BLOCKS,
    Conversation,
    ConversationArchived,
    ConversationChanges,
    ConversationConflict,
    ConversationDraft,
    ConversationKind,
    ConversationNotFound,
    InvalidMessage,
    Message,
    MessageDraft,
    MessageNotFound,
    MessageStatus,
    SummaryKind,
    validate_content,
)
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.evaluations import capture_repeat
from mantle.substrate.evaluations_protocol import repeated_statement
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.memory_protocol import MemoryKind, MemoryStatus, MemoryTier
from mantle.substrate.memory_writer_protocol import LineageOperation, MemoryAnswer
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.rooms import PostgresRoomStore
from mantle.substrate.rooms_protocol import RoomNotFound, host_of, read_members
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import (
    CONTINUES,
    HANDOFF_SOURCE,
    TERMINAL,
    TaskConflict,
    TaskFilter,
    TaskStatus,
    WaitingOn,
)
from mantle.substrate.teams_protocol import (
    TOGETHER,
    Team,
    TeamState,
    root_of,
    team_members,
    teams_in,
)
from mantle.substrate.triggers import PostgresTriggerStore
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.usage_protocol import UsageTotal

from ..access_grants import grant_access
from ..authentication import (
    BrowserPrincipal,
    CurrentPrincipal,
    authorize_scope,
    identity_database,
    require_step_up,
)
from ..idempotency import IdempotentRequest, WriteResponse
from ..memory_writes import memory_writer_store
from ..supervision import route_job, supervisor, tenant_of
from .tasks import ProgressReply, progress_reply

router = APIRouter(tags=["conversations"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Permission or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Conversation or message unavailable"},
    409: {"model": ErrorEnvelope, "description": "The conversation changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid conversation or message"},
    503: {"model": ErrorEnvelope, "description": "Conversation storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
Title = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$"),
]
ScopeId = Annotated[str, StringConstraints(min_length=1, max_length=1024, pattern=r"^[^\x00]+$")]
Blocks = Annotated[list[dict[str, JsonValue]], Field(min_length=1, max_length=50)]


class ConversationReply(BaseModel):
    id: UUID
    kind: ConversationKind
    scope_id: str
    title: str | None
    bot_ids: list[UUID]
    archived_at: datetime | None
    last_message_at: datetime | None
    latest: str | None = None
    """The start of the newest message, in lists."""
    version: int
    created_at: datetime
    updated_at: datetime
    shared: bool = False
    """Whether other accounts are in this chat (m20 §4.1)."""
    people: int = 1


class MessageReply(BaseModel):
    id: UUID
    conversation_id: UUID
    thread_id: UUID | None
    author_kind: Literal["user", "bot", "system"]
    author_id: UUID | None
    role: Literal["user", "assistant", "tool", "system"]
    content: list[dict[str, JsonValue]]
    task_id: UUID | None
    run_id: UUID | None
    reply_to: UUID | None
    status: MessageStatus
    trust: Literal["trusted", "internal", "untrusted"]
    provenance: dict[str, JsonValue] = Field(default_factory=dict)
    edited_at: datetime | None
    created_at: datetime
    author_name: str | None = None
    """Who wrote a message that came from another account."""
    author_of: str | None = None
    """The account that person or bot belongs to."""


class SentMessageReply(BaseModel):
    """One of your own messages, cut short, to find it again in a long chat (0021 §8)."""

    id: UUID
    text: str
    created_at: datetime


class ActivityReply(BaseModel):
    """Work in the chat that the user did not ask for in a message (0015 §5)."""

    task_id: UUID
    kind: ActivityKind
    bot_id: UUID
    from_bot_id: UUID | None
    message_id: UUID | None
    title: str
    detail: str
    status: TaskStatus
    waiting_on: WaitingOn | None
    created_at: datetime
    updated_at: datetime


class ChatWorkReply(BaseModel):
    """What a bot is doing in the chat, and the messages it has not read yet (0017 §5)."""

    task_id: UUID
    bot_id: UUID
    title: str
    status: TaskStatus
    waiting_on: WaitingOn | None
    run_id: UUID | None
    started_at: datetime | None
    """Moved on by the time it waited: the time since then is the time it worked (0021)."""
    resumed_at: datetime | None = None
    unread: list[UUID]
    report: ProgressReply | None = None
    team: UUID | None = None
    """The first task of the team it belongs to (0022)."""


class TeamPartReply(BaseModel):
    task_id: UUID
    bot_id: UUID
    from_bot_id: UUID | None
    title: str
    status: TaskStatus
    waiting_on: WaitingOn | None
    held_up: bool
    """Waiting for a device or quota for so long that the lead was told."""
    run_id: UUID | None
    started_at: datetime
    ended_at: datetime | None
    task_ids: list[UUID]
    """Everything the bot did for this part, the last one with the result."""
    report: ProgressReply | None = None


class TeamUsageReply(BaseModel):
    tokens: int
    requests: int
    cost: dict[str, float]


class TeamReply(BaseModel):
    """Several bots on one request: the card in the chat (0022 §5)."""

    task_id: UUID
    lead: UUID
    members: list[UUID]
    title: str
    message_id: UUID | None
    follows: bool
    """It follows up earlier work of the team and may need no one else."""
    state: TeamState
    leading: list[UUID]
    """What the lead did for it: the split, answers to the user midway, the merge."""
    lead_task_id: UUID
    lead_status: TaskStatus
    lead_waiting_on: WaitingOn | None
    lead_report: ProgressReply | None
    created_at: datetime
    updated_at: datetime
    parts: list[TeamPartReply]
    usage: TeamUsageReply


class WrittenMemoryReply(BaseModel):
    """A memory learned in the chat, without its text (0016 §5)."""

    id: UUID
    memory_id: UUID
    operation: LineageOperation
    source: str
    bot_id: UUID | None
    by_bot_id: UUID | None
    personal: bool
    kind: MemoryKind
    tier: MemoryTier
    importance: float
    status: MemoryStatus
    undone: bool
    created_at: datetime


class SummaryReply(BaseModel):
    id: UUID
    conversation_id: UUID
    upto_message_id: UUID
    content: str
    model: str | None
    kind: SummaryKind
    created_at: datetime
    trust: Literal["trusted", "internal", "untrusted"] = "untrusted"
    provenance: dict[str, JsonValue] = Field(default_factory=dict)


class SummaryRequestReply(BaseModel):
    queued: bool
    upto_message_id: UUID | None


class CreateConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["direct", "project", "group", "quick"] = "direct"
    scope_id: ScopeId | None = None
    """A project's scope for project channels; direct chats live in the user root. A quick
    thread (0007 §4.2) lives in either; it is hidden from lists and expires unless kept."""
    title: Title | None = None
    bot_ids: list[UUID] = Field(default_factory=list, max_length=20)


class UpdateConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    title: Title | None = None
    bot_ids: list[UUID] | None = Field(default=None, max_length=20)
    archived: bool | None = None


class PostMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: Blocks
    reply_to: UUID | None = None
    thread_id: UUID | None = None
    task_id: UUID | None = None
    new_topic: bool = False
    """Start something separate instead of adding to the work under way."""
    together: bool | None = None
    """For a message that names several bots: one piece of work for all of them, or an answer
    from each. Left out, the words decide (0022)."""


class EditMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: Blocks


class ChooseMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_id: Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,32}$")]


def conversation_reply(conversation: Conversation) -> ConversationReply:
    return ConversationReply(
        id=conversation.id,
        kind=conversation.kind,
        scope_id=conversation.scope_id,
        title=conversation.title,
        bot_ids=conversation.bot_ids,
        archived_at=conversation.archived_at,
        last_message_at=conversation.last_message_at,
        latest=conversation.latest,
        version=conversation.version,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        shared=conversation.shared,
        people=max(1, sum(m.get("left_at") is None for m in conversation.members)),
    )


def team_reply(
    team: Team, runs: Mapping[UUID, UUID | None], used: Mapping[UUID, UsageTotal], now: datetime
) -> TeamReply:
    held = {task.id for task in team.held_up(now)}
    parts = []
    for part in (t for t in team.rows if t.created_by.get("source") == HANDOFF_SOURCE):
        did = team.work_on(part) if part in team.parts else (part,)
        last = did[-1]
        parts.append(
            TeamPartReply(
                task_id=part.id,
                bot_id=part.bot_id,
                from_bot_id=UUID(str(part.created_by["id"])),
                title=part.title,
                status=last.status,
                waiting_on=last.waiting_on,
                held_up=last.id in held,
                run_id=runs.get(last.id),
                started_at=part.created_at,
                ended_at=last.updated_at if last.status in TERMINAL else None,
                task_ids=[task.id for task in did],
                report=progress_reply(last),
            )
        )
    lead = team.leading[-1]
    cost: dict[str, float] = {}
    totals = [used[task.id] for task in team.rows if task.id in used]
    for total in totals:
        for currency, amount in total.cost.items():
            cost[currency] = cost.get(currency, 0) + float(amount)
    message = team.root.created_by.get("message_id")
    return TeamReply(
        task_id=team.root.id,
        lead=team.lead,
        members=list(team.members),
        title=team.root.title,
        message_id=UUID(str(message)) if message else None,
        follows=bool(team.root.created_by.get(CONTINUES)),
        state=team.state,
        leading=[task.id for task in team.leading],
        lead_task_id=lead.id,
        lead_status=lead.status,
        lead_waiting_on=lead.waiting_on,
        lead_report=progress_reply(lead),
        created_at=team.root.created_at,
        updated_at=max(task.updated_at for task in team.rows),
        parts=parts,
        usage=TeamUsageReply(
            tokens=sum(total.input_tokens + total.output_tokens for total in totals),
            requests=sum(total.requests for total in totals),
            cost=cost,
        ),
    )


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def message_reply(message: Message) -> MessageReply:
    return MessageReply(
        id=message.id,
        conversation_id=message.conversation_id,
        thread_id=message.thread_id,
        author_kind=message.author_kind,
        author_id=message.author_id,
        role=message.role,
        content=message.content,
        task_id=message.task_id,
        run_id=message.run_id,
        reply_to=message.reply_to,
        status=message.status,
        trust=content_trust(message.trust, message.provenance),
        provenance=recorded_origin(message.provenance, f"message:{message.id}"),
        edited_at=message.edited_at,
        created_at=message.created_at,
        author_name=_text(message.provenance.get("author_name")),
        author_of=_text(message.provenance.get("author_of")),
    )


def _not_found() -> NoReturn:
    raise MantleError(
        ErrorCode.NOT_FOUND, "Conversation or message unavailable", status_code=404
    ) from None


def _invalid(message: str) -> NoReturn:
    raise MantleError(ErrorCode.VALIDATION_FAILED, message, status_code=422) from None


class Found:
    def __init__(self, database: Database, clock: Clock, ids: IdSource) -> None:
        self.database = database
        events = PostgresEventLog(database, clock)
        self.store = PostgresConversationStore(database, events)
        self.rooms = PostgresRoomStore(database, events, tenant_of)
        self.bots = PostgresBotStore(database, events)
        self.jobs = PostgresJobQueue(database)
        self.clock = clock
        self.ids = ids


async def found(request: Request) -> Found:
    database = await identity_database(request)
    clock: Clock = request.app.state.conversation_clock
    ids: IdSource = request.app.state.conversation_ids
    return Found(database, clock, ids)


Stores = Annotated[Found, Depends(found)]


@router.get("/v1/conversations", openapi_extra=_READ, responses=_ERRORS)
async def list_conversations(
    response: Response,
    principal: CurrentPrincipal,
    stores: Stores,
    archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ConversationReply]:
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    if principal.kind is PrincipalKind.SESSION:
        found_list = await stores.store.list_conversations(tenant, archived=archived, limit=limit)
    else:
        read_grants = [
            grant
            for grant in principal.grants
            if covers(
                grant,
                grant.scope_pattern.removesuffix("/**"),
                GrantOperation.CONVERSATIONS_READ,
                None,
            )
        ]
        allow = tuple(grant.scope_pattern for grant in read_grants if grant.confirm == "never")
        blocked = tuple(grant.scope_pattern for grant in read_grants if grant.confirm != "never")
        if not allow:
            raise MantleError(
                ErrorCode.SCOPE_FORBIDDEN,
                "Access token does not grant conversation reads",
                status_code=403,
            )
        found_list = await stores.store.list_conversations(
            tenant, archived=archived, limit=limit, scope_patterns=allow, blocked_patterns=blocked
        )
    return [conversation_reply(c) for c in found_list]


@router.post("/v1/conversations", status_code=201, openapi_extra=_READ, responses=_ERRORS)
async def create_conversation(
    body: CreateConversation, principal: BrowserPrincipal, stores: Stores
) -> ConversationReply:
    tenant = principal.tenant()
    if body.kind in ("direct", "project") and (body.kind == "project") != (
        body.scope_id is not None
    ):
        _invalid("Project channels name their project scope; direct chats do not")
    scope = body.scope_id or f"user:{tenant.user_id}"
    if (
        body.kind != "direct"
        and body.scope_id
        and not scope.rsplit("/", 1)[-1].startswith("project:")
    ):
        _invalid("A project channel needs a project scope")
    draft = ConversationDraft(stores.ids(), body.kind, scope, body.title, tuple(body.bot_ids))
    try:
        conversation = await stores.store.create(tenant, draft, stores.clock.now())
    except ConversationNotFound:
        _not_found()
    return conversation_reply(conversation)


@router.post("/v1/conversations/{conversation_id}/keep", openapi_extra=_READ, responses=_ERRORS)
async def keep_conversation(
    conversation_id: UUID, principal: BrowserPrincipal, stores: Stores
) -> ConversationReply:
    """Keep a quick thread as a normal chat, with its messages (0007 §4.2)."""
    try:
        kept = await stores.store.keep(principal.tenant(), conversation_id, stores.clock.now())
    except ConversationNotFound:
        _not_found()
    return conversation_reply(kept)


@router.get("/v1/conversations/{conversation_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_conversation(
    conversation_id: UUID, principal: BrowserPrincipal, stores: Stores
) -> ConversationReply:
    conversation = await stores.store.get(principal.tenant(), conversation_id)
    if conversation is None:
        _not_found()
    return conversation_reply(conversation)


@router.patch("/v1/conversations/{conversation_id}", openapi_extra=_READ, responses=_ERRORS)
async def update_conversation(
    conversation_id: UUID, body: UpdateConversation, principal: BrowserPrincipal, stores: Stores
) -> ConversationReply:
    tenant = principal.tenant()
    before = await stores.store.get(tenant, conversation_id)
    if before is None:
        _not_found()
    host = host_of(read_members(before.members))
    if body.title is not None and host is not None and host.user_id != tenant.user_id:
        _invalid("Only the host can rename a shared chat")
    changes = ConversationChanges(
        body.title, None if body.bot_ids is None else tuple(body.bot_ids), body.archived
    )
    try:
        conversation = await stores.store.update(
            tenant, conversation_id, changes, body.version, stores.clock.now()
        )
    except ConversationConflict as error:
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The conversation changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    except ConversationNotFound:
        _not_found()
    if conversation.members:
        with suppress(RoomNotFound):  # The caller left; their copy is an ordinary chat.
            await stores.rooms.publish(
                tenant, conversation_id, stores.clock.now(), reopen=body.archived is False
            )
            conversation = await stores.store.get(tenant, conversation_id) or conversation
    return conversation_reply(conversation)


@router.get("/v1/conversations/{conversation_id}/messages", openapi_extra=_READ, responses=_ERRORS)
async def list_messages(
    conversation_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    stores: Stores,
    before: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[MessageReply]:
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    conversation = await stores.store.get(tenant, conversation_id)
    if conversation is None or (
        conversation.kind == "quick" and principal.kind is not PrincipalKind.SESSION
    ):
        _not_found()
    await authorize_scope(
        request, principal, GrantOperation.CONVERSATIONS_READ, conversation.scope_id
    )
    page = await stores.store.messages(tenant, conversation_id, before=before, limit=limit)
    replies = [message_reply(message) for message in page]
    if principal.kind is not PrincipalKind.SESSION or not request.app.state.local_background_models:
        return replies
    cards = {
        reply.id: reply
        for message, reply in zip(page, replies, strict=True)
        if message.author_kind == "system"
        and message.status == "complete"
        and "memory_question" in message.provenance
        and message.content
        and message.content[0].get("type") == "choice"
    }
    if cards:
        writer = memory_writer_store(request.app, stores.database)
        questions = await writer.questions(
            tenant, stores.clock.now(), len(cards), message_ids=tuple(cards)
        )
        pending = {question.message_id: question for question in questions}
        for message_id, reply in cards.items():
            block = reply.content[0]
            question = pending.get(message_id)
            if question is not None:
                block.update(
                    memory_question="open",
                    existing_text=question.existing_text,
                    proposed_text=question.proposed_text,
                )
            else:
                block["memory_question"] = "closed"
                if block.get("answered") is None:
                    block["options"] = []
    return replies


@router.get(
    "/v1/conversations/{conversation_id}/sent",
    response_model=list[SentMessageReply],
    openapi_extra=_READ,
    responses=_ERRORS,
)
async def list_sent(
    conversation_id: UUID,
    response: Response,
    principal: CurrentPrincipal,
    stores: Stores,
    before: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
) -> list[SentMessageReply]:
    """Your own messages, oldest first. Browser sessions only, like the activity."""
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    if (
        principal.kind is not PrincipalKind.SESSION
        or await stores.store.get(tenant, conversation_id) is None
    ):
        _not_found()
    rows = await stores.store.sent(tenant, conversation_id, before=before, limit=limit)
    return [SentMessageReply(**asdict(row)) for row in rows]


@router.get(
    "/v1/conversations/{conversation_id}/activity",
    response_model=list[ActivityReply],
    openapi_extra=_READ,
    responses=_ERRORS,
)
async def list_activity(
    conversation_id: UUID,
    response: Response,
    principal: CurrentPrincipal,
    stores: Stores,
) -> list[ActivityReply]:
    """Newest first. Browser sessions only: it shows task text and trigger names."""
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    if (
        principal.kind is not PrincipalKind.SESSION
        or await stores.store.get(tenant, conversation_id) is None
    ):
        _not_found()
    events = PostgresEventLog(stores.database, stores.clock)
    tasks = await PostgresTaskStore(stores.database, events).list_tasks(
        tenant, TaskFilter(conversation_id=conversation_id), limit=100
    )
    triggers = {}
    if any(task.trigger_id for task in tasks):
        found = await PostgresTriggerStore(stores.database, events).list_triggers(tenant)
        triggers = {item.id: (item.kind, item.name) for item in found}
    rows = [activity_of(task, triggers) for task in tasks]
    return [ActivityReply(**asdict(row)) for row in rows if row is not None]


@router.get(
    "/v1/conversations/{conversation_id}/work",
    response_model=list[ChatWorkReply],
    openapi_extra=_READ,
    responses=_ERRORS,
)
async def list_work(
    conversation_id: UUID, response: Response, principal: CurrentPrincipal, stores: Stores
) -> list[ChatWorkReply]:
    """Unfinished work, oldest first. Browser sessions only, like the activity."""
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    if (
        principal.kind is not PrincipalKind.SESSION
        or await stores.store.get(tenant, conversation_id) is None
    ):
        _not_found()
    events = PostgresEventLog(stores.database, stores.clock)
    rows = await PostgresTaskStore(stores.database, events).work_in(tenant, conversation_id)
    return [
        ChatWorkReply(
            task_id=row.task.id,
            bot_id=row.task.bot_id,
            title=row.task.title,
            status=row.task.status,
            waiting_on=row.task.waiting_on,
            run_id=row.run_id,
            started_at=row.started_at,
            resumed_at=row.resumed_at,
            unread=list(row.unread),
            report=progress_reply(row.task),
            team=root_of(row.task) if team_members(row.task) else None,
        )
        for row in rows
    ]


@router.get(
    "/v1/conversations/{conversation_id}/teams",
    response_model=list[TeamReply],
    openapi_extra=_READ,
    responses=_ERRORS,
)
async def list_teams(
    conversation_id: UUID, response: Response, principal: CurrentPrincipal, stores: Stores
) -> list[TeamReply]:
    """Work that several bots did together, oldest first. Browser sessions only."""
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    if (
        principal.kind is not PrincipalKind.SESSION
        or await stores.store.get(tenant, conversation_id) is None
    ):
        _not_found()
    events = PostgresEventLog(stores.database, stores.clock)
    store = PostgresTaskStore(stores.database, events)
    teams = teams_in(
        await store.list_tasks(tenant, TaskFilter(conversation_id=conversation_id), limit=200)
    )
    if not teams:
        return []
    runs = (
        {row.task.id: row.run_id for row in await store.work_in(tenant, conversation_id)}
        if any(team.active for team in teams)
        else {}
    )
    used = await PostgresUsageStore(stores.database, events).of_tasks(
        tenant, [task.id for team in teams for task in team.rows], teams[0].root.created_at
    )
    now = stores.clock.now()
    return [team_reply(team, runs, used, now) for team in teams]


@router.get(
    "/v1/conversations/{conversation_id}/memories",
    response_model=list[WrittenMemoryReply],
    openapi_extra=_READ,
    responses=_ERRORS,
)
async def list_written_memories(
    conversation_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    stores: Stores,
) -> list[WrittenMemoryReply]:
    """Newest first. Browser sessions only. The text is read, and audited, per memory."""
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    if (
        principal.kind is not PrincipalKind.SESSION
        or await stores.store.get(tenant, conversation_id) is None
    ):
        _not_found()
    if not request.app.state.local_background_models:
        return []
    writer = memory_writer_store(request.app, stores.database)
    rows = await writer.written_in(tenant, conversation_id)
    return [WrittenMemoryReply(**asdict(row)) for row in rows]


async def _user_content(
    stores: Stores, tenant: TenantContext, raw: list[JsonValue]
) -> tuple[list[JsonObject], str]:
    """Checked blocks and their text. A device is named by its own record, not by the sender."""
    try:
        content, text = validate_content(raw, allowed=USER_BLOCKS)
        placed = [b for b in content if b["type"] in ("device", "file")]
        if not placed:
            return content, text
        registry = PostgresDeviceRegistry(
            stores.database, PostgresEventLog(stores.database, stores.clock)
        )
        for block in placed:
            device = await registry.get(tenant, UUID(str(block["device_id"])))
            if device is None or device.revoked_at is not None:
                _invalid("The device is no longer available")
            block["name"] = device.name[:100]
        return validate_content(content, allowed=USER_BLOCKS)
    except InvalidMessage as error:
        _invalid(str(error))


@router.post(
    "/v1/conversations/{conversation_id}/messages",
    status_code=201,
    response_model=MessageReply,
    openapi_extra={"x-mantle-idempotent": True},
    responses=_ERRORS,
)
async def post_message(
    conversation_id: UUID,
    body: PostMessage,
    request: Request,
    principal: CurrentPrincipal,
    stores: Stores,
    idem: IdempotentRequest,
) -> Response:
    tenant = principal.tenant()
    if "Idempotency-Key" not in request.headers:
        _invalid("Sending a message needs an Idempotency-Key")
    content, text = await _user_content(stores, tenant, list(body.content))
    conversation = await stores.store.get(tenant, conversation_id)
    if conversation is None or (
        conversation.kind == "quick" and principal.kind is not PrincipalKind.SESSION
    ):
        _not_found()
    await authorize_scope(request, principal, GrantOperation.MESSAGES_WRITE, conversation.scope_id)

    async def post(work: UnitOfWork | None) -> WriteResponse:
        trust, provenance = principal.content_source()
        if body.new_topic:
            provenance = {**provenance, NEW_TOPIC: True}
        if body.together is not None:
            provenance = {**provenance, TOGETHER: body.together}
        draft = MessageDraft(
            stores.ids(),
            conversation_id,
            "user",
            tenant.user_id,
            "user",
            content,
            text,
            thread_id=body.thread_id,
            task_id=body.task_id,
            reply_to=body.reply_to,
            trust=trust,
            provenance=provenance,
            via="pat" if principal.kind is PrincipalKind.PAT else "session",
        )
        now = stores.clock.now()
        async with stores.database.unit_of_work(tenant, work) as unit:
            try:
                message = await stores.store.post(tenant, draft, now, work=unit)
            except ConversationArchived:
                _invalid("The conversation is archived")
            except ConversationNotFound:
                _not_found()
            if (
                request.app.state.local_background_models
                and principal.kind is PrincipalKind.SESSION
                and trust == "trusted"
                and (statement := repeated_statement(text)) is not None
            ):
                await capture_repeat(
                    stores.database,
                    tenant,
                    unit,
                    stores.ids(),
                    conversation.scope_id,
                    message.id,
                    statement,
                    now,
                )
            await stores.jobs.enqueue(
                route_job(tenant, conversation_id, message.id, now), now, work=unit
            )
        return WriteResponse(201, message_reply(message).model_dump(mode="json"))

    response = await idem.execute(tenant, body.model_dump(mode="json"), post)
    if response.status_code == 201:
        request.app.state.supervision_wake.set()
    return response


@router.get("/v1/conversations/{conversation_id}/summaries", openapi_extra=_READ, responses=_ERRORS)
async def list_summaries(
    conversation_id: UUID,
    response: Response,
    principal: BrowserPrincipal,
    stores: Stores,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[SummaryReply]:
    tenant = principal.tenant()
    if await stores.store.get(tenant, conversation_id) is None:
        _not_found()
    response.headers["Cache-Control"] = "no-store"
    return [
        SummaryReply.model_validate(summary, from_attributes=True).model_copy(
            update={
                "trust": content_trust(summary.trust, summary.provenance),
                "provenance": recorded_origin(summary.provenance, f"summary:{summary.id}"),
            }
        )
        for summary in await stores.store.summaries(tenant, conversation_id, limit=limit)
    ]


@router.post(
    "/v1/conversations/{conversation_id}/summaries",
    status_code=202,
    openapi_extra=_READ,
    responses=_ERRORS,
)
async def request_summary(
    conversation_id: UUID, request: Request, principal: BrowserPrincipal, stores: Stores
) -> SummaryRequestReply:
    tenant = principal.tenant()
    try:
        target = await stores.store.summary_target(tenant, conversation_id)
    except ConversationArchived:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "The conversation is archived", status_code=409
        ) from None
    except ConversationNotFound:
        _not_found()
    if target is None:
        return SummaryRequestReply(queued=False, upto_message_id=None)
    now = stores.clock.now()
    await stores.jobs.enqueue_summary(tenant, summary_job(tenant, target, "manual", now), now)
    request.app.state.conversation_summary_wake.set()
    return SummaryRequestReply(queued=True, upto_message_id=target.through_id)


@router.patch("/v1/messages/{message_id}", openapi_extra=_READ, responses=_ERRORS)
async def edit_message(
    message_id: UUID, body: EditMessage, principal: BrowserPrincipal, stores: Stores
) -> MessageReply:
    """Edit your own message. Runs it already started are not replayed."""
    content, text = await _user_content(stores, principal.tenant(), list(body.content))
    try:
        message = await stores.store.edit(
            principal.tenant(), message_id, content, text, stores.clock.now()
        )
    except MessageNotFound:
        _not_found()
    return message_reply(message)


@router.post(
    "/v1/messages/{message_id}/choose", status_code=202, openapi_extra=_READ, responses=_ERRORS
)
async def choose_message(
    message_id: UUID,
    body: ChooseMessage,
    request: Request,
    principal: BrowserPrincipal,
    stores: Stores,
) -> Response:
    tenant = principal.tenant()
    choice = await stores.store.get_message(tenant, message_id)
    if choice is None:
        _not_found()
    memory_question = choice.provenance.get("memory_question")
    if isinstance(memory_question, str) and choice.author_kind == "system":
        try:
            question_id = UUID(memory_question)
        except ValueError:
            _not_found()
        option = body.option_id
        if option not in ("use_new", "keep_old", "keep_both"):
            raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid memory choice", status_code=422)
        if not request.app.state.local_background_models:
            _not_found()
        outcome = await memory_writer_store(request.app, stores.database).answer(
            tenant,
            question_id,
            cast(MemoryAnswer, option),
            stores.clock.now(),
            message_id=message_id,
        )
        if outcome == "not_found":
            _not_found()
        if outcome == "conflict":
            raise MantleError(
                ErrorCode.STATE_CONFLICT, "This memory question is no longer open", status_code=409
            )
        return Response(status_code=202)
    found = await supervisor(request)
    approval = choice.provenance.get("approval")
    if isinstance(approval, str) and choice.author_kind == "bot":
        try:
            approval_id = UUID(approval)
        except ValueError:
            _not_found()
        if body.option_id == "always":
            await require_step_up(request, principal)
        shown = await PostgresDeviceAccessStore(stores.database).get(tenant, approval_id)
        if shown is not None and shown.message_id == message_id:
            await grant_access(request, principal, approval_id, body.option_id)
        if (
            await found.decide_approval(tenant, approval_id, body.option_id, message_id=message_id)
            is None
        ):
            raise MantleError(
                ErrorCode.STATE_CONFLICT, "The approval is already decided", status_code=409
            )
        request.app.state.supervision_run_wake.set()
        return Response(status_code=202)
    async with stores.database.unit_of_work(tenant, None) as work:
        try:
            decision = await found.choose(tenant, choice, body.option_id, work=work)
        except TaskConflict:
            raise MantleError(
                ErrorCode.STATE_CONFLICT, "The choice is unavailable", status_code=409
            ) from None
        if decision is None:
            current = await stores.store.get_message(tenant, message_id, work=work)
            if current is None or not any(
                block.get("type") == "choice" and block.get("answered") == body.option_id
                for block in current.content
            ):
                raise MantleError(
                    ErrorCode.STATE_CONFLICT, "The choice is unavailable", status_code=409
                )
    request.app.state.supervision_run_wake.set()
    return Response(status_code=202)


@router.delete("/v1/messages/{message_id}", status_code=204, openapi_extra=_READ, responses=_ERRORS)
async def redact_message(message_id: UUID, principal: BrowserPrincipal, stores: Stores) -> Response:
    """Clear a message's content and keep a placeholder (m20 §5)."""
    try:
        await stores.store.redact(principal.tenant(), message_id, stores.clock.now())
    except MessageNotFound:
        _not_found()
    return Response(status_code=204)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.conversation_clock = clock
    app.state.conversation_ids = ids
    app.state.conversation_summary_wake = asyncio.Event()
    app.include_router(router)
