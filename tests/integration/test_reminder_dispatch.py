"""From the native tool through the PostgreSQL job to a wake-up in the bot's chat (m32 §0.4)."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from itertools import count

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import FastAPI
from research_fixtures import NOW, uid
from test_research_candidates_store import BOT, NESTED
from test_research_candidates_store import candidate_db as candidate_db
from test_research_runtime import Project
from test_research_runtime import project as project
from test_task_store import ALICE
from test_task_store import task_db as task_db

from mantle.gateway import duty_jobs
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationChanges, ConversationDraft
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.reminders_protocol import REMIND
from mantle.substrate.tasks import PostgresTaskStore

pytestmark = pytest.mark.integration
PRIVATE = "核对实验进度 6617"
CHAT = uid(11900)


@pytest.fixture
async def reminders(
    project: Project, migrated_database: DatabaseUrls
) -> AsyncIterator[PostgresReminderStore]:
    try:
        yield PostgresReminderStore(project.database, project.events)
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                """DELETE FROM admin.jobs AS job USING public.bot_reminders AS reminder
                   WHERE job.owner_id=reminder.owner_id AND reminder.owner_id=%s
                     AND reminder.conversation_id=%s AND job.kind='bot.reminder.wake'
                     AND job.payload->>'reminder_id'=reminder.id::text""",
                (ALICE.user_id, CHAT),
            )


@pytest.mark.parametrize("mode", ["wake", "cancel", "archived"])
async def test_reminder_wakes_the_bot_in_its_chat(
    project: Project, reminders: PostgresReminderStore, mode: str
) -> None:
    chat = CHAT
    conversations = PostgresConversationStore(project.database, project.events)
    await conversations.create(
        ALICE, ConversationDraft(chat, "project", NESTED, None, (BOT,)), project.clock.now()
    )
    async with project.database.tenant_transaction(ALICE) as conn:
        await conn.execute(
            "UPDATE public.tasks SET conversation_id=$1 WHERE id=$2", chat, project.ctx.task.id
        )
    project.ctx = replace(project.ctx, task=replace(project.ctx.task, conversation_id=chat))
    result = await project.invoke(REMIND, {"after": 20, "note": PRIVATE})
    assert result.ok and "scheduled" in result.content and PRIVATE not in result.content
    project.clock.advance(timedelta(seconds=1))
    assert await project.invoke(REMIND, {"after": 20, "note": PRIVATE}) == result
    (scheduled,) = await reminders.reminders(ALICE, NESTED, BOT)
    assert scheduled.due_at == NOW + timedelta(seconds=20) and scheduled.status == "scheduled"
    assert scheduled.note == PRIVATE and scheduled.conversation_id == chat
    app = FastAPI()
    app.state.supervision_clock = project.clock
    serial = count(12000)
    app.state.supervision_ids = lambda: uid(next(serial))
    worker = duty_jobs.duty_worker(app, project.database)
    assert not await worker.run_once()  # not due yet
    if mode == "cancel":
        await reminders.decide(ALICE, NESTED, scheduled.id, "cancel", 1, project.clock.now())
    if mode == "archived":
        await conversations.update(
            ALICE, chat, ConversationChanges(archived=True), 1, project.clock.now()
        )
    project.clock.advance(timedelta(seconds=19))
    assert await worker.run_once() == 1
    (final,) = await reminders.reminders(ALICE, NESTED, BOT)
    messages = await conversations.messages(ALICE, chat, limit=10)
    if mode != "wake":
        assert final.status == ("cancelled" if mode == "cancel" else "failed")
        assert final.task_id is None and not messages
        return
    assert final.status == "dispatched" and final.task_id
    task = await PostgresTaskStore(project.database, project.events).get(ALICE, final.task_id)
    assert task and task.bot_id == BOT and task.conversation_id == chat
    assert PRIVATE in task.description and task.status == "queued"
    (wake,) = messages
    # The wake continues the work that set the reminder (0015 §3.4).
    assert task.created_by["continues"] == str(project.ctx.task.id)
    assert "自提醒到期" in wake.text and PRIVATE not in wake.text
    assert wake.task_id == final.task_id
    # A duplicate wake changes nothing.
    await reminders.wake(ALICE, final.id, uid(28000), project.clock.now())
    assert len(await conversations.messages(ALICE, chat, limit=10)) == 1
    events = await project.events.list(ALICE, scope_id=NESTED)
    changes = [e.payload for e in events if e.type == "research.reminder.changed"]
    assert changes == [{"id": str(final.id)}] * 2
