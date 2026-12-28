"""A learning visual before a council and back to its writer, in one transaction (0018 §7)."""

import asyncio
import json
from datetime import timedelta
from itertools import count
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import FastAPI, Response
from research_fixtures import uid
from test_duty_store import ALICE, BOB, BOT, NOW, OTHER
from test_duty_store import pg_duties as pg_duties
from test_duty_store import task_db as task_db

from mantle.auth.principal import _issue_principal
from mantle.core.errors import MantleError
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.core.protocol import JsonObject
from mantle.gateway import review_jobs
from mantle.gateway.learning_reviews import LearningDesk, learning_scope
from mantle.gateway.routes import reviews
from mantle.gateway.routes.conversations import Found
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import PLAN, DutyTask
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.learning_protocol import Space
from mantle.worker import inbox_worker

pytestmark = pytest.mark.integration
ELSEWHERE = f"user:{ALICE.user_id}/domain:research/project:hub"


def opinion(quote: str, importance: int) -> JsonObject:
    return {
        "quote": quote,
        "problem": "没有出处",
        "suggestion": "写明脚本",
        "importance": importance,
    }


@pytest.fixture
def notices(task_db: Database, migrated_database: DatabaseUrls, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(task_db, "inbox_enabled", True)
    yield
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        me = (ALICE.user_id,)
        conn.execute("DELETE FROM public.notifications WHERE owner_id=%s", me)
        conn.execute("DELETE FROM public.notification_settings WHERE owner_id=%s", me)
        conn.execute("DELETE FROM admin.jobs WHERE owner_id=%s AND kind='notification.deliver'", me)


@pytest.mark.usefixtures("notices")
async def test_plan_reaches_its_owner_once(task_db: Database, pg_duties: PostgresDutyStore) -> None:
    clock = FakeClock(NOW)
    worker = inbox_worker(task_db, clock)
    store = PostgresInboxStore(task_db, PostgresEventLog(task_db, clock))
    task = DutyTask(uid(1500), BOT, PLAN, {"space_id": str(uid(1501))}, {}, NOW)
    await pg_duties.assign(ALICE, PLAN, BOT, NOW)
    await pg_duties.create(ALICE, task)
    await pg_duties.claim(ALICE, task.id, uid(1502), NOW)
    await pg_duties.finish(ALICE, task.id, uid(1502), "done", {}, NOW)
    assert await worker.run_once() == 1
    assert await worker.run_once() == 0
    (item,), unread = await store.page(ALICE, "inbox", NOW)
    assert (item.kind, item.source.task_id, unread) == ("learning.plan.ready", task.id, 1)
    assert await store.page(BOB, "inbox", NOW) == ([], 0)


@pytest.mark.usefixtures("notices")
@pytest.mark.parametrize("raced", [False, True])
async def test_a_visual_is_reviewed_and_dropped_only_together_with_its_redo(
    task_db: Database,
    pg_duties: PostgresDutyStore,
    migrated_database: DatabaseUrls,
    monkeypatch: pytest.MonkeyPatch,
    raced: bool,
) -> None:
    db, clock, serial = task_db, FakeClock(NOW), count(1200)
    inbox = PostgresInboxStore(db, PostgresEventLog(db, clock))
    worker = inbox_worker(db, clock)
    ids = lambda: uid(next(serial))  # noqa: E731
    owner = _issue_principal(kind=PrincipalKind.SESSION, user_id=ALICE.user_id, session_id=uid(960))
    other = _issue_principal(kind=PrincipalKind.SESSION, user_id=BOB.user_id, session_id=uid(959))
    room = await reviews.room(Found(db, clock, ids))
    learning, space = room.learning.duties.learning, ids()
    monkeypatch.setattr(reviews, "check_returns", _unlimited)

    class Scripted:
        async def stream(self, ctx: object, call: ModelCall):  # noqa: ANN202
            raw = {"opinions": [opinion("大的往后走", 3)]}
            yield ModelPiece("done", reply=ModelReply(json.dumps(raw), (), "scripted"))

    monkeypatch.setattr(review_jobs, "RouterCaller", lambda router: Scripted())
    app = FastAPI()
    app.state.supervision_clock, app.state.supervision_ids = clock, ids
    app.state.model_router = object()
    wake = asyncio.Event()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(supervision_wake=wake)))
    try:
        await learning.library.web.save_space(ALICE, Space(space, "排序", "interview"), NOW)
        spec: JsonObject = {"components": [{"type": "box"}], "steps": [{"caption": "一"}]}
        about: JsonObject = {
            "what": "一趟冒泡",
            "steps": ["比较"],
            "legend": "蓝色正在比较",
            "remember": "大的往后走",
            "myths": ["a", "b"],
            "quiz": {"q": "几趟", "a": "n-1"},
        }
        visual = await learning.visuals.propose(
            ALICE, space, "bubble", "冒泡", "flow", spec, about, executor="画图"
        )
        await pg_duties.assign(ALICE, "learning.visual", BOT, NOW)
        scope = learning_scope(ALICE)
        where = {"kind": "learning_visual", "scope": scope, "subject_id": visual.id}
        body = reviews.CouncilConvene.model_validate(where | {"version": 1})
        for who, wrong in ((other, body), (owner, body.model_copy(update={"scope": ELSEWHERE}))):
            with pytest.raises(MantleError) as hidden:
                await reviews.convene_review(wrong, who, room, Response())
            assert hidden.value.status_code == 404
        content = await reviews.review_content(
            "learning_visual", scope, visual.id, owner, room, Response()
        )
        assert "大的往后走" in content.text and content.figure and content.figure["title"] == "冒泡"
        made = await reviews.convene_review(body, owner, room, Response())
        assert (made.current, made.writer) == (True, BOT)
        # Not a member of anything: any active bot may be asked about learning content.
        seats = [reviews.Viewpoint(lens="记忆点", looks_at="准不准", bot_id=OTHER)]
        start = reviews.CouncilStart(version=made.version, note="", seats=seats)
        await reviews.start_review(made.id, start, owner, room, Response())
        assert await review_jobs.review_worker(app, db).run_once() == 1
        done = await reviews.get_review(made.id, owner, room, Response())
        assert done.status == "done" and done.seats[0].opinions[0].quote == "大的往后走"
        pick = reviews.Picked(seat_id=done.seats[0].id, index=0)
        adopt = reviews.CouncilAdopt(version=done.version, picks=[pick])
        store = learning.visuals.store
        if raced:
            # The duty changes hands between reading and sending: all of it is undone.
            send_back = room.learning.send_back

            async def late(*args: Any) -> Any:
                send = await send_back(*args)
                await pg_duties.assign(ALICE, "learning.visual", OTHER, NOW)
                return send

            monkeypatch.setattr(LearningDesk, "send_back", lambda self, *args: late(*args))
            with pytest.raises(MantleError) as refused:
                await reviews.adopt_review(request, made.id, adopt, owner, room, Response())  # type: ignore[arg-type]
            assert refused.value.status_code == 409
            assert (await store.get_visual(ALICE, visual.id)).status == "candidate"
            after = await reviews.get_review(made.id, owner, room, Response())
            assert (after.status, after.current) == ("done", True)
            assert await worker.run_once() == 1
            (notice,), _ = await inbox.page(ALICE, "inbox", clock.now())
            assert (notice.kind, notice.source.review_id) == ("review.done", made.id)
            return
        sent = await reviews.adopt_review(request, made.id, adopt, owner, room, Response())  # type: ignore[arg-type]
        assert (sent.status, sent.adopted, sent.current) == ("adopted", 1, False)
        assert (await store.get_visual(ALICE, visual.id)).status == "rejected"
        redo = await pg_duties.latest(ALICE, "learning.visual", {"space_id": str(space)})
        assert redo is not None and (redo.bot_id, redo.status) == (BOT, "queued")
        asked = redo.input["request"]
        assert isinstance(asked, dict) and "改法：写明脚本" in str(asked["letter"])
        assert asked["previous_id"] == str(visual.id)
        assert sent.redo == "making"
        # Adoption overtook delivery. Settle the job without a stale prompt.
        assert await worker.run_once() == 1
        assert await inbox.page(ALICE, "inbox", clock.now()) == ([], 0)

        # The bot fails: the owner is told and asks once more in the same words.
        await pg_duties.claim(ALICE, redo.id, uid(990), NOW)
        await pg_duties.finish(ALICE, redo.id, uid(990), "failed", None, NOW)
        assert (await reviews.get_review(made.id, owner, room, Response())).redo == "failed"
        assert await worker.run_once() == 1
        (notice,), _ = await inbox.page(ALICE, "inbox", clock.now())
        assert (notice.kind, notice.source.review_id) == ("review.redo_failed", made.id)
        with pytest.raises(MantleError) as hidden:
            await reviews.resend_review(request, made.id, other, room, Response())  # type: ignore[arg-type]
        assert hidden.value.status_code == 404
        clock.advance(timedelta(seconds=1))
        again = await reviews.resend_review(request, made.id, owner, room, Response())  # type: ignore[arg-type]
        assert again.redo == "making"
        with pytest.raises(MantleError) as twice:
            await reviews.resend_review(request, made.id, owner, room, Response())  # type: ignore[arg-type]
        assert twice.value.status_code == 409
        second = await pg_duties.latest(ALICE, "learning.visual", {"space_id": str(space)})
        assert second is not None and second.id != redo.id and second.input == redo.input

        # It hands in the next version, which knows whose opinions it answers.
        better = await learning.visuals.propose(
            ALICE,
            space,
            "bubble",
            "冒泡",
            "flow",
            spec,
            about | {"remember": "大的换到后面"},
            executor="画图",
            previous=await store.get_visual(ALICE, visual.id),
        )
        await pg_duties.claim(ALICE, second.id, uid(990), NOW)
        output: JsonObject = {"draft_id": str(better.id)}
        await pg_duties.finish(ALICE, second.id, uid(990), "done", output, NOW)
        page = await reviews.latest_review(
            "learning_visual", scope, better.id, owner, room, Response()
        )
        # A redrawn visual keeps its place, so its latest council is the one it answers.
        assert page.council is not None and page.council.id == made.id
        assert page.redo is not None and page.redo.council_id == made.id
        (row,) = page.redo.adopted
        assert (row.state, row.before, row.after) == ("changed", "大的往后走", "大的换到后面")
        where["subject_id"] = better.id
        follow = where | {"version": better.version, "changes_only": True}
        ready = await reviews.convene_review(
            reviews.CouncilConvene.model_validate(follow), owner, room, Response()
        )
        assert (ready.status, ready.changes_only) == ("ready", True)
        assert [(s.lens, s.bot_id) for s in ready.seats] == [("记忆点", OTHER)]
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            told = conn.execute(
                "SELECT payload->>'status' FROM admin.jobs WHERE owner_id=%s"
                " AND payload->>'source'='redone' ORDER BY id",
                (ALICE.user_id,),
            ).fetchall()
        assert sorted(row[0] for row in told) == ["done", "failed"]
        assert await worker.run_once() == 1
        assert await worker.run_once() == 0
        received, _ = await inbox.page(ALICE, "inbox", clock.now())
        assert [(item.kind, item.source.review_id) for item in received] == [
            ("review.redone", made.id),
            ("review.redo_failed", made.id),
        ]
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            me = (ALICE.user_id,)
            conn.execute("DELETE FROM public.review_councils WHERE owner_id=%s", me)
            conn.execute("DELETE FROM public.learn_visuals WHERE owner_id=%s", me)
            conn.execute("DELETE FROM public.learn_spaces WHERE owner_id=%s", me)
            conn.execute(
                "DELETE FROM admin.jobs WHERE owner_id=%s AND (kind LIKE 'review.%%'"
                " OR kind='notification.deliver')",
                me,
            )


async def _unlimited(request: object, ctx: object) -> None:
    return None
