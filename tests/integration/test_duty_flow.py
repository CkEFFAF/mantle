"""Real queue, private task, domain checks and feedback with a local scripted model."""

import json
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import FastAPI
from test_duty_store import ALICE, BOB, BOT, NOW
from test_duty_store import pg_duties as pg_duties
from test_duty_store import task_db as task_db

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.gateway import duty_jobs
from mantle.gateway.routes.duties import Duties, Feedback, SendBack
from mantle.learning.sources import Sources
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import DutyConflict
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_protocol import LearningConflict, LearningNotFound, Space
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


@pytest.mark.integration
async def test_a_drawing_goes_back_and_forth_until_it_is_right(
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
    duty, space, titles = "learning.visual", ids(), iter(("first", "second", "third"))
    calls: list[ModelCall] = []

    class Local:
        async def stream(self, ctx: object, call: ModelCall):
            calls.append(call)
            data = {
                "space_id": str(space),
                "key": "pair",
                "title": next(titles),
                "kind": "flow",
                "spec": {
                    "story": {
                        "idea": "Identify the first item",
                        "example": "One box",
                        "beats": [{"who": "Box", "does": "Appears", "change": "Box is visible"}],
                    },
                    "components": [{"type": "box"}],
                    "steps": [{"caption": "1"}],
                },
                "explanation": {
                    "what": "why",
                    "steps": ["1"],
                    "legend": "legend",
                    "remember": "yes",
                    "myths": ["a", "b"],
                    "quiz": {"q": "Q", "a": "A"},
                },
            }
            yield ModelPiece("done", reply=ModelReply(json.dumps(data), (), "scripted"))

    monkeypatch.setattr(duty_jobs, "RouterCaller", lambda router: Local())
    worker = duty_jobs.duty_worker(app, task_db)
    store = api.learning.visuals.store
    try:
        await PostgresLearningStore(task_db).save_space(
            ALICE, Space(space, "Study", "interview"), clock.now()
        )
        first = await api.submit(ALICE, duty, space, await api.bot(ALICE, duty, BOT), {})
        with pytest.raises(DutyConflict):
            await api.redo(ALICE, first.id, "图例写清楚")
        assert await worker.run_once() >= 1
        second = await api.redo(ALICE, first.id, "图例写清楚")
        done = await pg_duties.get(ALICE, first.id)
        assert done.feedback == {"decision": "modify", "note": "图例写清楚"} and done.output
        key = UUID(str(done.output["draft_id"]))
        assert (await store.get_visual(ALICE, key)).status == "rejected"
        with pytest.raises(DutyConflict):
            await api.redo(ALICE, first.id, "又一次")
        assert await worker.run_once() >= 1
        assert (await pg_duties.get(ALICE, second.id)).status == "done"
        asked = calls[-1].messages[-1].content
        assert "图例写清楚" in asked and "first" in asked
        redrawn = await store.get_visual(ALICE, key)
        assert (redrawn.status, redrawn.title) == ("candidate", "second")
        approved = await api.learning.visuals.decide(ALICE, key, "approve", "", redrawn.version)
        words = SendBack(note="再大一点", version=approved.version)
        with pytest.raises(LearningNotFound):
            await api.send_back(BOB, "visual", key, words)
        with pytest.raises(LearningConflict):
            newer = SendBack(note="x", version=approved.version + 1)
            await api.send_back(ALICE, "visual", key, newer)
        await api.send_back(ALICE, "visual", key, words)
        assert await worker.run_once() >= 1
        assert await store.get_visual(ALICE, key) == approved
        (new,) = await store.visuals(ALICE, space, status="candidate")
        final = await api.learning.visuals.decide(ALICE, new.id, "approve", "", new.version)
        assert (final.id, final.title) == (key, "third")
        assert await store.visuals(ALICE, space) == [final]
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as db:
            db.execute("DELETE FROM public.learn_spaces WHERE owner_id=%s", (ALICE.user_id,))
            db.execute("DELETE FROM public.memory_items WHERE owner_id=%s", (ALICE.user_id,))
