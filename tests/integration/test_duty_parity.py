"""0011 §10: identical owner-reviewed learning drafts across native and ACP execution."""

import json
from collections.abc import AsyncIterator
from itertools import count
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import FastAPI
from test_device_access_store import ALICE, BOB, BOT, LAPTOP, NOW
from test_device_access_store import access_db as access_db

from mantle.core.fakes import FakeClock
from mantle.gateway.device_links import run_device_links
from mantle.gateway.duty_jobs import duty_worker
from mantle.gateway.routes.duties import Duties
from mantle.learning.duties import DUTIES
from mantle.learning.sources import Sources
from mantle.runtime.agent_tools import AgentToolCalls
from mantle.runtime.tools import ToolRegistry
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_protocol import FolderGrant
from mantle.substrate.duties_protocol import DutyNotFound
from mantle.substrate.learning_protocol import LearningConflict, Membership, Node, Space
from mantle.substrate.tasks import PostgresTaskStore
from sim.duty_agent import DutyAgent
from sim.duty_model import DutyModel

pytestmark = pytest.mark.integration


@pytest.fixture
async def course_db(
    access_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield access_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.learn_visuals WHERE owner_id=%s",
                "DELETE FROM public.learn_books WHERE owner_id=%s",
                "DELETE FROM public.learn_sources WHERE owner_id=%s",
                "DELETE FROM public.learn_memberships WHERE owner_id=%s",
                "DELETE FROM public.learn_nodes WHERE owner_id=%s",
                "DELETE FROM public.learn_spaces WHERE owner_id=%s",
            ):
                conn.execute(sql, (ALICE.user_id,))


@pytest.mark.parametrize("executor", ["native", "acp"])
async def test_same_validation_drafts_and_review_boundary(
    course_db: Database, executor: str
) -> None:
    sequence = count(827000)

    def ids() -> UUID:
        return UUID(int=next(sequence))

    clock = FakeClock(NOW)
    api = Duties(course_db, clock, ids)
    library = api.learning.library
    space = await library.web.save_space(ALICE, Space(ids(), "Sorting"), NOW)
    node = await library.web.save_node(ALICE, Node(ids(), "sort"), NOW)
    await library.web.set_membership(ALICE, Membership(space.id, node.id, "trunk"), NOW)
    book, [chapter] = await library.create_book(ALICE, space.id, "Algorithms")
    source = await Sources(library.web, ids, clock.now).add(
        ALICE, "Lecture", "Compare adjacent pairs.", space_id=space.id
    )
    if executor == "acp":
        await api.bots.update(
            ALICE,
            BOT,
            BotChanges(
                allowed_devices=(LAPTOP,),
                runtime={
                    "kind": "acp",
                    "agent": "codex",
                    "device_id": str(LAPTOP),
                    "cwd": "/course",
                },
                permission_mode={
                    "preset": "custom",
                    "rules": [
                        {"class": "agent.elevate", "device": str(LAPTOP), "decision": "allow"}
                    ],
                },
            ),
            1,
            NOW,
        )
        await PostgresDeviceAccessStore(course_db, clock).grant(
            ALICE, FolderGrant(ids(), LAPTOP, "/course", "agent", BOT, None, NOW)
        )

    app = FastAPI()
    app.state.supervision_clock = app.state.device_clock = clock
    app.state.supervision_ids = app.state.device_ids = ids
    app.state.device_authority = Mock()
    app.state.databases = SimpleNamespace(get=AsyncMock(return_value=course_db))
    # Mount the real device call dispatcher, without sockets, listeners or a chat supervisor.
    app.state.supervisor = Mock()
    app.state.agent_tool_calls = AgentToolCalls(
        ToolRegistry(), PostgresTaskStore(course_db, api.events), api.bots, clock, AsyncMock()
    )
    config = SimpleNamespace(
        features={"m1", "m2", "m3"},
        device_endpoint="local",
        device_auth="challenge",
        device_heartbeat_s=25,
        device_client_dir=None,
        database_url=None,
    )

    async def native(ctx, route):
        assert executor == "native" and ctx.user_id == ALICE.user_id
        assert route.attribution.task_id == pending.id and route.attribution.bot_id == BOT
        assert not route.request.tools and route.request.response_format == "json_object"
        system, data = route.request.messages
        assert pending.duty in system.content and json.loads(data.content)["input"] == pending.input
        return replies.pop(0)

    async def agent(run, epoch):
        assert executor == "acp"

        async def call(name, args):
            return await rpc(ALICE.user_id, LAPTOP, run, epoch, name, args)

        catalog = await call("mantle.tools", {})
        assert catalog.ok and {t["name"] for t in json.loads(catalog.content)} == {
            "mantle." + name for name in DUTIES[pending.duty].tools
        }
        assert not (await rpc(BOB.user_id, LAPTOP, run, epoch, "mantle.tools", {})).ok
        assert not (await rpc(ALICE.user_id, LAPTOP, run, epoch + 1, "mantle.tools", {})).ok
        assert not (await call("mantle.records.put", {})).ok
        assert not (await call("mantle.learning.chapter", {"chapter_id": str(book.id)})).ok
        if pending.duty == "learning.visual":
            assert not (await call("mantle.learning.chapter", {"chapter_id": str(chapter.id)})).ok
            assert (await call("mantle.learning.graph", {"space_id": str(space.id)})).ok
        else:
            read = await call("mantle.learning.chapter", {"chapter_id": str(chapter.id)})
            assert read.ok and json.loads(read.content) == pending.input
        raw = replies.pop(0)
        writer = {
            "learning.write": "mantle.learning.section.write",
            "learning.questions": "mantle.learning.question.write",
            "learning.visual": "mantle.learning.visual.write",
        }.get(pending.duty)
        if writer:
            staged = await call(writer, raw)
            if replies:
                assert not staged.ok
            else:
                assert staged.ok and not (await call(writer, raw)).ok
                return {}
        return raw

    model = app.state.model_router = DutyModel(native)
    device = DutyAgent(agent)
    worker = duty_worker(app, course_db)

    async def submit(name, target, bad, good):
        nonlocal pending, replies
        replies = [bad, good]
        bot = await api.bot(ALICE, name, BOT)
        pending = await api.submit(ALICE, name, target, bot, {})
        assert await worker.run_once() == 1
        task = await api.tasks.get(ALICE, pending.id)
        assert task.status == "done" and task.lease_id is None and replies == []
        assert task.output["status"] == "draft" and task.output["duty"] == name
        assert task.output["result"] == good
        with pytest.raises(DutyNotFound):
            await api.tasks.get(BOB, pending.id)
        if executor == "acp":
            assert task.executor["kind"] == "local_agent"
            for run in device.runs[-2:]:
                after = await rpc(
                    ALICE.user_id,
                    LAPTOP,
                    run,
                    task.attempt,
                    "mantle.learning.chapter",
                    {"chapter_id": str(chapter.id)},
                )
                assert not after.ok and not after.content
        return task.output["draft_id"]

    pending = None
    replies = []
    async with run_device_links(app, config):
        rpc = app.state.device_links.on_call
        app.state.device_links = device
        target = {"chapter_id": str(chapter.id)}
        part = {"kind": "pre", "heading": "Compare", "labels": ["sort"]}
        outline = {**target, "parts": [part]}
        assert await submit(
            "learning.outline",
            chapter.id,
            {**target, "parts": [{**part, "labels": ["unrelated"]}]},
            outline,
        ) == str(chapter.id)
        draft = await library.content.get_chapter(ALICE, chapter.id)
        assert draft.status == "outline" and draft.outline == {"parts": [part], "missing": []}
        with pytest.raises(LearningConflict):
            await api.submit(
                ALICE, "learning.write", chapter.id, await api.bot(ALICE, "learning.write", BOT), {}
            )
        await library.approve_outline(ALICE, chapter.id, draft.version)

        def paragraph(quote):
            return {
                "t": "p",
                "s": [
                    {
                        "sid": "s_ab",
                        "text": "Compare neighbors.",
                        "cite": {"kind": "source", "source_id": str(source.id), "quote": quote},
                    }
                ],
            }

        more = [
            {"t": "step", "text": "How does it start?"},
            {"t": "list", "items": ["compare", "swap"]},
            {"t": "step", "text": "When does it end?"},
            {"t": "note", "text": "One pass is not enough."},
            {"t": "sum", "text": "One pass."},
        ]
        section = {
            **target,
            "title": "Pairs",
            "idx": 0,
            "blocks": [paragraph("adjacent pairs"), *more],
        }
        section_id = await submit(
            "learning.write",
            chapter.id,
            {**section, "blocks": [paragraph("invented citation"), *more]},
            section,
        )
        [saved] = await library.content.sections(ALICE, chapter.id)
        assert str(saved.id) == section_id and saved.review == "pending"
        assert list(saved.blocks) == section["blocks"]

        issue = {
            "sid": "s_ab",
            "kind": "other",
            "quote": "neighbors",
            "why": "Ambiguous",
            "suggestion": "adjacent pairs",
        }
        review = {"section_id": section_id, "issues": [issue]}
        assert (
            await submit(
                "learning.check",
                saved.id,
                {**review, "issues": [{**issue, "quote": "nonexistent"}]},
                review,
            )
            is None
        )
        assert await library.content.get_section(ALICE, saved.id) == saved

        question = {
            "book_id": str(book.id),
            "chapter_idx": 0,
            "type": "single",
            "body": {"q": "Compare which elements?", "options": ["Neighbors", "First only"]},
            "answer": {"index": 0},
        }
        question_id = await submit(
            "learning.questions", chapter.id, {**question, "answer": {"index": 9}}, question
        )
        store = api.learning.exams.store
        assert not await store.questions(ALICE, book.id)
        [proposal] = await store.questions(ALICE, book.id, statuses=("draft",))
        assert str(proposal.id) == question_id and proposal.body == question["body"]
        assert proposal.answer == question["answer"] and proposal.status == "draft"
        assert (await library.content.get_chapter(ALICE, chapter.id)).finalized_snapshot is None
        assert not await worker.run_once()
        assert len(model.calls) == (8 if executor == "native" else 0)
        assert len(set(device.runs)) == (8 if executor == "acp" else 0)

        # V-04 uses the same write endpoint after device-side previews. Neither
        # executor can attach a foreign point or publish its own illustration.
        illustration = {
            "space_id": str(space.id),
            "key": "pairs",
            "title": "Adjacent pairs",
            "kind": "flow",
            "node_ids": [str(node.id)],
            "spec": {
                "story": {
                    "idea": "Compare adjacent elements",
                    "example": "Neighboring values 2 and 1",
                    "beats": [{"who": "Pair", "does": "Glows", "change": "Pair is highlighted"}],
                },
                "components": [{"id": "pair", "type": "box", "text": "Pair"}],
                "steps": [{"say": "Compare", "hi": ["pair"]}],
            },
            "explanation": {
                "what": "Order",
                "legend": "Pair",
                "steps": ["Compare"],
                "myths": ["A", "B"],
                "remember": "Pair",
                "quiz": {"q": "Which?", "a": "Pair"},
            },
        }
        visual_id = await submit(
            "learning.visual",
            space.id,
            {**illustration, "node_ids": [str(source.id)]},
            illustration,
        )
        visuals = api.learning.visuals
        [candidate] = await visuals.store.visuals(ALICE, space.id, status="candidate")
        assert str(candidate.id) == visual_id and candidate.spec == illustration["spec"]
        assert not await visuals.store.visuals(ALICE, space.id, status="approved")
        assert not await visuals.store.visuals(BOB, space.id)
        approved = await visuals.decide(ALICE, candidate.id, "approve", "", candidate.version)
        assert approved.status == "approved"
        assert len(model.calls) == (10 if executor == "native" else 0)
        assert len(set(device.runs)) == (10 if executor == "acp" else 0)
        assert not await worker.run_once()
