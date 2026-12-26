"""A book carries itself on: section after section, then checks, a diagram and a question."""

import asyncio
import json
from datetime import timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from test_group_store import group_db as group_db
from test_learning_plans_http import ME, NOW, Web
from test_learning_plans_http import web as web

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.gateway import duty_jobs
from mantle.gateway.learning_pipeline import Pipeline
from mantle.gateway.routes.duties import Duties
from mantle.learning.workshop import figures_of
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.substrate.learning_content_protocol import Book, Chapter
from mantle.substrate.learning_protocol import Membership, Node
from mantle.substrate.learning_sites import PostgresSiteStore, public_site
from mantle.substrate.learning_sites_protocol import Site

ALL = ("write", "check", "visual", "questions")


def _text(sid: str, text: str) -> dict[str, object]:
    return {"t": "p", "s": [{"sid": sid, "text": text, "cite": {"kind": "unsourced"}}]}


class Script:
    """Answers each duty from the input it was given, like a model that does as it is told."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, Any]]] = []
        self.plain = False
        self.figures = False

    async def stream(self, ctx: object, call: ModelCall):
        content = call.messages[-1].content
        at = content.index("{")
        while True:
            try:
                data, _ = json.JSONDecoder().raw_decode(content[at:])
            except ValueError:
                data = None
            if isinstance(data, dict) and "request" in data:
                break
            at = content.index("{", at + 1)
        yield ModelPiece("done", reply=ModelReply(json.dumps(self.reply(data)), (), "scripted"))

    def reply(self, data: dict[str, Any]) -> dict[str, object]:
        if "section" in data:
            self.asked.append(("write", data))
            words = "换一个例子。" if "previous" in data else "先看一个例子。"
            blocks = [_text("s_ab", words)]
            if not self.plain:
                blocks += [
                    {"t": "step", "text": "断电时靠什么找回来"},
                    {"t": "flow", "title": "步骤", "steps": [["记日志", "先写"], ["刷盘", "再写"]]},
                    {"t": "step", "text": "所以顺序不能反"},
                    {"t": "note", "text": "提交时落盘的是日志。"},
                    {"t": "sum", "text": "先写日志。"},
                ]
                if self.figures:
                    figure = {"t": "fig", "caption": "日志先行", "idea": "一行余额从 100 改成 80"}
                    blocks.insert(2, figure)
                if data["section"]["last"]:
                    blocks.append({"t": "ans30", "text": "先写日志，再改数据页。"})
            return {
                "chapter_id": data["chapter_id"],
                "idx": data["idx"],
                "title": data["section"]["part"]["heading"],
                "blocks": blocks,
            }
        if "blocks" in data:
            self.asked.append(("check", data))
            issue = {
                "sid": "s_ab",
                "kind": "unsourced",
                "quote": data["blocks"][0]["s"][0]["text"],
                "why": "没有给出例子",
                "suggestion": "补一个例子",
            }
            return {
                "section_id": data["section_id"],
                "issues": [issue] if data["section_title"] == "起因" else [],
            }
        if "chapter_idx" in data:
            self.asked.append(("questions", data))
            return {
                "book_id": data["book_id"],
                "chapter_idx": data["chapter_idx"],
                "type": "single",
                "body": {"q": "先写什么？", "options": ["日志", "数据页"]},
                "answer": {"index": 0},
            }
        self.asked.append(("visual", data))
        return {
            "space_id": data["space_id"],
            "key": "wal",
            "title": "日志怎么落盘",
            "kind": "flow",
            "node_ids": [data["nodes"][0]["id"]],
            "spec": {
                "story": {
                    "idea": "日志先行",
                    "example": "一行余额从 100 改成 80",
                    "beats": [{"who": "数据库", "does": "先写日志", "change": "记下新余额 80"}],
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


async def _book(web: Web, duties: Duties, *assign: str) -> tuple[UUID, UUID]:
    content, graph = duties.learning.library.content, duties.learning.library.web
    node, book, chapter = uuid4(), uuid4(), uuid4()
    await graph.save_node(ME, Node(node, "WAL"), NOW)
    await graph.set_membership(ME, Membership(web.space, node), NOW)
    await content.save_book(ME, Book(book, web.space, "日志", "interview"), NOW)
    parts = [{"kind": "part", "heading": h, "labels": ["WAL"]} for h in ("起因", "过程")]
    await content.save_chapter(
        ME, Chapter(chapter, book, 0, "先写日志", (node,), "queued", {"parts": parts}), NOW
    )
    for name in assign:
        await duties.tasks.assign(ME, f"learning.{name}", web.writer, NOW)
    return book, chapter


def _worker(web: Web, monkeypatch: pytest.MonkeyPatch) -> tuple[Duties, Script, Any]:
    # Later than the app's own clock, so what it queues is due.
    clock, script = FakeClock(NOW + timedelta(hours=1)), Script()
    app = FastAPI()
    app.state.supervision_clock, app.state.supervision_ids = clock, UUID7Source(clock)
    app.state.model_router = object()
    monkeypatch.setattr(duty_jobs, "RouterCaller", lambda router: script)
    duties = Duties(web.db, clock, app.state.supervision_ids)
    return duties, script, duty_jobs.duty_worker(app, web.db)


@pytest.mark.integration
async def test_a_chapter_is_written_part_by_part_and_then_finished(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    duties, script, worker = _worker(web, monkeypatch)
    clock = cast(FakeClock, duties.clock)
    book, chapter = await _book(web, duties, *ALL)
    pipeline, path = Pipeline(duties), f"/v1/learning/books/{book}/workshop"
    before = (await web.owner.get(path)).json()
    assert (before["percent"], before["working"], before["can_continue"]) == (10, False, True)
    assert (await web.owner.post(path + "/continue", headers=web.mine)).json() == {"tasks": 1}
    # Pressed twice, a section is still written once.
    assert await pipeline.carry_on(ME, book) == 0
    during = (await web.owner.get(path)).json()
    assert during["working"] and not during["can_continue"]
    assert {s["role"]: s["state"] for s in during["steps"]}["write"] == "queued"
    for _ in range(12):
        if not await worker.run_once():
            break
    writes = [data for name, data in script.asked if name == "write"]
    assert [d["section"]["number"] for d in writes] == [1, 2]
    assert [d["section"]["last"] for d in writes] == [False, True]
    (before,) = writes[1]["section"]["before"]
    assert (before["title"], before["sum"]) == ("起因", "先写日志。")
    assert sorted(name for name, _ in script.asked if name != "write") == [
        "check",
        "check",
        "questions",
        "visual",
    ]
    done = (await web.owner.get(path)).json()
    assert (done["percent"], done["working"], done["can_continue"]) == (100, False, False)
    states = {s["role"]: (s["state"], s["done"], s["total"]) for s in done["steps"]}
    assert states["write"] == ("done", 2, 2)
    assert states["check"] == ("done", 2, 2)
    assert states["visual"] == ("approve", 1, 1)
    assert states["questions"] == ("done", 1, 1)
    assert [v["title"] for v in done["visuals"]] == ["日志怎么落盘"]
    assert "写好「起因」：分 2 步讲、1 段、1 个流程" in [e["text"] for e in done["log"]]
    assert all(s["rich"] for s in done["chapters"][0]["sections"])

    # What the check found goes back to the writer once, or is left alone.
    (check,) = done["checks"]
    assert (check["section_idx"], check["decision"]) == (0, None)
    settle = f"{path}/checks/{check['task_id']}"
    assert (await web.owner.post(settle, json={"accept": True})).status_code == 403
    assert (await web.owner.post(settle, json={}, headers=web.mine)).status_code == 422
    foreign = await web.stranger.post(settle, json={"accept": True}, headers=web.theirs)
    assert foreign.status_code == 404
    taken = await web.owner.post(settle, json={"accept": True}, headers=web.mine)
    assert taken.status_code == 200, taken.text
    task = await duties.tasks.get(ME, UUID(taken.json()["task_id"]))
    assert task.duty == "learning.rewrite"
    assert "补一个例子" in cast(dict[str, str], task.input["request"])["letter"]
    again = await web.owner.post(settle, json={"accept": False}, headers=web.mine)
    assert again.status_code == 409
    after = (await web.owner.get(path)).json()
    assert after["checks"][0]["decision"] == "adopt"
    await duties.tasks.cancel(ME, [task.id], NOW)

    # Written anew when the owner asks: same place, old text kept, and checked again.
    old = done["chapters"][0]["sections"][0]["id"]
    asked = {"section_ids": [old]}
    redo = path + "/rewrite"
    assert (await web.owner.post(redo, json=asked)).status_code == 403
    assert (await web.stranger.post(redo, json=asked, headers=web.theirs)).status_code == 404
    for body, status in (({"section_ids": []}, 422), ({"section_ids": [str(uuid4())]}, 404)):
        assert (await web.owner.post(redo, json=body, headers=web.mine)).status_code == status
    clock.advance(timedelta(minutes=5))
    assert await pipeline.rewrite(ME, book, [UUID(old)]) == 1
    assert (await web.owner.post(redo, json=asked, headers=web.mine)).json() == {"tasks": 0}
    script.asked.clear()
    for _ in range(6):
        if not await worker.run_once():
            break
    assert [name for name, _ in script.asked] == ["write", "check"]
    assert script.asked[0][1]["previous"]["title"] == "起因"
    content = duties.learning.library.content
    assert [s.id for s in await content.sections(ME, chapter)] == [
        UUID(s["id"]) for s in done["chapters"][0]["sections"]
    ]
    assert [r.revision for r in await content.revisions(ME, UUID(old))] == [2, 1]
    final = (await web.owner.get(path)).json()
    assert (final["percent"], final["checks"][0]["decision"]) == (100, None)


@pytest.mark.integration
async def test_every_diagram_the_text_asks_for_is_drawn_for_its_place(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    duties, script, worker = _worker(web, monkeypatch)
    script.figures = True
    book, chapter = await _book(web, duties, *ALL)
    path = f"/v1/learning/books/{book}/workshop"
    await web.owner.post(path + "/continue", headers=web.mine)
    for _ in range(14):
        if not await worker.run_once():
            break
    drawn = [data for name, data in script.asked if name == "visual"]
    sections = await duties.learning.library.content.sections(ME, chapter)
    keys = [key for s in sections for key in figures_of(s)]
    assert len(keys) == len(set(keys)) == 2
    assert sorted(d["place"]["key"] for d in drawn) == sorted(keys)
    assert {d["place"]["section"] for d in drawn} == {"起因", "过程"}
    visuals = await duties.learning.visuals.store.visuals(ME, web.space)
    assert sorted(v.key for v in visuals) == sorted(keys)
    done = (await web.owner.get(path)).json()
    states = {s["role"]: (s["state"], s["done"], s["total"]) for s in done["steps"]}
    assert states["visual"] == ("approve", 2, 2)
    assert (done["percent"], done["working"], done["can_continue"]) == (100, False, False)


@pytest.mark.integration
async def test_pause_stops_the_work_and_continue_takes_it_up(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    duties, script, worker = _worker(web, monkeypatch)
    book, _ = await _book(web, duties, "write")
    path = f"/v1/learning/books/{book}/workshop"
    assert (await web.owner.get(path.replace(str(book), str(uuid4())))).status_code == 404
    for verb in ("/continue", "/pause"):
        assert (await web.owner.post(path + verb)).status_code == 403
        assert (await web.stranger.post(path + verb, headers=web.theirs)).status_code == 404
    assert (await web.stranger.get(path)).status_code == 404
    await web.owner.post(path + "/continue", headers=web.mine)
    assert (await web.owner.post(path + "/pause", headers=web.mine)).json() == {"tasks": 1}
    await worker.run_once()
    assert not script.asked
    paused = (await web.owner.get(path)).json()
    assert not paused["working"] and paused["can_continue"]
    # A draft of plain paragraphs is not accepted, so nothing half-made reaches the book.
    script.plain = True
    assert (await web.owner.post(path + "/continue", headers=web.mine)).json() == {"tasks": 1}
    await worker.run_once()
    failed = (await web.owner.get(path)).json()
    assert {s["role"]: s["state"] for s in failed["steps"]}["write"] == "failed"
    assert failed["chapters"][0]["sections"] == [] and failed["can_continue"]
    script.plain = False
    assert (await web.owner.post(path + "/continue", headers=web.mine)).json() == {"tasks": 1}
    for _ in range(6):
        if not await worker.run_once():
            break
    # Duties nobody has are left out, not handed to someone the owner did not choose.
    done = (await web.owner.get(path)).json()
    assert {s["role"]: s["done"] for s in done["steps"]}["write"] == 2
    assert not done["working"] and not done["can_continue"]
    assert (await web.owner.post(path + "/continue", headers=web.mine)).json() == {"tasks": 0}


@pytest.mark.integration
async def test_a_book_put_away_stops_goes_offline_and_can_come_back_or_go_for_good(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    duties, script, worker = _worker(web, monkeypatch)
    book, chapter = await _book(web, duties, "write")
    path, sites = f"/v1/learning/books/{book}", PostgresSiteStore(web.db)
    await web.owner.post(path + "/workshop/continue", headers=web.mine)
    await sites.publish(ME, Site(uuid4(), book, "waljournal123", {"title": "日志"}, NOW, None))
    assert await public_site(web.db, "waljournal123") is not None
    assert (await web.owner.delete(path, headers=web.mine)).status_code == 409
    version = (await web.owner.get(path)).json()["book"]["version"]
    away = {"version": version, "archived": True}
    gone = await web.owner.patch(path, json=away, headers=web.mine)
    assert gone.status_code == 200 and gone.json()["status"] == "archived"
    assert await public_site(web.db, "waljournal123") is None
    (task,) = await duties.tasks.recent(ME, "learning.write")
    assert task.status == "cancelled"
    await worker.run_once()
    assert not script.asked
    back = {"version": gone.json()["version"], "archived": False}
    again = await web.owner.patch(path, json=back, headers=web.mine)
    assert again.json()["status"] == "generating"
    assert (await web.owner.get(path + "/workshop")).json()["can_continue"]

    away = {"version": again.json()["version"], "archived": True}
    await web.owner.patch(path, json=away, headers=web.mine)
    assert (await web.owner.delete(path)).status_code == 403
    assert (await web.stranger.delete(path, headers=web.theirs)).status_code == 404
    assert (await web.owner.delete(path, headers=web.mine)).status_code == 204
    assert (await web.owner.delete(path, headers=web.mine)).status_code == 404
    assert (await web.owner.get(f"/v1/learning/chapters/{chapter}")).status_code == 404
    assert (await web.owner.get("/v1/learning/shelf")).json() == []


@pytest.mark.integration
async def test_work_under_way_ends_when_the_owner_stops_it(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    duties, script, worker = _worker(web, monkeypatch)
    book, _ = await _book(web, duties, "write")
    begun, ended = asyncio.Event(), asyncio.Event()

    async def endless(ctx: object, call: ModelCall):
        begun.set()
        try:
            await asyncio.Event().wait()
        finally:
            ended.set()
        yield ModelPiece("done", reply=ModelReply("{}", (), "scripted"))

    monkeypatch.setattr(script, "stream", endless)
    monkeypatch.setattr(duty_jobs, "STOP_CHECK_S", 0.05)
    path = f"/v1/learning/books/{book}/workshop"
    await web.owner.post(path + "/continue", headers=web.mine)
    async with asyncio.timeout(20):
        run = asyncio.ensure_future(worker.run_once())
        await begun.wait()
        assert (await web.owner.post(path + "/pause", headers=web.mine)).json() == {"tasks": 1}
        await run
    assert ended.is_set()
    (task,) = await duties.tasks.recent(ME, "learning.write")
    assert (task.status, task.output) == ("cancelled", None)
