"""Real queue, private task, domain checks and feedback with a local scripted model."""

import json

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import FastAPI
from test_duty_store import ALICE, BOT, NOW
from test_duty_store import pg_duties as pg_duties
from test_duty_store import task_db as task_db

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.gateway import duty_jobs
from mantle.gateway.routes.duties import Duties, Feedback
from mantle.learning.sources import Sources
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import DutyConflict
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.tasks import PostgresTaskStore


@pytest.mark.integration
async def test_private_source_to_review_and_memory(
    migrated_database: DatabaseUrls,
    task_db: Database,
    pg_duties: PostgresDutyStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = FakeClock(NOW)
    ids = UUID7Source(clock)
    app = FastAPI()
    app.state.supervision_clock = clock
    app.state.supervision_ids = ids
    app.state.model_router = object()
    api = Duties(task_db, clock, ids)
    duty = "learning.extract"
    bot = await api.bot(ALICE, duty, BOT)
    sources = Sources(PostgresLearningStore(task_db), ids, clock.now)
    calls: list[ModelCall] = []
    try:
        source = await sources.add(ALICE, "Indexes", "A unique index disallows duplicates.")

        class Local:
            async def stream(self, ctx: object, call: ModelCall):
                calls.append(call)
                data = {"source_id": str(source.id), "nodes": [{"label": "Indexes"}], "links": []}
                yield ModelPiece("done", reply=ModelReply(json.dumps(data), (), "scripted"))

        monkeypatch.setattr(duty_jobs, "RouterCaller", lambda router: Local())
        worker = duty_jobs.duty_worker(app, task_db)
        draft = await api.submit(ALICE, duty, source.id, bot, {})
        assert await worker.run_once() >= 1
        result = await pg_duties.get(ALICE, draft.id)
        assert result.status == "done" and result.output and result.output["status"] == "draft"
        ordinary = await PostgresTaskStore(task_db, api.events).get(ALICE, draft.id)
        assert ordinary.conversation_id is None and source.text not in ordinary.description
        assert len(calls) == 1 and calls[0].conversation_id is None and calls[0].task_id == draft.id
        review = Feedback(decision="modify", note="Prefer short names")
        await api.review(ALICE, draft.id, review)
        with pytest.raises(DutyConflict):
            await api.review(ALICE, draft.id, review)
        records = await PostgresMemoryStore(task_db, api.events).list_items(ALICE, bot.scope_id)
        assert len(records) == 1 and records[0].authority_bot_id == bot.id
        assert source.text not in records[0].content
        second = await api.submit(ALICE, duty, source.id, bot, {})
        assert await worker.run_once() >= 1
        assert (await pg_duties.get(ALICE, second.id)).status == "done"
        assert "Prefer short names" in calls[-1].messages[-1].content
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as db:
            db.execute("DELETE FROM public.learn_sources WHERE owner_id=%s", (ALICE.user_id,))
            db.execute("DELETE FROM public.memory_items WHERE owner_id=%s", (ALICE.user_id,))
