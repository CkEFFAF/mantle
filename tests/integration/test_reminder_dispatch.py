"""From the native tool through PostgreSQL jobs to a single bounded, offline model call."""

import json
from collections.abc import AsyncIterator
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
from mantle.runtime.fakes import ScriptedModel
from mantle.runtime.model import ModelReply
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.reminders_protocol import REMIND

pytestmark = pytest.mark.integration
PRIVATE = "核对实验进度 6617"


@pytest.fixture
async def reminders(
    project: Project, migrated_database: DatabaseUrls
) -> AsyncIterator[PostgresReminderStore]:
    try:
        yield PostgresReminderStore(project.database, project.events)
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM admin.jobs WHERE owner_id=%s AND kind IN ('bot.reminder.wake','duty.run')",
                (ALICE.user_id,),
            )


@pytest.mark.parametrize("mode", ["advice", "cancel", "revoke", "malformed"])
async def test_reminder_through_duty_queue(
    project: Project, reminders: PostgresReminderStore, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = await project.invoke(REMIND, {"after": 20, "note": PRIVATE})
    assert result.ok and "pending" in result.content and PRIVATE not in result.content
    project.clock.advance(timedelta(seconds=1))
    assert await project.invoke(REMIND, {"after": 20, "note": PRIVATE}) == result
    (pending,) = await reminders.reminders(ALICE, NESTED, BOT)
    assert pending.due_at == NOW + timedelta(seconds=20)
    assert pending.note == PRIVATE and pending.status == "pending" and pending.task_id is None
    app = FastAPI()
    app.state.supervision_clock = project.clock
    serial = count(12000)
    app.state.supervision_ids = lambda: uid(next(serial))
    reply = {"advice": "仅为建议，请核对曲线"}
    if mode == "malformed":
        reply["action"] = "stop"
    model = ScriptedModel([ModelReply(json.dumps(reply), (), "sim")])
    monkeypatch.setattr(duty_jobs, "process_router", lambda *_: model)
    monkeypatch.setattr(duty_jobs, "RouterCaller", lambda caller: caller)
    worker = duty_jobs.duty_worker(app, project.database)
    assert not await worker.run_once()
    await reminders.decide(ALICE, NESTED, pending.id, "confirm", 1, project.clock.now())
    assert not await worker.run_once()
    if mode == "cancel":
        await reminders.decide(ALICE, NESTED, pending.id, "cancel", 2, project.clock.now())
    project.clock.advance(timedelta(seconds=19))
    assert await worker.run_once() == 1
    assert not model.calls
    (scheduled,) = await reminders.reminders(ALICE, NESTED, BOT)
    if mode == "cancel":
        assert scheduled.status == "cancelled" and scheduled.task_id is None
        assert not await worker.run_once() and not model.calls
        return
    assert scheduled.status == "dispatched" and scheduled.task_id
    # Simulate a duplicate wake and tool revocation while the model job waits.
    await reminders.wake(ALICE, scheduled.id, uid(28000), project.clock.now())
    if mode == "revoke":
        await project.bots.update(ALICE, BOT, BotChanges(tools=()), None, project.clock.now())
    assert await worker.run_once() == 1
    assert not await worker.run_once()
    task = await PostgresDutyStore(project.database).get(ALICE, scheduled.task_id)
    (final,) = await reminders.reminders(ALICE, NESTED, BOT)
    assert final.task_status == task.status and final.task_id == scheduled.task_id
    events = await project.events.list(ALICE, scope_id=NESTED)
    changes = [e.payload for e in events if e.type == "research.reminder.changed"]
    assert changes == [{"id": str(pending.id)}] * 4
    assert PRIVATE not in repr((events, final))
    if mode != "advice":
        assert task.status == "failed" and not task.output and final.advice is None
        assert len(model.calls) == (0 if mode == "revoke" else 1)
        return
    assert task.status == "done" and task.output == {**reply, "verified": False}
    assert final.advice == reply["advice"]
    (call,) = model.calls
    assert call.bot_id == BOT and call.scope_id == NESTED
    assert not call.tools and not call.conversation_id and call.max_output_tokens == 1024
    assert call.messages[-1].trust == "untrusted"
    assert json.loads(call.messages[-1].content) == {
        "note": PRIVATE,
        "context_refs": [],
        "version": 1,
        "reserved_tokens": 5000,
    }
