"""Conversations, messages with content blocks, and threads (m20 §2, detailed design §5.6)."""

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, ValidationError

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, content_trust, known_origin, recorded_origin

from .events_protocol import ActorVia, EventActor, EventDraft
from .jobs_protocol import JobDraft
from .protocol import Owner, UnitOfWork

type ConversationKind = Literal["direct", "project", "group", "quick"]

# 0007 §4.2: a quick thread ("问一句") is hidden from conversation lists, archived after 7 days
# without activity and redacted 30 days later, unless kept (turned into a normal chat).
QUICK_EXPIRE = "conversation.quick.expire"
QUICK_IDLE = timedelta(days=7)
QUICK_TOMBSTONE = timedelta(days=30)


def quick_job(ctx: TenantContext, conversation_id: UUID, at: datetime) -> JobDraft:
    return JobDraft(
        "background",
        QUICK_EXPIRE,
        at,
        f"{QUICK_EXPIRE}:{conversation_id}:{at.isoformat()}",
        ctx.user_id,
        {"conversation_id": str(conversation_id)},
    )


def quick_step(
    archived_at: datetime | None,
    last_message_at: datetime | None,
    created_at: datetime,
    now: datetime,
) -> tuple[Literal["archive", "purge"] | None, datetime | None]:
    """What the expiry job does now, and when to look again (None: nothing left to do)."""
    if archived_at is None:
        due = (last_message_at or created_at) + QUICK_IDLE
        return ("archive", now + QUICK_TOMBSTONE) if now >= due else (None, due)
    due = archived_at + QUICK_TOMBSTONE
    return ("purge", None) if now >= due else (None, due)


type AuthorKind = Literal["user", "bot", "system"]
type MessageRole = Literal["user", "assistant", "tool", "system"]
type MessageStatus = Literal["streaming", "complete", "failed", "redacted"]
type Trust = TrustLevel
MAX_BLOCKS = 50
MAX_TEXT = 100_000
MAX_CONTENT_BYTES = 262_144
MAX_DIFF = 16_000
MAX_CHANGED = 50


class ConversationNotFound(LookupError):
    pass


class ConversationArchived(ConversationNotFound):
    pass


class MessageNotFound(LookupError):
    pass


class ConversationConflict(ValueError):
    def __init__(self, current: int | None = None) -> None:
        super().__init__("Conversation version conflict")
        self.current = current


class InvalidMessage(ValueError):
    pass


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TextBlock(_Block):
    type: Literal["text"]
    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT)]


class RefBlock(_Block):
    type: Literal["ref"]
    ref_id: UUID
    display: Annotated[str, Field(max_length=200)] = ""


class AttachmentBlock(_Block):
    type: Literal["attachment"]
    library_item_id: UUID


class ToolCallBlock(_Block):
    type: Literal["tool_call"]
    id: Annotated[str, Field(min_length=1, max_length=128)]
    tool: Annotated[str, Field(min_length=1, max_length=128)]
    args: Annotated[str, Field(max_length=32_000)]


class ToolResultBlock(_Block):
    type: Literal["tool_result"]
    call_id: Annotated[str, Field(min_length=1, max_length=128)]
    ok: bool
    summary: Annotated[str, Field(max_length=32_000)]
    truncated: bool = False


class ChoiceOption(_Block):
    id: Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,32}$")]
    label: Annotated[str, Field(min_length=1, max_length=200)]


class ChoiceBlock(_Block):
    type: Literal["choice"]
    question_id: Annotated[str, Field(min_length=1, max_length=64)]
    prompt: Annotated[str, Field(min_length=1, max_length=2000)]
    options: Annotated[list[ChoiceOption], Field(min_length=1, max_length=8)]
    answered: Annotated[str | None, Field(max_length=32)] = None


class NoticeBlock(_Block):
    type: Literal["notice"]
    kind: Literal["wake"] | None = None
    level: Literal["info", "warning", "error"]
    text: Annotated[str, Field(min_length=1, max_length=2000)]


class CodeBlock(_Block):
    type: Literal["code"]
    language: Annotated[str, Field(max_length=32)] = ""
    text: Annotated[str, Field(max_length=MAX_TEXT)]


_PATH = r"^[^\x00-\x1f]+$"


class DeviceBlock(_Block):
    """Where the user wants the work done: one of their devices, and the folder for its files."""

    type: Literal["device"]
    device_id: UUID
    name: Annotated[str, Field(max_length=100)] = ""
    path: Annotated[str, Field(min_length=1, max_length=1024, pattern=_PATH)] | None = None


class FileBlock(_Block):
    """A file on a device, optionally one part of it and what should happen to that part."""

    type: Literal["file"]
    device_id: UUID
    name: Annotated[str, Field(max_length=100)] = ""
    path: Annotated[str, Field(min_length=1, max_length=1024, pattern=_PATH)]
    at: Annotated[str, Field(max_length=300)] = ""
    quote: Annotated[str, Field(max_length=2048)] = ""
    note: Annotated[str, Field(max_length=8000)] = ""


class ChangedFile(_Block):
    device_id: UUID
    path: Annotated[str, Field(min_length=1, max_length=1024, pattern=_PATH)]
    op: Literal["create", "edit", "delete"]
    added: Annotated[int, Field(ge=0)] | None = None
    removed: Annotated[int, Field(ge=0)] | None = None
    diff: Annotated[str, Field(max_length=MAX_DIFF)] | None = None
    cut: bool | None = None


class FilesBlock(_Block):
    """What a bot changed on the user's devices while it worked on this reply."""

    type: Literal["files"]
    items: Annotated[list[ChangedFile], Field(min_length=1, max_length=MAX_CHANGED)]


type Block = Annotated[
    TextBlock
    | RefBlock
    | AttachmentBlock
    | ToolCallBlock
    | ToolResultBlock
    | ChoiceBlock
    | NoticeBlock
    | CodeBlock
    | DeviceBlock
    | FileBlock
    | FilesBlock,
    Field(discriminator="type"),
]
_BLOCKS: TypeAdapter[list[Block]] = TypeAdapter(list[Block])
USER_BLOCKS = frozenset({"text", "ref", "attachment", "code", "device", "file"})


def _device_text(block: DeviceBlock) -> str:
    where = f"在设备「{block.name or block.device_id}」上工作"
    return f"（{where}，文件放在 {block.path}）" if block.path else f"（{where}）"


def _file_text(block: FileBlock) -> str:
    lines = [f"文件 {block.path}（设备「{block.name or block.device_id}」）"]
    if block.at:
        lines.append(f"位置：{block.at}")
    if block.quote:
        lines += ["选中的内容：", *("> " + line for line in block.quote.splitlines())]
    if block.note:
        lines.append(f"要求：{block.note}")
    return "\n".join(lines)


def validate_content(
    raw: Sequence[object], *, allowed: frozenset[str] | None = None
) -> tuple[list[JsonObject], str]:
    """Check content blocks; return them normalised and the plain text used for search."""
    if not 1 <= len(raw) <= MAX_BLOCKS:
        raise InvalidMessage("A message has between 1 and 50 blocks")
    try:
        blocks = _BLOCKS.validate_python(raw)
    except ValidationError:
        raise InvalidMessage("Unknown or invalid content block") from None
    if allowed is not None and any(block.type not in allowed for block in blocks):
        raise InvalidMessage("This kind of block cannot be sent here")
    texts = []
    for block in blocks:
        if isinstance(block, (TextBlock, CodeBlock, NoticeBlock)):
            texts.append(block.text)
        elif isinstance(block, ChoiceBlock):
            texts.append(block.prompt)
        elif isinstance(block, RefBlock) and block.display:
            texts.append(block.display)
        elif isinstance(block, DeviceBlock):
            texts.append(_device_text(block))
        elif isinstance(block, FileBlock):
            texts.append(_file_text(block))
    if not texts:
        # Only when nothing else was said: otherwise the reply itself is the text to find.
        texts += [
            "改动的文件：" + "、".join(re.split(r"[\\/]", item.path)[-1] for item in block.items)
            for block in blocks
            if isinstance(block, FilesBlock)
        ]
    content: list[JsonObject] = [
        block.model_dump(mode="json", exclude_none=True) for block in blocks
    ]
    text = "\n".join(texts)
    try:
        encoded = json.dumps(content, ensure_ascii=False)
        size = len(encoded.encode("utf-8"))
    except UnicodeError:
        raise InvalidMessage("Message content must be valid UTF-8") from None
    if r"\u0000" in encoded.replace("\\\\", ""):
        raise InvalidMessage("Message content cannot contain a null character")
    if len(text) > MAX_TEXT or size > MAX_CONTENT_BYTES:
        raise InvalidMessage("Message content is too large")
    return content, text


def text_blocks(text: str) -> list[JsonObject]:
    return [{"type": "text", "text": text}] if text else []


NEW_TOPIC = "new_topic"
"""Set in a message's provenance when the user asked for something separate (0017 §5)."""


@dataclass(frozen=True, slots=True)
class Conversation:
    id: UUID
    kind: ConversationKind
    scope_id: str
    title: str | None
    bot_ids: list[UUID]
    pinned: list[JsonValue]
    archived_at: datetime | None
    last_message_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    members: list[JsonObject] = field(default_factory=list)
    """People in a chat shared between accounts (``rooms_protocol``); empty otherwise."""
    latest: str | None = field(default=None, compare=False)
    """The start of the newest message; only the list reads it."""

    @property
    def shared(self) -> bool:
        return sum(m.get("left_at") is None for m in self.members) > 1


@dataclass(frozen=True, slots=True)
class ConversationDraft:
    id: UUID
    kind: ConversationKind
    scope_id: str
    title: str | None = None
    bot_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class ConversationChanges:
    title: str | None = None
    bot_ids: tuple[UUID, ...] | None = None
    archived: bool | None = None


@dataclass(frozen=True, slots=True)
class Message:
    id: UUID
    conversation_id: UUID
    thread_id: UUID | None
    author_kind: AuthorKind
    author_id: UUID | None
    role: MessageRole
    content: list[JsonObject]
    text: str
    task_id: UUID | None
    run_id: UUID | None
    reply_to: UUID | None
    status: MessageStatus
    trust: Trust
    edited_at: datetime | None
    created_at: datetime
    provenance: JsonObject = field(default_factory=dict)
    search_scope: str | None = field(default=None, compare=False)

    def trust_for(self, reader: UUID) -> TrustLevel:
        if self.author_kind == "user" and self.author_id != reader:
            return "untrusted"
        return content_trust(self.trust, self.provenance, reader=reader)


@dataclass(frozen=True, slots=True)
class MessageDraft:
    id: UUID
    conversation_id: UUID
    author_kind: AuthorKind
    author_id: UUID | None
    role: MessageRole
    content: list[JsonObject]
    text: str
    status: MessageStatus = "complete"
    thread_id: UUID | None = None
    task_id: UUID | None = None
    run_id: UUID | None = None
    reply_to: UUID | None = None
    trust: Trust | None = None
    provenance: JsonObject = field(default_factory=dict)
    via: ActorVia | None = None

    def actor(self) -> EventActor:
        via = self.via or ("session" if self.author_kind == "user" else "internal")
        return EventActor(self.author_kind, self.author_id, via)

    def source(self) -> tuple[TrustLevel, JsonObject]:
        trust, fallback = self.actor().source()
        return self.trust or trust, {
            **self.provenance,
            **(known_origin(self.provenance) or fallback),
        }


type SummaryKind = Literal["idle", "manual", "rolling"]
SUMMARY_BATCH_SIZE = 32


@dataclass(frozen=True, slots=True)
class SentMessage:
    """One of the user's own messages as a link: enough to recognise it by."""

    id: UUID
    text: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Summary:
    id: UUID
    conversation_id: UUID
    upto_message_id: UUID
    content: str = field(repr=False)
    model: str | None
    kind: SummaryKind
    created_at: datetime
    trust: TrustLevel = "untrusted"
    provenance: JsonObject = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SummaryTarget:
    conversation_id: UUID
    revision: int
    after_id: UUID | None
    through_id: UUID

    def covers(self, message_id: UUID) -> bool:
        return (
            self.after_id is None or self.after_id < message_id
        ) and message_id <= self.through_id


@dataclass(frozen=True, slots=True)
class SummaryBatch:
    scope_id: str
    previous: Summary | None
    messages: list[Message]


def summary_event(ctx: TenantContext, scope_id: str, summary: Summary) -> EventDraft:
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("system", None, "internal"),
        "summary.created",
        {
            "user_id": str(ctx.user_id),
            "conversation_id": str(summary.conversation_id),
            "summary_id": str(summary.id),
            "upto_message_id": str(summary.upto_message_id),
            "kind": summary.kind,
        },
        scope_id=scope_id,
        trust=summary.trust,
        provenance=recorded_origin(summary.provenance, f"summary:{summary.id}"),
    )


def message_event(
    ctx: TenantContext,
    scope_id: str,
    message: Message,
    event_type: str,
    *,
    actor: EventActor | None = None,
    delta_start: int | None = None,
) -> EventDraft:
    request_id = context.request_id.get()
    if actor is None:
        if event_type in ("message.completed", "message.delta"):
            actor = EventActor(message.author_kind, message.author_id, "internal")
        else:
            actor = EventActor("user", ctx.user_id, "session")
    payload: JsonObject = {
        "user_id": str(ctx.user_id),
        "conversation_id": str(message.conversation_id),
        "message_id": str(message.id),
        "status": message.status,
    }
    if delta_start is not None:
        payload.update(start=delta_start, end=len(message.text))
    return EventDraft(
        Owner.user(ctx.user_id),
        actor,
        event_type,
        payload,
        scope_id=scope_id,
        request_id=UUID(request_id) if request_id else None,
        trust=message.trust_for(ctx.user_id),
        provenance=recorded_origin(message.provenance, f"message:{message.id}"),
    )


def conversation_event(
    ctx: TenantContext, conversation: Conversation, event_type: str
) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("user", ctx.user_id, "session"),
        event_type,
        {"user_id": str(ctx.user_id), "conversation_id": str(conversation.id)},
        scope_id=conversation.scope_id,
        request_id=UUID(request_id) if request_id else None,
    )


RELAY_MESSAGE = "conversation.relay"


def relay_job(ctx: TenantContext, message: Message, now: datetime, change: int) -> JobDraft | None:
    """Copy a finished message of a shared chat to the other people's copies.

    A copy is never copied again, and the owner's approval and routing questions stay private.
    """
    if (
        message.author_kind == "system"
        or message.status == "streaming"
        or message.provenance.keys() & {"room_message", "approval", "routing", "import_job_id"}
        or (message.content and message.content[0].get("type") == "choice")
    ):
        return None
    return JobDraft(
        "interactive",
        RELAY_MESSAGE,
        now,
        f"{RELAY_MESSAGE}:{message.id}:{change}",
        owner_id=ctx.user_id,
        payload={"message_id": str(message.id)},
    )


def mentioned[T](text: str, named: Iterable[tuple[str, T]]) -> list[T]:
    """Whom a message addresses with ``@name``, in the order they appear.

    The longest name wins where one starts another. A name ending in a Latin letter or digit
    must stop at a word boundary; Chinese has none, so ``@研究伙伴帮我看看`` means 研究伙伴.
    """
    spots: dict[int, T] = {}
    for name, item in sorted(named, key=lambda pair: len(pair[0]), reverse=True):
        if not name.strip():
            continue
        end = r"(?![A-Za-z0-9_-])" if name[-1].isascii() and name[-1].isalnum() else ""
        for match in re.finditer("[@＠]" + re.escape(name) + end, text, re.IGNORECASE):
            spots.setdefault(match.start(), item)
    found: list[T] = []
    for _, item in sorted(spots.items(), key=lambda spot: spot[0]):
        if item not in found:
            found.append(item)
    return found


class ConversationStore(Protocol):
    async def create(
        self, ctx: TenantContext, draft: ConversationDraft, now: datetime
    ) -> Conversation:
        """Unknown scope or bots of someone else raise ``ConversationNotFound``."""
        ...

    async def list_conversations(
        self,
        ctx: TenantContext,
        *,
        archived: bool = False,
        limit: int = 50,
        scope_patterns: tuple[str, ...] | None = None,
        blocked_patterns: tuple[str, ...] = (),
    ) -> list[Conversation]:
        """Most recently active first."""
        ...

    async def get(
        self, ctx: TenantContext, conversation_id: UUID, *, work: UnitOfWork | None = None
    ) -> Conversation | None: ...

    async def keep(self, ctx: TenantContext, conversation_id: UUID, now: datetime) -> Conversation:
        """Turn a live quick thread into a normal chat (project chat in a project scope)."""
        ...

    async def expire_quick(
        self, ctx: TenantContext, conversation_id: UUID, now: datetime
    ) -> datetime | None:
        """Archive or redact an idle quick thread; returns when to check again."""
        ...

    async def update(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        changes: ConversationChanges,
        expected_version: int,
        now: datetime,
    ) -> Conversation: ...

    async def post(
        self,
        ctx: TenantContext,
        draft: MessageDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Message:
        """Add a message; an unknown or archived conversation raises ``ConversationNotFound``."""
        ...

    async def mirror(
        self,
        ctx: TenantContext,
        draft: MessageDraft,
        now: datetime,
        *,
        reply_to_room: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> tuple[Message, bool] | None:
        """Add or refresh the caller's copy of someone else's message (m20 §4.1).

        ``draft.provenance["room_message"]`` names the original. Returns the copy and whether
        it is new, or nothing when an unseen message was already withdrawn.
        """
        ...

    async def messages(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        before: UUID | None = None,
        after: UUID | None = None,
        limit: int = 50,
        task_id: UUID | None = None,
        also_tasks: tuple[UUID, ...] = (),
    ) -> list[Message]:
        """Up to ``limit`` messages older than ``before``, oldest first.

        ``also_tasks`` widens ``task_id`` to the messages of those tasks as well.
        """
        ...

    async def sent(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        before: UUID | None = None,
        limit: int = 200,
    ) -> list[SentMessage]:
        """The user's own messages older than ``before``, oldest first, each cut to 160 characters.

        Withdrawn messages are left out.
        """
        ...

    async def summaries(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        limit: int = 20,
        task_id: UUID | None = None,
    ) -> list[Summary]:
        """Latest coverage first. A task receives only prefixes from its own transcript."""
        raise NotImplementedError

    async def summary_target(
        self, ctx: TenantContext, conversation_id: UUID
    ) -> SummaryTarget | None:
        """Return uncovered committed content. An unavailable conversation raises."""
        raise NotImplementedError

    async def summary_batch(
        self, ctx: TenantContext, target: SummaryTarget, *, idle_before: datetime | None = None
    ) -> SummaryBatch | None:
        raise NotImplementedError

    async def save_summary(
        self,
        ctx: TenantContext,
        target: SummaryTarget,
        summary: Summary,
        *,
        idle_before: datetime | None = None,
        work: UnitOfWork | None = None,
    ) -> bool:
        """Publish once if the revision and predecessor still match the planned batch."""
        raise NotImplementedError

    async def get_message(
        self, ctx: TenantContext, message_id: UUID, *, work: UnitOfWork | None = None
    ) -> Message | None: ...

    async def claim_routing(
        self, ctx: TenantContext, message_id: UUID, now: datetime, *, work: UnitOfWork
    ) -> bool:
        """Record delivery in the same unit of work as the routing side effect."""
        ...

    async def assign_task(
        self, ctx: TenantContext, message_id: UUID, task_id: UUID, *, work: UnitOfWork | None = None
    ) -> None: ...

    async def edit(
        self,
        ctx: TenantContext,
        message_id: UUID,
        content: list[JsonObject],
        text: str,
        now: datetime,
    ) -> Message:
        """Change the caller's own complete user message."""
        ...

    async def finish(
        self,
        ctx: TenantContext,
        message_id: UUID,
        content: list[JsonObject],
        text: str,
        status: Literal["complete", "failed"],
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Message:
        """Write the final content of a streaming bot message."""
        ...

    async def append_stream(
        self, ctx: TenantContext, message_id: UUID, delta: str, *, work: UnitOfWork | None = None
    ) -> Message: ...

    async def redact(self, ctx: TenantContext, message_id: UUID, now: datetime) -> Message: ...

    async def mark_answered(
        self,
        ctx: TenantContext,
        message_id: UUID,
        option_id: str,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        """Record the answer to a bot's choice once; ``False`` if already answered or none."""
        ...

    async def search(self, ctx: TenantContext, text: str, *, limit: int = 20) -> list[Message]: ...
