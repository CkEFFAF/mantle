"""Which finished work a task continues, and what was said in it (0015 §3.4).

A finished task never reopens. A follow-up is a new task whose ``created_by.continues`` names
the one before it; ``null`` there means the request opened a new topic. Tasks without the key
were not placed by the router (triggers, workflows, older tasks).
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.substrate.conversations_protocol import ConversationStore, Message
from mantle.substrate.tasks_protocol import CONTINUES, TERMINAL, Task, TaskFilter, TaskStore

MAX_LINEAGE = 12


def placed(task: Task) -> bool:
    """Whether something decided if this task continues an earlier one."""
    return CONTINUES in task.created_by


def continued_id(task: Task) -> UUID | None:
    try:
        return UUID(str(task.created_by.get(CONTINUES)))
    except ValueError:
        return None


async def lineage(tasks: TaskStore, ctx: TenantContext, task: Task) -> tuple[Task, ...]:
    """The tasks this one continues, nearest first: same bot and same chat only."""
    found: list[Task] = []
    seen = {task.id}
    current = task
    while len(found) < MAX_LINEAGE:
        key = continued_id(current)
        if key is None or key in seen:
            break
        before = await tasks.get(ctx, key)
        if (
            before is None
            or before.bot_id != task.bot_id
            or before.conversation_id is None
            or before.conversation_id != task.conversation_id
        ):
            break
        found.append(before)
        seen.add(key)
        current = before
    return tuple(found)


def _newest(rows: Sequence[Task], start: Task) -> Task:
    """The newest task of the topic. ``rows`` are newest first."""
    topic = {start.id}
    for row in reversed(rows):  # A follow-up is newer than what it continues.
        if continued_id(row) in topic:
            topic.add(row.id)
    return next((row for row in rows if row.id in topic), start)


async def _work_of(
    tasks: TaskStore, ctx: TenantContext, bot_id: UUID, conversation_id: UUID | None
) -> list[Task]:
    return await tasks.list_tasks(
        ctx, TaskFilter(bot_id=bot_id, conversation_id=conversation_id), limit=200
    )


async def latest_of_topic(tasks: TaskStore, ctx: TenantContext, task: Task) -> Task:
    """So a reply to old work joins what came after it."""
    return _newest(await _work_of(tasks, ctx, task.bot_id, task.conversation_id), task)


async def topic_at(
    tasks: TaskStore, ctx: TenantContext, bot_id: UUID, conversation_id: UUID, at: datetime
) -> Task | None:
    """The topic the bot was working on here at that time.

    Reminders and experiments are submitted while a task runs, but do not record which one.
    """
    rows = await _work_of(tasks, ctx, bot_id, conversation_id)
    during = [
        row
        for row in rows
        if row.created_at <= at and (row.status not in TERMINAL or at <= row.updated_at)
    ]
    return _newest(rows, during[0]) if during else None


def _said(message: Message) -> bool:
    return message.status == "complete" and bool(message.text) and message.author_kind != "system"


async def lineage_messages(
    conversations: ConversationStore,
    ctx: TenantContext,
    line: tuple[Task, ...],
    *,
    limit: int,
    before: UUID | None = None,
) -> list[Message]:
    """The latest messages of the continued tasks, oldest first."""
    if not line or limit < 1:
        return []
    chat = line[0].conversation_id
    if chat is None:
        return []
    keys = {task.id for task in line}
    page = await conversations.messages(
        ctx,
        chat,
        limit=limit,
        before=before,
        task_id=line[0].id,
        also_tasks=tuple(task.id for task in line[1:]),
    )
    found = {message.id: message for message in page if _said(message)}
    if len(page) < limit:
        # A message to several bots is filed under one task but started each of them.
        for task in line:
            linked = task.created_by.get("message_id")
            try:
                key = UUID(str(linked)) if linked else None
            except ValueError:
                continue
            if key is None or key in found or (before is not None and key >= before):
                continue
            message = await conversations.get_message(ctx, key)
            if (
                message is not None
                and message.conversation_id == chat
                and message.author_kind == "user"
                and message.task_id is not None
                and message.task_id not in keys
                and _said(message)
            ):
                found[key] = message
    return [found[key] for key in sorted(found)][-limit:]
