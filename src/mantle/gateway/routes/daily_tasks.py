"""Hand daily work to a dedicated bot: a visible request in the chat plus a task (0007 §3)."""

from datetime import datetime
from uuid import UUID

from fastapi import Request

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.runtime.followups import topic_at
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import MessageDraft
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import CONTINUES, TaskDraft, TaskNotFound

from ..authentication import identity_database


async def hand_to_bot(
    request: Request,
    ctx: TenantContext,
    *,
    bot_id: UUID,
    conversation_id: UUID,
    text: str,
    title: str,
    brief: str,
    source: str,
    machine: bool = False,
    since: datetime | None = None,
    work: UnitOfWork | None = None,
) -> tuple[UUID, UUID]:
    """Post ``text`` as the user's message and give the bot a task carrying ``brief``.

    The chat must be the user's and the bot one of its members (404 otherwise, as for any
    other account's chat). Returns the message and task ids. ``machine`` marks text the user
    neither wrote nor asked for, so it is never taken as their statement (0016 §2). ``since``
    is when the bot started what this reports on: the task continues that topic (0015 §3.4).
    """
    database = await identity_database(request)
    clock: Clock = request.app.state.daily_clock
    events = PostgresEventLog(database, clock)
    conversations = PostgresConversationStore(database, events)
    conversation = await conversations.get(ctx, conversation_id, work=work)
    if (
        conversation is None
        or conversation.archived_at is not None
        or bot_id not in conversation.bot_ids
    ):
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404)
    tasks = PostgresTaskStore(database, events)
    topic = None if since is None else await topic_at(tasks, ctx, bot_id, conversation.id, since)
    ids: IdSource = request.app.state.daily_ids
    message_id, task_id = ids(), ids()
    now = clock.now()
    try:
        async with database.unit_of_work(ctx, work) as unit:
            await conversations.post(
                ctx,
                MessageDraft(
                    message_id,
                    conversation.id,
                    "user",
                    ctx.user_id,
                    "user",
                    [{"type": "text", "text": text[:4000]}],
                    text[:4000],
                    trust="internal" if machine else None,
                ),
                now,
                work=unit,
            )
            await tasks.create(
                ctx,
                TaskDraft(
                    task_id,
                    bot_id,
                    title[:200],
                    {
                        "kind": "user",
                        "id": str(ctx.user_id),
                        "message_id": str(message_id),
                        "source": source,
                        "trust": "internal",
                        **({} if topic is None else {CONTINUES: str(topic.id)}),
                    },
                    brief[:20000],
                    scope_id=conversation.scope_id
                    if conversation.kind == "project"
                    or (conversation.kind == "quick" and "/project:" in conversation.scope_id)
                    else None,
                    conversation_id=conversation.id,
                ),
                now,
                work=unit,
            )
            await conversations.assign_task(ctx, message_id, task_id, work=unit)
    except TaskNotFound:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "The bot is not available", status_code=422
        ) from None
    if work is None:
        wake_task_dispatch(request)
    return message_id, task_id


def wake_task_dispatch(request: Request) -> None:
    wake = getattr(request.app.state, "supervision_run_wake", None)
    if wake is not None:
        wake.set()
