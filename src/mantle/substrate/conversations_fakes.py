"""In-memory conversations and messages."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from mantle.core.grants import scope_matches
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .conversations_protocol import (
    QUICK_IDLE,
    SUMMARY_BATCH_SIZE,
    Conversation,
    ConversationArchived,
    ConversationChanges,
    ConversationConflict,
    ConversationDraft,
    ConversationKind,
    ConversationNotFound,
    Message,
    MessageDraft,
    MessageNotFound,
    SentMessage,
    Summary,
    SummaryBatch,
    SummaryTarget,
    conversation_event,
    message_event,
    quick_job,
    quick_step,
    relay_job,
    summary_event,
)
from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .jobs_protocol import JobDraft
from .protocol import UnitOfWork

type Ownership = Callable[[TenantContext, UUID], bool]
"""Whether the caller owns a bot."""
type ScopeCheck = Callable[[TenantContext, str], bool]


class InMemoryConversationStore:
    def __init__(
        self, events: InMemoryEventLog, owns_bot: Ownership, scope_exists: ScopeCheck
    ) -> None:
        self._events = events
        self._owns_bot = owns_bot
        self._scope_exists = scope_exists
        self._conversations: dict[UUID, tuple[UUID, Conversation]] = {}
        self._messages: dict[UUID, tuple[UUID, Message]] = {}
        self._routed: set[UUID] = set()
        self._summaries: dict[UUID, tuple[UUID, Summary]] = {}
        self._summary_revisions: dict[UUID, int] = {}
        self.jobs: list[JobDraft] = []

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    def _mine(self, ctx: TenantContext, conversation_id: UUID) -> Conversation | None:
        found = self._conversations.get(conversation_id)
        return None if found is None or found[0] != ctx.user_id else found[1]

    async def create(
        self, ctx: TenantContext, draft: ConversationDraft, now: datetime
    ) -> Conversation:
        bots = list(dict.fromkeys(draft.bot_ids))
        root = f"user:{ctx.user_id}"
        is_project = draft.scope_id.rsplit("/", 1)[-1].startswith("project:")
        kind_matches = (
            (draft.kind == "direct" and draft.scope_id == root)
            or (draft.kind == "project" and is_project)
            or (draft.kind in ("quick", "group") and (draft.scope_id == root or is_project))
        )
        if (
            not kind_matches
            or not self._scope_exists(ctx, draft.scope_id)
            or not all(self._owns_bot(ctx, bot) for bot in bots)
        ):
            raise ConversationNotFound
        conversation = Conversation(
            draft.id, draft.kind, draft.scope_id, draft.title, bots, [], None, None, 1, now, now
        )
        self._conversations[draft.id] = (ctx.user_id, conversation)
        await self._events.append(
            ctx, conversation_event(ctx, conversation, "conversation.created")
        )
        if conversation.kind == "quick":
            self.jobs.append(quick_job(ctx, conversation.id, now + QUICK_IDLE))
        return conversation

    async def keep(self, ctx: TenantContext, conversation_id: UUID, now: datetime) -> Conversation:
        current = self._mine(ctx, conversation_id)
        if current is None or current.kind != "quick" or current.archived_at is not None:
            raise ConversationNotFound
        kind: ConversationKind = "project" if "/project:" in current.scope_id else "direct"
        kept = replace(current, kind=kind, version=current.version + 1, updated_at=now)
        self._conversations[conversation_id] = (ctx.user_id, kept)
        await self._events.append(ctx, conversation_event(ctx, kept, "conversation.updated"))
        return kept

    async def expire_quick(
        self, ctx: TenantContext, conversation_id: UUID, now: datetime
    ) -> datetime | None:
        current = self._mine(ctx, conversation_id)
        if current is None or current.kind != "quick":
            return None
        action, again = quick_step(
            current.archived_at, current.last_message_at, current.created_at, now
        )
        if action == "archive":
            archived = replace(
                current, archived_at=now, version=current.version + 1, updated_at=now
            )
            self._conversations[conversation_id] = (ctx.user_id, archived)
        elif action == "purge":
            for key, (owner, message) in list(self._messages.items()):
                if owner == ctx.user_id and message.conversation_id == conversation_id:
                    self._messages[key] = (
                        owner,
                        replace(message, content=[], text="", status="redacted", edited_at=now),
                    )
        return again

    async def list_conversations(
        self,
        ctx: TenantContext,
        *,
        archived: bool = False,
        limit: int = 50,
        scope_patterns: tuple[str, ...] | None = None,
        blocked_patterns: tuple[str, ...] = (),
    ) -> list[Conversation]:
        found = [
            c
            for owner, c in self._conversations.values()
            if owner == ctx.user_id
            and c.kind != "quick"
            and (c.archived_at is not None) == archived
            and (
                scope_patterns is None
                or (
                    any(scope_matches(pattern, c.scope_id) for pattern in scope_patterns)
                    and not any(scope_matches(pattern, c.scope_id) for pattern in blocked_patterns)
                )
            )
        ]
        found.sort(key=lambda c: str(c.id))
        found.sort(key=lambda c: c.created_at, reverse=True)
        found.sort(key=lambda c: (c.last_message_at is not None, c.last_message_at), reverse=True)
        return [
            replace(c, latest=self._latest(ctx, c.id)) for c in found[: max(1, min(limit, 200))]
        ]

    def _latest(self, ctx: TenantContext, conversation_id: UUID) -> str | None:
        said = [
            m
            for m in self._conversation_messages(ctx, conversation_id)
            if m.status == "complete" and m.role in ("user", "assistant")
        ]
        return max(said, key=lambda m: m.id).text[:120] if said else None

    async def get(
        self, ctx: TenantContext, conversation_id: UUID, *, work: UnitOfWork | None = None
    ) -> Conversation | None:
        return self._mine(ctx, conversation_id)

    async def update(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        changes: ConversationChanges,
        expected_version: int,
        now: datetime,
    ) -> Conversation:
        current = self._mine(ctx, conversation_id)
        if current is None:
            raise ConversationNotFound
        bots = current.bot_ids if changes.bot_ids is None else list(dict.fromkeys(changes.bot_ids))
        if not all(self._owns_bot(ctx, bot) for bot in bots):
            raise ConversationNotFound
        if current.version != expected_version:
            raise ConversationConflict(current.version)
        archived_at = current.archived_at
        if changes.archived is not None:
            archived_at = (archived_at or now) if changes.archived else None
        conversation = replace(
            current,
            title=current.title if changes.title is None else changes.title,
            bot_ids=bots,
            archived_at=archived_at,
            version=current.version + 1,
            updated_at=now,
        )
        self._conversations[conversation_id] = (ctx.user_id, conversation)
        if archived_at != current.archived_at:
            self._summary_revisions[conversation_id] = (
                self._summary_revisions.get(conversation_id, 0) + 1
            )
        await self._events.append(
            ctx, conversation_event(ctx, conversation, "conversation.updated")
        )
        return conversation

    async def post(
        self,
        ctx: TenantContext,
        draft: MessageDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Message:
        conversation = self._mine(ctx, draft.conversation_id)
        if conversation is None:
            raise ConversationNotFound
        if conversation.archived_at is not None:
            raise ConversationArchived
        if draft.reply_to is not None:
            parent = await self.get_message(ctx, draft.reply_to)
            if parent is None or parent.conversation_id != conversation.id:
                raise ConversationNotFound
        if draft.thread_id is not None:
            raise ConversationNotFound
        trust, provenance = draft.source()
        message = Message(
            id=draft.id,
            conversation_id=draft.conversation_id,
            thread_id=draft.thread_id,
            author_kind=draft.author_kind,
            author_id=draft.author_id,
            role=draft.role,
            content=list(draft.content),
            text=draft.text,
            task_id=draft.task_id,
            run_id=draft.run_id,
            reply_to=draft.reply_to,
            status=draft.status,
            trust=trust,
            edited_at=None,
            created_at=now,
            provenance=provenance,
        )
        async with self._work(ctx, work) as unit:
            await self._events.append(
                ctx,
                message_event(
                    ctx, conversation.scope_id, message, "message.created", actor=draft.actor()
                ),
                uow=unit,
            )
            self._messages[message.id] = (ctx.user_id, message)
            last = conversation.last_message_at
            self._conversations[conversation.id] = (
                ctx.user_id,
                replace(conversation, last_message_at=now if last is None else max(last, now)),
            )

            def undo() -> None:
                self._messages.pop(message.id, None)
                self._conversations[conversation.id] = (ctx.user_id, conversation)

            unit.undo.append(undo)
            self._relay(ctx, message, now)
        return message

    def _relay(self, ctx: TenantContext, message: Message, now: datetime) -> None:
        conversation = self._mine(ctx, message.conversation_id)
        if conversation is not None and conversation.members:
            job = relay_job(ctx, message, now, len(self.jobs))
            if job is not None:
                self.jobs.append(job)

    async def mirror(
        self,
        ctx: TenantContext,
        draft: MessageDraft,
        now: datetime,
        *,
        reply_to_room: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> tuple[Message, bool] | None:
        def copy_of(original: str) -> Message | None:
            for message in self._conversation_messages(ctx, draft.conversation_id):
                if str(message.provenance.get("room_message", message.id)) == original:
                    return message
            return None

        if self._mine(ctx, draft.conversation_id) is None:
            raise ConversationNotFound
        found = copy_of(str(draft.provenance["room_message"]))
        if found is not None:
            if found.status != "redacted" and (found.text, found.status) != (
                draft.text,
                draft.status,
            ):
                found = replace(
                    found,
                    content=list(draft.content),
                    text=draft.text,
                    status=draft.status,
                    edited_at=now,
                )
                found = await self._store(ctx, found, "message.updated", work=work)
            return found, False
        if draft.status == "redacted":
            return None
        parent = None if reply_to_room is None else copy_of(str(reply_to_room))
        posted = replace(draft, reply_to=None if parent is None else parent.id)
        return await self.post(ctx, posted, now, work=work), True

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
        found = sorted(
            (
                m
                for owner, m in self._messages.values()
                if owner == ctx.user_id
                and m.conversation_id == conversation_id
                and (before is None or m.id < before)
                and (after is None or m.id > after)
                and (task_id is None or m.task_id == task_id or m.task_id in also_tasks)
            ),
            key=lambda m: m.id,
        )
        return found[-max(1, min(limit, 200)) :]

    async def sent(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        before: UUID | None = None,
        limit: int = 200,
    ) -> list[SentMessage]:
        found = sorted(
            (
                m
                for owner, m in self._messages.values()
                if owner == ctx.user_id
                and m.conversation_id == conversation_id
                and (before is None or m.id < before)
                and m.author_kind == "user"
                and m.author_id == ctx.user_id
                and m.status == "complete"
            ),
            key=lambda m: m.id,
        )
        return [
            SentMessage(m.id, m.text[:160], m.created_at) for m in found[-max(1, min(limit, 200)) :]
        ]

    def _conversation_messages(self, ctx: TenantContext, conversation_id: UUID) -> list[Message]:
        return [
            message
            for owner, message in self._messages.values()
            if owner == ctx.user_id and message.conversation_id == conversation_id
        ]

    async def summaries(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        limit: int = 20,
        task_id: UUID | None = None,
    ) -> list[Summary]:
        foreign = [
            message.id
            for message in self._conversation_messages(ctx, conversation_id)
            if task_id is not None
            and message.task_id != task_id
            and message.status == "complete"
            and message.text
        ]
        found = [
            summary
            for owner, summary in self._summaries.values()
            if owner == ctx.user_id
            and summary.conversation_id == conversation_id
            and not any(message_id <= summary.upto_message_id for message_id in foreign)
        ]
        return sorted(
            found,
            key=lambda summary: (summary.upto_message_id, summary.created_at, summary.id),
            reverse=True,
        )[: max(1, min(limit, 100))]

    async def summary_target(
        self, ctx: TenantContext, conversation_id: UUID
    ) -> SummaryTarget | None:
        conversation = self._mine(ctx, conversation_id)
        if conversation is None:
            raise ConversationNotFound
        if conversation.archived_at is not None:
            raise ConversationArchived
        messages = self._conversation_messages(ctx, conversation_id)
        pending = min((m.id for m in messages if m.status == "streaming"), default=None)
        boundary = max(
            (
                m.id
                for m in messages
                if m.status == "complete" and m.text and (pending is None or m.id < pending)
            ),
            default=None,
        )
        latest = await self.summaries(ctx, conversation_id, limit=1)
        after = latest[0].upto_message_id if latest else None
        if boundary is None or (after is not None and after >= boundary):
            return None
        return SummaryTarget(
            conversation_id, self._summary_revisions.get(conversation_id, 0), after, boundary
        )

    async def summary_batch(
        self, ctx: TenantContext, target: SummaryTarget, *, idle_before: datetime | None = None
    ) -> SummaryBatch | None:
        conversation = self._mine(ctx, target.conversation_id)
        if (
            conversation is None
            or conversation.archived_at is not None
            or self._summary_revisions.get(conversation.id, 0) != target.revision
            or (
                idle_before is not None
                and (
                    conversation.last_message_at is None
                    or conversation.last_message_at > idle_before
                )
            )
        ):
            return None
        latest = await self.summaries(ctx, conversation.id, limit=1)
        previous = latest[0] if latest else None
        if (None if previous is None else previous.upto_message_id) != target.after_id:
            return None
        messages = sorted(
            (
                m
                for m in self._conversation_messages(ctx, conversation.id)
                if target.covers(m.id) and m.status == "complete" and m.text
            ),
            key=lambda message: message.id,
        )[:SUMMARY_BATCH_SIZE]
        return SummaryBatch(conversation.scope_id, previous, messages)

    async def save_summary(
        self,
        ctx: TenantContext,
        target: SummaryTarget,
        summary: Summary,
        *,
        idle_before: datetime | None = None,
        work: UnitOfWork | None = None,
    ) -> bool:
        if summary.conversation_id != target.conversation_id or not target.covers(
            summary.upto_message_id
        ):
            return False
        async with self._work(ctx, work) as unit:
            batch = await self.summary_batch(ctx, target, idle_before=idle_before)
            if batch is None or not any(m.id == summary.upto_message_id for m in batch.messages):
                return False
            await self._events.append(ctx, summary_event(ctx, batch.scope_id, summary), uow=unit)
            self._summaries[summary.id] = (ctx.user_id, summary)
            unit.undo.append(lambda: self._summaries.__delitem__(summary.id))
        return True

    async def get_message(
        self, ctx: TenantContext, message_id: UUID, *, work: UnitOfWork | None = None
    ) -> Message | None:
        found = self._messages.get(message_id)
        return None if found is None or found[0] != ctx.user_id else found[1]

    async def claim_routing(
        self, ctx: TenantContext, message_id: UUID, now: datetime, *, work: UnitOfWork
    ) -> bool:
        unit = self._events._check_unit(ctx, work)
        message = await self.get_message(ctx, message_id)
        if message is None or message.status != "complete" or message_id in self._routed:
            return False
        self._routed.add(message_id)
        unit.undo.append(lambda: self._routed.remove(message_id))
        return True

    async def assign_task(
        self, ctx: TenantContext, message_id: UUID, task_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._work(ctx, work) as unit:
            current = await self.get_message(ctx, message_id)
            if current is None or current.status != "complete" or current.author_kind != "user":
                return
            if current.task_id != task_id:
                await self._updated(ctx, unit, current, replace(current, task_id=task_id))

    async def _updated(
        self, ctx: TenantContext, unit: _MemoryUnitOfWork, before: Message, after: Message
    ) -> None:
        conversation = self._mine(ctx, after.conversation_id)
        assert conversation is not None
        await self._events.append(
            ctx, message_event(ctx, conversation.scope_id, after, "message.updated"), uow=unit
        )
        self._messages[after.id] = (ctx.user_id, after)
        unit.undo.append(lambda: self._messages.__setitem__(before.id, (ctx.user_id, before)))

    async def _store(
        self,
        ctx: TenantContext,
        message: Message,
        event_type: str,
        *,
        work: UnitOfWork | None = None,
        delta_start: int | None = None,
        activity_at: datetime | None = None,
    ) -> Message:
        async with self._work(ctx, work) as unit:
            previous = self._messages[message.id]
            conversation = self._mine(ctx, message.conversation_id)
            assert conversation is not None
            await self._events.append(
                ctx,
                message_event(
                    ctx, conversation.scope_id, message, event_type, delta_start=delta_start
                ),
                uow=unit,
            )
            self._messages[message.id] = (ctx.user_id, message)
            unit.undo.append(lambda: self._messages.__setitem__(message.id, previous))
            if activity_at is not None:
                last = conversation.last_message_at
                self._conversations[conversation.id] = (
                    ctx.user_id,
                    replace(
                        conversation,
                        last_message_at=activity_at if last is None else max(last, activity_at),
                    ),
                )
                unit.undo.append(
                    lambda: self._conversations.__setitem__(
                        conversation.id, (ctx.user_id, conversation)
                    )
                )
            old = previous[1]
            if old.status == "complete" and (
                old.text != message.text or old.status != message.status
            ):
                self._invalidate_summaries(ctx, unit, message)
            self._relay(ctx, message, self._relay_time(message))
        return message

    @staticmethod
    def _relay_time(message: Message) -> datetime:
        return message.edited_at or message.created_at

    def _invalidate_summaries(
        self, ctx: TenantContext, unit: _MemoryUnitOfWork, message: Message
    ) -> None:
        conversation_id = message.conversation_id
        revision = self._summary_revisions.get(conversation_id, 0)
        self._summary_revisions[conversation_id] = revision + 1
        removed = {
            key: item
            for key, item in self._summaries.items()
            if item[0] == ctx.user_id
            and item[1].conversation_id == conversation_id
            and item[1].upto_message_id >= message.id
        }
        for key in removed:
            del self._summaries[key]

        def undo() -> None:
            self._summary_revisions[conversation_id] = revision
            self._summaries.update(removed)

        unit.undo.append(undo)

    async def edit(
        self,
        ctx: TenantContext,
        message_id: UUID,
        content: list[JsonObject],
        text: str,
        now: datetime,
    ) -> Message:
        current = await self.get_message(ctx, message_id)
        if (
            current is None
            or current.author_kind != "user"
            or current.author_id != ctx.user_id
            or current.status != "complete"
        ):
            raise MessageNotFound
        updated = replace(current, content=list(content), text=text, edited_at=now)
        return await self._store(ctx, updated, "message.updated", activity_at=now)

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
        current = await self.get_message(ctx, message_id)
        if current is None or current.status != "streaming":
            raise MessageNotFound
        updated = replace(current, content=list(content), text=text, status=status)
        return await self._store(ctx, updated, "message.completed", work=work, activity_at=now)

    async def append_stream(
        self, ctx: TenantContext, message_id: UUID, delta: str, *, work: UnitOfWork | None = None
    ) -> Message:
        current = await self.get_message(ctx, message_id)
        if current is None or current.status != "streaming" or current.author_kind != "bot":
            raise MessageNotFound
        if not delta:
            return current
        text = current.text + delta
        updated = replace(current, text=text, content=[{"type": "text", "text": text}])
        return await self._store(
            ctx, updated, "message.delta", work=work, delta_start=len(current.text)
        )

    async def redact(self, ctx: TenantContext, message_id: UUID, now: datetime) -> Message:
        current = await self.get_message(ctx, message_id)
        if current is None or current.status == "redacted":
            raise MessageNotFound
        updated = replace(current, content=[], text="", status="redacted", edited_at=now)
        return await self._store(ctx, updated, "message.updated", activity_at=now)

    def wake_questions(
        self, ctx: TenantContext, bot_id: UUID, conversation_id: UUID | None, scope_id: str | None
    ) -> tuple[UUID, ...]:
        matches = []
        for owner, message in self._messages.values():
            if owner != ctx.user_id or message.author_kind != "bot" or message.author_id != bot_id:
                continue
            chat = self._mine(ctx, message.conversation_id)
            if (
                not chat
                or chat.archived_at
                or not (
                    chat.id == conversation_id if conversation_id else chat.scope_id == scope_id
                )
            ):
                continue
            if (
                message.status == "complete"
                and message.provenance.get("routing") == "ask"
                and message.content
                and message.content[0].get("type") == "choice"
                and message.content[0].get("answered") is None
            ):
                matches.append(message)
        matches.sort(key=lambda item: (-item.created_at.timestamp(), item.id))
        return tuple(item.id for item in matches[:8])

    async def mark_answered(
        self,
        ctx: TenantContext,
        message_id: UUID,
        option_id: str,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        async with self._work(ctx, work) as unit:
            current = await self.get_message(ctx, message_id)
            if (
                current is None
                or current.status != "complete"
                or (
                    current.author_kind != "bot"
                    and not (
                        current.author_kind == "system" and "memory_question" in current.provenance
                    )
                )
                or not current.content
                or current.content[0].get("type") != "choice"
                or current.content[0].get("answered") is not None
            ):
                return False
            options = current.content[0].get("options")
            if not isinstance(options, list) or not any(
                isinstance(option, dict) and option.get("id") == option_id for option in options
            ):
                return False
            first = {**current.content[0], "answered": option_id}
            updated = replace(current, content=[first, *current.content[1:]])
            await self._updated(ctx, unit, current, updated)
            return True

    async def search(self, ctx: TenantContext, text: str, *, limit: int = 20) -> list[Message]:
        words = [word.lower() for word in text.split() if word]
        found = [
            replace(m, search_scope=self._conversations[m.conversation_id][1].scope_id)
            for owner, m in self._messages.values()
            if owner == ctx.user_id
            and m.status != "redacted"
            and self._conversations[m.conversation_id][1].kind != "quick"
            and words
            and all(word in m.text.lower() for word in words)
        ]
        return sorted(found, key=lambda m: m.id, reverse=True)[: max(1, min(limit, 50))]
