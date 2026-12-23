"""Learning knowledge web over HTTP: auth, CSRF, cross-account, validation, success (L-01)."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway import duty_jobs
from mantle.gateway.app import create_app
from mantle.learning.content import Library
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply, ModelUnavailable
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskNotFound

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_learning_web_http(
    migrated_database: DatabaseUrls,
    group_db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    origin = "https://mantle.example.test"
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, FakeClock(SystemClock().now()))
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    calls: list[ModelCall] = []

    transport = ASGITransport(app=app, client=("192.0.2.127", 12345))
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(base_url=origin, transport=transport) as owner,
            AsyncClient(base_url=origin, transport=transport) as stranger,
            asyncio.timeout(30),
        ):
            while (db := await app.state.databases.get()) is None:
                await asyncio.sleep(0.01)
            auth = PostgresAuthStore(db)

            async def login(
                client: AsyncClient, user_id: UUID, *, step_up: bool = True
            ) -> dict[str, str]:
                user = await auth.user_by_id(user_id)
                assert user is not None
                digest = await app.state.password_hasher.hash_new(
                    PASSWORD, username=user.username, email=user.email
                )
                await auth.update_user(user.id, {"password_hash": digest})
                reply = await client.post(
                    "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
                )
                assert reply.status_code == 200
                if not step_up:
                    return {CSRF_HEADER: reply.json()["csrf_token"]}
                stepped = await client.post(
                    "/v1/auth/step-up",
                    json={"password": PASSWORD},
                    headers={CSRF_HEADER: reply.json()["csrf_token"]},
                )
                assert stepped.status_code == 204
                return {CSRF_HEADER: stepped.headers[CSRF_HEADER]}

            assert (await owner.get("/v1/learning/graph")).status_code == 401
            assert (await owner.get("/v1/learning/exam/sessions")).status_code == 401
            assert (await owner.post(f"/v1/learning/review/{OWNER}/enqueue")).status_code == 401
            assert (await owner.get("/v1/duties")).status_code == 401
            mine = await login(owner, OWNER, step_up=False)
            theirs = await login(stranger, STRANGER, step_up=False)
            assert (
                await owner.post("/v1/learning/spaces", json={"title": "MySQL"})
            ).status_code == 403  # no CSRF header
            space = (
                await owner.post(
                    "/v1/learning/spaces",
                    json={"title": "MySQL", "kind": "interview"},
                    headers=mine,
                )
            ).json()
            nodes = {}
            for label in ("索引", "B+ 树", "回表"):
                made = await owner.post(
                    "/v1/learning/nodes",
                    json={"label": label, "space_id": space["id"]},
                    headers=mine,
                )
                assert made.status_code == 201, made.text
                nodes[label] = made.json()["id"]
            dup = await owner.post("/v1/learning/nodes", json={"label": "索引"}, headers=mine)
            assert dup.status_code == 409
            bad = await owner.post("/v1/learning/nodes", json={"label": ""}, headers=mine)
            assert bad.status_code == 422
            link = await owner.post(
                "/v1/learning/links",
                json={"src": nodes["B+ 树"], "dst": nodes["索引"], "type": "part"},
                headers=mine,
            )
            assert link.status_code == 201 and link.json()["verified"]
            await owner.post(
                "/v1/learning/links",
                json={"src": nodes["回表"], "dst": nodes["索引"], "type": "pre"},
                headers=mine,
            )
            graph = (await owner.get(f"/v1/learning/graph?space={space['id']}")).json()
            assert len(graph["nodes"]) == 3 and len(graph["links"]) == 2
            path = (
                await owner.get(f"/v1/learning/graph/path?from={nodes['B+ 树']}&to={nodes['回表']}")
            ).json()
            assert path["hops"] == 2
            # Another account: nothing visible, nothing changeable.
            assert (await stranger.get("/v1/learning/graph")).json()["nodes"] == []
            assert (
                await stranger.get(f"/v1/learning/graph?space={space['id']}")
            ).status_code == 404
            assert (
                await stranger.get(
                    f"/v1/learning/graph/path?from={nodes['B+ 树']}&to={nodes['回表']}"
                )
            ).status_code == 404
            for method, path_ in (
                ("DELETE", f"/v1/learning/links/{link.json()['id']}"),
                ("DELETE", f"/v1/learning/nodes/{nodes['索引']}"),
                ("DELETE", f"/v1/learning/spaces/{space['id']}"),
            ):
                assert (await stranger.request(method, path_, headers=theirs)).status_code == 404
            their_node = (
                await stranger.post("/v1/learning/nodes", json={"label": "我的点"}, headers=theirs)
            ).json()
            assert (
                await stranger.post(
                    "/v1/learning/links",
                    json={"src": their_node["id"], "dst": nodes["索引"], "type": "ex"},
                    headers=theirs,
                )
            ).status_code == 404
            assert (
                await stranger.put(
                    f"/v1/learning/spaces/{space['id']}/nodes/{their_node['id']}",
                    json={},
                    headers=theirs,
                )
            ).status_code == 404
            # Decisions and settings.
            decided = await owner.post(
                "/v1/learning/links/decide",
                json={"items": [{"id": link.json()["id"], "action": "ignore"}]},
                headers=mine,
            )
            assert decided.json() == [{"id": link.json()["id"], "result": "ok"}]
            settings = (await owner.get("/v1/learning/settings")).json()
            assert settings["version"] == 0 and settings["auto_threshold"] == pytest.approx(0.85)
            saved = await owner.put(
                "/v1/learning/settings",
                json={"version": 0, "auto_threshold": 0.9, "auto_types": ["part"], "ask_batch": 4},
                headers=mine,
            )
            assert saved.status_code == 200 and saved.json()["version"] == 1
            assert (
                await owner.put(
                    "/v1/learning/settings",
                    json={"version": 1, "auto_threshold": 0.5, "auto_types": [], "ask_batch": 4},
                    headers=mine,
                )
            ).status_code == 422
            # Sources: add, dedupe, read, extract with the study coach, remove.
            spaces = (await owner.post("/v1/workspaces/bootstrap", headers=mine)).json()
            learning = next(w for w in spaces if w["key"] == "learning")
            coach = learning["bot_ids"][0]
            added = await owner.post(
                "/v1/learning/sources",
                json={
                    "title": "InnoDB 索引笔记",
                    "text": "InnoDB 的索引是 B+ 树。回表要先查二级索引。",
                    "space_id": space["id"],
                    "extract_with": coach,
                    "chat": learning["group_id"],
                },
                headers=mine,
            )
            assert added.status_code == 201, added.text
            source = added.json()["source"]
            assert added.json()["task_id"] is not None
            task = (await owner.get(f"/v1/tasks/{added.json()['task_id']}")).json()
            assert source["id"] in task["description"] and "learning.suggest" in task["description"]
            assert task["conversation_id"] is None
            assert (await owner.get("/v1/duties")).json()["learning.extract"] == coach
            endpoint = f"/v1/duties/tasks/{added.json()['task_id']}"
            view = await owner.get(endpoint)
            assert view.status_code == 200 and view.headers["Cache-Control"] == "no-store"
            assert view.json()["subject"] == {"source_id": source["id"]}
            assert not ({"lease_id", "input", "lease_until"} & view.json().keys())
            assert (await stranger.get(endpoint)).status_code == 404
            assert (await stranger.get(endpoint + "/reference")).status_code == 404
            assert (
                await stranger.post(
                    endpoint + "/feedback", headers=theirs, json={"decision": "adopt"}
                )
            ).status_code == 404
            assignment = "/v1/duties/assignments/learning.extract"
            assert (await owner.put(assignment, json={"bot_id": coach})).status_code == 403
            assert (
                await stranger.put(assignment, json={"bot_id": coach}, headers=theirs)
            ).status_code == 404
            assert (
                await owner.put(assignment, json={"bot_id": coach}, headers=mine)
            ).status_code == 200
            submission = {"duty": "learning.extract", "target_id": source["id"]}
            assert (
                await stranger.post("/v1/duties/tasks", headers=theirs, json=submission)
            ).status_code == 404
            assert (
                await owner.post(
                    "/v1/duties/tasks",
                    headers=mine,
                    json={**submission, "source_ids": [source["id"]]},
                )
            ).status_code == 422
            assert (
                await owner.post("/v1/duties/tasks", headers=mine, json=submission)
            ).status_code == 201
            again = await owner.post(
                "/v1/learning/sources",
                json={"title": "重复", "text": "InnoDB 的索引是 B+ 树。 回表要先查二级索引。"},
                headers=mine,
            )
            assert again.status_code == 409
            listed = (await owner.get("/v1/learning/sources")).json()
            assert [x["id"] for x in listed] == [source["id"]] and listed[0]["text"] is None
            detail = (await owner.get(f"/v1/learning/sources/{source['id']}")).json()
            assert detail["text"].startswith("InnoDB")
            assert (await stranger.get(f"/v1/learning/sources/{source['id']}")).status_code == 404
            assert (
                await stranger.delete(f"/v1/learning/sources/{source['id']}", headers=theirs)
            ).status_code == 404
            removed = await owner.delete(f"/v1/learning/sources/{source['id']}", headers=mine)
            assert removed.status_code == 200 and removed.json() == {
                "withdrawn_nodes": 0,
                "withdrawn_links": 0,
            }
            # Content: a book outlined from the trunk, approval hands the chapter to the writer.
            no_trunk = await owner.post(
                "/v1/learning/books", json={"space_id": space["id"], "title": "书"}, headers=mine
            )
            assert no_trunk.status_code == 422
            await owner.put(
                f"/v1/learning/spaces/{space['id']}/nodes/{nodes['索引']}",
                json={"role": "trunk"},
                headers=mine,
            )
            book = await owner.post(
                "/v1/learning/books",
                json={"space_id": space["id"], "title": "MySQL 八股", "goal": "interview"},
                headers=mine,
            )
            assert book.status_code == 201, book.text
            chapter = book.json()["chapters"][0]
            assert chapter["title"] == "索引" and chapter["status"] == "outline"
            assert (await owner.get("/v1/learning/shelf")).json()[0]["title"] == "MySQL 八股"
            assert (
                await stranger.get(f"/v1/learning/books/{book.json()['book']['id']}")
            ).status_code == 404
            assert (await stranger.get(f"/v1/learning/chapters/{chapter['id']}")).status_code == 404
            writer = learning["bot_ids"][1]
            approved = await owner.post(
                f"/v1/learning/chapters/{chapter['id']}/outline/approve",
                json={
                    "version": chapter["version"],
                    "writer": writer,
                    "chat": learning["group_id"],
                },
                headers=mine,
            )
            assert approved.status_code == 200, approved.text
            assert approved.json()["chapter"]["status"] == "queued"
            shelf_book = (await owner.get("/v1/learning/shelf")).json()[0]
            assert shelf_book["status"] == "generating"
            book_path = f"/v1/learning/books/{shelf_book['id']}"
            archive = {"version": shelf_book["version"], "archived": True}
            assert (
                await stranger.patch(book_path, json=archive, headers=theirs)
            ).status_code == 404
            archived = await owner.patch(book_path, json=archive, headers=mine)
            assert archived.json()["status"] == "archived"
            assert (await owner.get("/v1/learning/overview")).json()["books"] == []
            restored = await owner.patch(
                book_path,
                json={"version": archived.json()["version"], "archived": False},
                headers=mine,
            )
            assert restored.json()["status"] == "generating"
            brief = (await owner.get(f"/v1/tasks/{approved.json()['task_id']}")).json()[
                "description"
            ]
            assert chapter["id"] in brief and "learning.section.write" in brief
            again = await owner.post(
                f"/v1/learning/chapters/{chapter['id']}/outline/approve",
                json={"version": approved.json()["chapter"]["version"]},
                headers=mine,
            )
            assert again.status_code == 409
            assert (
                await owner.post(
                    f"/v1/learning/chapters/{chapter['id']}/finalize",
                    json={"version": approved.json()["chapter"]["version"]},
                    headers=mine,
                )
            ).status_code == 409  # nothing written yet
            # An approval can be taken back while nothing is written.
            reopen = f"/v1/learning/chapters/{chapter['id']}/reopen"
            pinned = {"version": approved.json()["chapter"]["version"]}
            assert (await owner.post(reopen, json=pinned)).status_code == 403
            assert (await stranger.post(reopen, json=pinned, headers=theirs)).status_code == 404
            assert (await owner.post(reopen, json={"version": 99}, headers=mine)).status_code == 409
            assert (await owner.post(reopen, json={}, headers=mine)).status_code == 422
            reopened = await owner.post(reopen, json=pinned, headers=mine)
            assert reopened.status_code == 200 and reopened.json()["status"] == "outline"
            pinned = {"version": reopened.json()["version"]}
            assert (await owner.post(reopen, json=pinned, headers=mine)).status_code == 409
            approved = await owner.post(
                f"/v1/learning/chapters/{chapter['id']}/outline/approve",
                json=pinned,
                headers=mine,
            )
            assert approved.json()["chapter"]["status"] == "queued"
            note = await owner.post(
                "/v1/learning/notes",
                json={"space_id": space["id"], "title": "回表", "body": "多查一次聚簇索引"},
                headers=mine,
            )
            assert note.status_code == 201
            assert (await stranger.get("/v1/learning/notes")).json() == []
            assert (
                await stranger.post(
                    "/v1/learning/notes",
                    json={"space_id": space["id"], "title": "x"},
                    headers=theirs,
                )
            ).status_code == 404
            note_path = f"/v1/learning/notes/{note.json()['id']}"
            assert (await owner.delete(note_path, headers=mine)).status_code == 422
            assert (
                await stranger.delete(note_path + "?version=1", headers=theirs)
            ).status_code == 404
            changed = await owner.patch(
                note_path, json={"body": "改过的笔记", "version": 1}, headers=mine
            )
            assert changed.status_code == 200 and changed.json()["version"] == 2
            assert not changed.json()["public"]
            share = {"public": True, "version": 2}
            assert (await stranger.patch(note_path, json=share, headers=theirs)).status_code == 404
            shared = await owner.patch(note_path, json=share, headers=mine)
            assert shared.json()["public"] and shared.json()["body"] == "改过的笔记"
            assert (await owner.delete(note_path + "?version=1", headers=mine)).status_code == 409
            assert (await owner.delete(note_path + "?version=3", headers=mine)).status_code == 204
            # Practice: review, Feynman, interview, mastery.
            due = await owner.get(f"/v1/learning/review/due?space={space['id']}")
            assert due.status_code == 200 and due.json()
            review_path = f"/v1/learning/review/{nodes['回表']}"
            enqueue_path = review_path + "/enqueue"
            assert (await owner.post(enqueue_path)).status_code == 403
            assert (await stranger.post(enqueue_path, headers=theirs)).status_code == 404
            queued = await owner.post(enqueue_path, headers=mine)
            assert queued.status_code == 200 and queued.json()["due_at"]
            assert queued.json() == {
                "node_id": nodes["回表"],
                "reps": 0,
                "due_at": queued.json()["due_at"],
            }
            due_card = (await owner.get(f"/v1/learning/review/due?space={space['id']}")).json()[0]
            assert due_card["node_id"] == nodes["回表"] and due_card["retrievability"] is None
            rated = await owner.post(
                f"/v1/learning/review/{nodes['回表']}", json={"rating": 3}, headers=mine
            )
            assert rated.status_code == 200 and rated.json()["reps"] == 1
            for stale_reps, status in ((0, 409), (-1, 422), (True, 422)):
                assert (
                    await owner.post(
                        review_path, json={"rating": 2, "expected_reps": stale_reps}, headers=mine
                    )
                ).status_code == status
            requeued = await owner.post(enqueue_path, headers=mine)
            assert requeued.status_code == 200 and requeued.json()["reps"] == 1
            assert requeued.json()["due_at"] < rated.json()["due_at"]
            repeated = await owner.post(
                review_path, json={"rating": 3, "expected_reps": 1}, headers=mine
            )
            assert repeated.status_code == 200 and repeated.json()["reps"] == 2
            assert (
                await owner.post(
                    f"/v1/learning/review/{nodes['回表']}", json={"rating": 9}, headers=mine
                )
            ).status_code == 422
            assert (
                await stranger.post(
                    f"/v1/learning/review/{nodes['回表']}", json={"rating": 3}, headers=theirs
                )
            ).status_code == 404
            feyn = (await owner.get(f"/v1/learning/feynman?node={nodes['索引']}")).json()
            assert feyn["chain"] and "关键词初判" in feyn["note"]
            tried = await owner.post(
                f"/v1/learning/feynman/{feyn['id']}/attempts",
                json={"text": "回表和索引"},
                headers=mine,
            )
            assert tried.status_code == 200
            assert tried.headers["cache-control"] == "no-store"
            fetched = await owner.get(f"/v1/learning/feynman?node={nodes['索引']}")
            assert fetched.headers["cache-control"] == "no-store"
            assert fetched.json()["version"] == feyn["version"] + 1
            attempts = f"/v1/learning/feynman/{feyn['id']}/attempts"
            stale_attempt = {"text": "回表和索引", "expected_version": feyn["version"]}
            assert (await owner.post(attempts, json=stale_attempt, headers=mine)).status_code == 409
            assert (
                await stranger.post(attempts, json=stale_attempt, headers=theirs)
            ).status_code == 404
            assert (
                await owner.post(
                    attempts, json={**stale_attempt, "expected_version": True}, headers=mine
                )
            ).status_code == 422
            accepted_attempt = await owner.post(
                attempts,
                json={"text": "第二次讲解", "expected_version": fetched.json()["version"]},
                headers=mine,
            )
            assert accepted_attempt.status_code == 200
            assert accepted_attempt.json()["feynman"]["attempts"] == 2
            assert (
                await stranger.get(f"/v1/learning/feynman?node={nodes['索引']}")
            ).status_code == 404
            talk = await owner.post(
                "/v1/learning/interviews", json={"node_id": nodes["索引"]}, headers=mine
            )
            assert talk.status_code == 201
            assert talk.json()["summary"] == "" and talk.json()["gaps"] == []
            assert (
                await stranger.post(
                    f"/v1/learning/interviews/{talk.json()['id']}/answers",
                    json={"text": "x"},
                    headers=theirs,
                )
            ).status_code == 404
            answers = f"/v1/learning/interviews/{talk.json()['id']}/answers"
            current = talk.json()
            for _ in range(2):
                hinted = await owner.post(
                    answers,
                    json={"hint": True, "expected_version": current["version"]},
                    headers=mine,
                )
                assert hinted.status_code == 200 and "hint" in hinted.json()["turns"][-1]
                current = hinted.json()
            assert (
                await owner.post(
                    answers,
                    json={"hint": True, "expected_version": current["version"]},
                    headers=mine,
                )
            ).status_code == 409
            assert (
                await owner.post(
                    answers, json={"text": "旧回答", "expected_version": 1}, headers=mine
                )
            ).status_code == 409
            assert (
                await owner.post(
                    answers, json={"text": "无效", "expected_version": 0}, headers=mine
                )
            ).status_code == 422
            # 0009 LS-5-9: the learning coach asks each follow-up through its duty task.
            replies: list[ModelReply] = []
            first_claimed = asyncio.Event()
            release_first = asyncio.Event()

            class CoachModel:
                """Answers only the interview duty; earlier Feynman checks stay unanswered."""

                async def stream(
                    self, ctx: TenantContext, call: ModelCall
                ) -> AsyncIterator[ModelPiece]:
                    if "interview_id" not in str(call.messages[-1].content) or not replies:
                        raise ModelUnavailable("no scripted coach reply")
                    if not first_claimed.is_set():
                        first_claimed.set()
                        await release_first.wait()
                    yield ModelPiece("done", reply=replies[-1])

            monkeypatch.setattr(duty_jobs, "process_router", lambda *_: CoachModel())
            monkeypatch.setattr(duty_jobs, "RouterCaller", lambda caller: caller)
            worker = duty_jobs.duty_worker(app, db)
            duties = PostgresDutyStore(db)
            for n in range(5):
                # The lifespan worker can start before POST returns. Script the next
                # answer index before enqueueing, using the previous turn count.
                follow = {
                    "interview_id": current["id"],
                    "turn": len(current["turns"]),
                    "covered": [],
                    "follow_up": f"教练追问 {n + 1}",
                }
                replies.append(ModelReply(json.dumps(follow), (), "sim"))
                answered = await owner.post(
                    answers,
                    json={"text": "暂无答案", "expected_version": current["version"]},
                    headers=mine,
                )
                assert answered.status_code == 200
                current = answered.json()
                if current["finished"]:
                    break
                assert current["coach_task_id"] and current["turns"][-1] == {"a": "暂无答案"}
                assert follow["turn"] == len(current["turns"]) - 1
                task_id = UUID(current["coach_task_id"])
                if n == 0:
                    # Force a busy background coach while the manual worker drains.
                    await first_claimed.wait()
                while await worker.run_once():
                    pass
                if n == 0:
                    assert (await duties.get(TenantContext(OWNER), task_id)).status == "running"
                    pending = await owner.get(f"/v1/learning/interviews/{current['id']}")
                    assert pending.status_code == 200
                    assert pending.json()["turns"][-1] == {"a": "暂无答案"}
                    release_first.set()
                # An empty queue does not imply that a claimed job has committed.
                # The existing test-wide timeout also bounds this wait.
                while True:
                    coach_task = await duties.get(TenantContext(OWNER), task_id)
                    if coach_task.status not in ("queued", "running"):
                        break
                    await asyncio.sleep(0.01)
                assert coach_task.status == "done"
                current = (await owner.get(f"/v1/learning/interviews/{current['id']}")).json()
                if not current["finished"]:
                    assert current["turns"][-1] == {"follow_up": f"教练追问 {n + 1}"}
            assert (
                len(current["turns"]) == 12 and current["finished"] and current["passed"] is False
            )
            assert 0 < len(current["summary"]) <= 120
            assert nodes["索引"] in current["gaps"]
            for data in (
                {"text": "索引和回表"},
                {"hint": True, "expected_version": current["version"]},
            ):
                assert (await owner.post(answers, json=data, headers=mine)).status_code == 409
            levels = (await owner.get(f"/v1/learning/mastery?space={space['id']}")).json()
            assert len(levels) == 3 and all(0 <= m["level"] <= 4 for m in levels)
            assert (
                await stranger.get(f"/v1/learning/mastery?space={space['id']}")
            ).status_code == 404
            # Exams: drafts need approval; answers come only with grades.
            book_id = book.json()["book"]["id"]
            q = await owner.post(
                "/v1/learning/questions",
                json={
                    "book_id": book_id,
                    "chapter_idx": 0,
                    "type": "single",
                    "body": {"q": "InnoDB 索引用什么？", "options": ["哈希", "B+ 树"]},
                    "answer": {"index": 1},
                },
                headers=mine,
            )
            assert q.status_code == 201, q.text
            bad_q = await owner.post(
                "/v1/learning/questions",
                json={
                    "book_id": book_id,
                    "chapter_idx": 0,
                    "type": "single",
                    "body": {"q": "?", "options": ["a"]},
                    "answer": {"index": 0},
                },
                headers=mine,
            )
            assert bad_q.status_code == 422
            assert (
                await owner.post(
                    "/v1/learning/exam/sessions",
                    json={"kind": "chapter", "book_id": book_id, "chapter_idx": 0},
                    headers=mine,
                )
            ).status_code == 422
            await owner.post(
                f"/v1/learning/questions/{q.json()['id']}/status",
                json={"version": 1, "approved": True},
                headers=mine,
            )
            # Sent back with a note: it stays in use until the next version is approved.
            back = f"/v1/learning/questions/{q.json()['id']}/return"
            words = {"note": "选项再多两个", "version": 2, "writer": writer}
            assert (await owner.post(back, json=words)).status_code == 403
            assert (await stranger.post(back, json=words, headers=theirs)).status_code == 404
            for wrong, code in (({"note": " "}, 422), ({"version": 1}, 409)):
                refused = await owner.post(back, json={**words, **wrong}, headers=mine)
                assert refused.status_code == code, refused.text
            redone = await owner.post(back, json=words, headers=mine)
            assert redone.status_code == 201, redone.text
            duty = f"/v1/duties/tasks/{redone.json()['task_id']}"
            assert (await owner.get(duty)).json()["duty"] == "learning.questions"
            assert (
                await stranger.post(f"{duty}/redo", json={"note": "x"}, headers=theirs)
            ).status_code == 404
            # Nothing to redo before there is a draft.
            assert (
                await owner.post(f"{duty}/redo", json={"note": "x"}, headers=mine)
            ).status_code == 409
            lost = f"/v1/learning/visuals/{q.json()['id']}/return"
            assert (await owner.post(lost, json=words, headers=mine)).status_code == 404
            run = await owner.post(
                "/v1/learning/exam/sessions",
                json={"kind": "chapter", "book_id": book_id, "chapter_idx": 0},
                headers=mine,
            )
            assert run.status_code == 201 and run.json()["questions"][0]["answer"] is None
            assert run.json()["remaining_seconds"] is None
            sid = run.json()["id"]
            assert (await stranger.get(f"/v1/learning/exam/sessions/{sid}")).status_code == 404
            graded = await owner.post(
                f"/v1/learning/exam/sessions/{sid}/answers",
                json={"question_id": q.json()["id"], "response": {"index": 1}},
                headers=mine,
            )
            assert graded.json()["correct"] and graded.json()["reveal"]["answer"] == {"index": 1}
            assert (
                await stranger.post(
                    f"/v1/learning/exam/sessions/{sid}/answers",
                    json={"question_id": q.json()["id"]},
                    headers=theirs,
                )
            ).status_code == 404
            finished = await owner.post(
                f"/v1/learning/exam/sessions/{sid}/finish",
                json={"version": run.json()["version"]},
                headers=mine,
            )
            assert finished.status_code == 200 and finished.json()["score"] == 1
            assert finished.json()["report"]["timed_out"] is False
            assert finished.json()["question_count"] == 1
            overview = await owner.get("/v1/learning/overview")
            assert overview.headers["cache-control"] == "no-store"
            stats = overview.json()
            assert stats["last_exam"]["id"] == sid and stats["last_exam"]["book_id"] == book_id
            assert stats["week"]["reviews"] >= 1
            progress = stats["books"][0]
            assert progress["book_id"] == book_id
            assert 0 <= progress["joined"] <= progress["points"]
            assert sum(progress["levels"]) == progress["points"] > 0
            private = (await stranger.get("/v1/learning/overview")).json()
            assert private["books"] == [] and private["last_exam"] is None
            assert not any(private["week"].values())
            assert (
                await owner.post(
                    f"/v1/learning/exam/sessions/{sid}/finish", json={"version": 1}, headers=mine
                )
            ).status_code == 409
            case = await owner.post(
                "/v1/learning/questions",
                json={
                    "book_id": book_id,
                    "chapter_idx": 1,
                    "type": "case",
                    "body": {
                        "q": "案例",
                        "scenario": "两问",
                        "answer": "private-answer",
                        "subs": [
                            {
                                "type": "tf",
                                "q": "第一问",
                                "statement": "对吗？",
                                "explain": "private-feedback",
                                "hints": ["private-hint"],
                            },
                            {
                                "type": "short",
                                "q": "第二问",
                                "points": [{"label": "要点", "rubric": ["private-keyword"]}],
                            },
                        ],
                    },
                    "answer": [{"value": True}, None],
                    "explain": "private-explanation",
                },
                headers=mine,
            )
            assert case.status_code == 201
            case_id = case.json()["id"]
            bank = f"/v1/learning/questions?book={book_id}"
            assert (await stranger.get(bank)).status_code == 404
            draft = (await owner.get(bank + "&status=draft")).json()[0]
            assert (
                draft["answer"] == [{"value": True}, None]
                and draft["explain"] == "private-explanation"
            )
            approval = await owner.post(
                f"/v1/learning/questions/{case_id}/status",
                json={"version": 1, "approved": True},
                headers=mine,
            )
            assert approval.status_code == 200 and "private-" not in approval.text
            for suffix in ("", "&status=approved"):
                approved_bank = await owner.get(bank + suffix)
                assert approved_bank.status_code == 200 and "private-" not in approved_bank.text
                assert all(
                    item["answer"] is None and item["hints"] is None and item["explain"] is None
                    for item in approved_bank.json()
                )
            sess = await owner.post(
                "/v1/learning/exam/sessions",
                json={"kind": "chapter", "book_id": book_id, "chapter_idx": 1},
                headers=mine,
            )
            assert sess.status_code == 201 and "private-" not in sess.text
            assert sess.json()["question_count"] == 1
            assert sess.json()["questions"][0]["body"]["subs"][0]["hint_count"] == 1
            path = "/v1/learning/exam/sessions/" + sess.json()["id"]
            slot = {"question_id": case_id, "sub_idx": 0}
            initial = {
                **slot,
                "tries": 0,
                "hints_used": 0,
                "final": False,
                "score": 0.0,
                "review": None,
            }
            assert sess.json()["progress"] == [initial, {**initial, "sub_idx": 1}]
            assert (
                await owner.post(path + "/finish", json={"version": 1}, headers=mine)
            ).status_code == 409
            assert (await owner.post(path + "/hints", json=slot)).status_code == 403
            assert (
                await stranger.post(path + "/hints", json=slot, headers=theirs)
            ).status_code == 404
            assert (
                await owner.post(path + "/hints", json={**slot, "sub_idx": 2}, headers=mine)
            ).status_code == 422
            hint = await owner.post(
                path + "/hints", json={**slot, "expected_hints_used": 0}, headers=mine
            )
            assert hint.status_code == 200 and hint.json()["hint"] == "private-hint"
            assert (await owner.get(path)).json()["progress"][0] == {**initial, "hints_used": 1}
            rejected = await owner.post(
                path + "/answers",
                json={**slot, "response": {"value": True}, "expected_hints_used": 0},
                headers=mine,
            )
            assert rejected.status_code == 409
            done = await owner.post(
                path + "/answers",
                json={
                    **slot,
                    "response": {"value": True},
                    "expected_hints_used": 1,
                    "expected_tries": 0,
                },
                headers=mine,
            )
            assert done.status_code == 200 and done.json()["score"] == 0.85
            assert done.json()["reveal"] == {
                "answer": {"value": True},
                "explain": "private-feedback",
            }
            assert (
                await owner.post(path + "/finish", json={"version": 1}, headers=mine)
            ).status_code == 409
            short = {
                **slot,
                "sub_idx": 1,
                "response": {"text": "private-response"},
                "expected_tries": 0,
            }
            first = await owner.post(path + "/answers", json=short, headers=mine)
            assert first.status_code == 200 and first.json()["reveal"] is None
            assert (
                await owner.post(path + "/answers", json=short, headers=mine)
            ).status_code == 409
            resumed = await owner.get(path)
            assert resumed.headers["Cache-Control"] == "no-store" and "private-" not in resumed.text
            assert resumed.json()["progress"] == [
                {**initial, "hints_used": 1, "tries": 1, "final": True, "score": 0.85},
                {**initial, "sub_idx": 1, "tries": 1},
            ]
            history = await owner.get("/v1/learning/exam/sessions")
            assert history.status_code == 200 and "private-" not in history.text
            assert all(s["question_count"] == 1 and not s["questions"] for s in history.json())
            give = await owner.post(
                path + "/answers", json={**slot, "sub_idx": 1, "give_up": True}, headers=mine
            )
            assert give.status_code == 200 and give.json()["final"] and give.json()["score"] == 0
            assert (
                await owner.post(path + "/finish", json={"version": 1}, headers=mine)
            ).status_code == 200
            assert "private-" not in (await owner.get(path)).text

            original_clock = app.state.learning_clock
            clock = FakeClock(original_clock.now())
            app.state.learning_clock = clock
            try:
                sessions = "/v1/learning/exam/sessions"
                config = {"kind": "comprehensive", "book_id": book_id, "timed": True}
                for invalid in (
                    {**config, "kind": "chapter", "chapter_idx": 0},
                    {**config, "timed": 1},
                    {**config, "time_limit_seconds": 7200},
                ):
                    assert (
                        await owner.post(sessions, json=invalid, headers=mine)
                    ).status_code == 422
                timed = await owner.post(sessions, json=config, headers=mine)
                assert timed.status_code == 201
                assert timed.json()["config"]["time_limit_seconds"] == 1200
                assert timed.json()["remaining_seconds"] == 1200
                timed_path = sessions + "/" + timed.json()["id"]
                clock.advance(timedelta(seconds=1199, microseconds=999999))
                assert (await owner.get(timed_path)).json()["remaining_seconds"] == 1
                assert (
                    await owner.post(timed_path + "/finish", json={"version": 1}, headers=mine)
                ).status_code == 409
                clock.advance(timedelta(microseconds=1))
                expired = await owner.get(timed_path)
                assert expired.json()["remaining_seconds"] == 0
                assert expired.json()["state"] == "running" and expired.json()["report"] is None
                for action, payload in (
                    ("/hints", slot),
                    ("/answers", {**slot, "response": {"value": True}}),
                ):
                    rejected = await owner.post(timed_path + action, json=payload, headers=mine)
                    assert rejected.status_code == 409 and "private-" not in rejected.text
                assert (
                    await stranger.post(timed_path + "/finish", json={"version": 1}, headers=theirs)
                ).status_code == 404
                timed_done = await owner.post(
                    timed_path + "/finish", json={"version": 1}, headers=mine
                )
                assert timed_done.status_code == 200 and timed_done.json()["score"] == 0
                assert timed_done.json()["report"]["timed_out"] is True
                assert timed_done.json()["report"]["by_type"] == {"single": [0, 1], "case": [0, 1]}
                retry = await owner.post(
                    sessions, json={"kind": "retry", "retry_of": timed.json()["id"]}, headers=mine
                )
                assert retry.status_code == 201 and retry.json()["remaining_seconds"] is None
                assert retry.json()["question_count"] == 2 and "private-" not in retry.text
            finally:
                app.state.learning_clock = original_clock

            library = Library(
                PostgresContentStore(db),
                PostgresLearningStore(db),
                app.state.learning_ids,
                app.state.learning_clock.now,
            )
            section = await library.write_section(
                TenantContext(OWNER),
                UUID(chapter["id"]),
                0,
                "索引",
                [
                    {"t": "sum", "text": "聚簇索引"},
                    {"t": "fig", "visual_id": "tree"},
                    {
                        "t": "p",
                        "s": [{"sid": "s_aa", "text": "🌱树的叶子", "cite": {"kind": "unsourced"}}],
                    },
                ],
                "教材编写",
            )
            chapter_path = f"/v1/learning/chapters/{chapter['id']}"
            section_path = f"/v1/learning/sections/{section.id}"
            draft = (await owner.get(chapter_path)).json()
            ask_path = "/v1/learning/ask"
            selection = {
                "chapter_id": chapter["id"],
                "section_id": str(section.id),
                "block_idx": 2,
                "sid": "s_aa",
                "quote": "叶子",
                "offset": 3,
            }
            query = {
                "bot_id": coach,
                "book_id": book_id,
                "expected_revision": 1,
                "anchor": selection,
                "question": "这是什么意思？",
            }
            async with AsyncClient(base_url=origin, transport=transport) as guest:
                assert (await guest.post(ask_path, json=query)).status_code == 401
            assert (await owner.post(ask_path, json=query)).status_code == 403
            assert (await stranger.post(ask_path, json=query, headers=theirs)).status_code == 404
            assert (
                await owner.post(ask_path, json={**query, "bot_id": writer}, headers=mine)
            ).status_code == 404
            assert (
                await owner.post(ask_path, json={**query, "expected_revision": 2}, headers=mine)
            ).status_code == 409
            invalid = {**query, "anchor": {**selection, "quote": "伪造私密引文"}}
            denied = await owner.post(ask_path, json=invalid, headers=mine)
            assert denied.status_code == 422 and "伪造私密引文" not in denied.text
            assert (
                await owner.post(ask_path, json={**query, "history": []}, headers=mine)
            ).status_code == 422
            before_chats = (await owner.get("/v1/conversations")).json()
            async with db.tenant_transaction(TenantContext(OWNER)) as conn:
                quick_count = await conn.fetchval(
                    "SELECT count(*) FROM public.conversations WHERE kind='quick'"
                )
            with monkeypatch.context() as denied_handoff:
                denied_handoff.setattr(
                    PostgresTaskStore, "create", AsyncMock(side_effect=TaskNotFound)
                )
                assert (await owner.post(ask_path, json=query, headers=mine)).status_code == 422
            async with db.tenant_transaction(TenantContext(OWNER)) as conn:
                assert quick_count == await conn.fetchval(
                    "SELECT count(*) FROM public.conversations WHERE kind='quick'"
                )
            asked = await owner.post(ask_path, json=query, headers=mine)
            assert asked.status_code == 200 and asked.headers["cache-control"] == "no-store"
            reply = asked.json()
            assert reply["bot_id"] == coach and reply["source_quote"] == ""
            # 0007 §4.2: a quick thread with the coach, hidden from the chat list, keepable.
            assert (await owner.get("/v1/conversations")).json() == before_chats
            thread_path = f"/v1/conversations/{reply['conversation_id']}"
            thread = (await owner.get(thread_path)).json()
            assert thread["kind"] == "quick" and thread["bot_ids"] == [coach]
            (question,) = (await owner.get(thread_path + "/messages")).json()
            asked_text = "".join(str(b.get("text", "")) for b in question["content"])
            assert "叶子" in asked_text and "这是什么意思" in asked_text
            assert "聚簇索引" not in asked_text and question["task_id"]
            assert not calls  # the bot answers through its own task, not an inline model call
            theirs_keep = await stranger.post(thread_path + "/keep", headers=theirs)
            assert theirs_keep.status_code == 404
            kept = await owner.post(thread_path + "/keep", headers=mine)
            assert kept.status_code == 200 and kept.json()["kind"] in ("project", "direct")
            assert any(
                c["id"] == reply["conversation_id"]
                for c in (await owner.get("/v1/conversations")).json()
            )
            assert (await owner.post(thread_path + "/keep", headers=mine)).status_code == 404

            rewrite_path = "/v1/duties/tasks"
            rw = {
                "duty": "learning.rewrite",
                "target_id": str(section.id),
                "instruction": "更直白",
                "expected_revision": 1,
                "block_idx": 2,
                "bot_id": writer,
            }
            assert (await stranger.post(rewrite_path, json=rw, headers=theirs)).status_code == 404
            assert (await owner.post(rewrite_path, json=rw)).status_code == 403
            assign_rewrite = await owner.put(
                "/v1/duties/assignments/learning.rewrite", json={"bot_id": writer}, headers=mine
            )
            assert assign_rewrite.status_code == 200
            for invalid_rw, code in (
                ({"expected_revision": 2}, 409),
                ({"block_idx": 1}, 422),
                ({"bot_id": coach}, 409),
                ({"source_ids": []}, 422),
            ):
                assert (
                    await owner.post(rewrite_path, json={**rw, **invalid_rw}, headers=mine)
                ).status_code == code
            proposed = await owner.post(rewrite_path, json=rw, headers=mine)
            assert proposed.status_code == 201 and proposed.json()["bot_id"] == writer
            work = await PostgresDutyStore(db).get(
                TenantContext(OWNER), UUID(proposed.json()["id"])
            )
            assert work.input["block"] == section.blocks[2] and work.input["section_revision"] == 1
            assert {"blocks", "feedback", "sources", "nodes", "links"}.isdisjoint(work.input)
            assert (await owner.get(chapter_path)).json() == draft
            annotations = f"/v1/learning/books/{book_id}/annotations"
            anchor = {
                "chapter_id": chapter["id"],
                "section_id": str(section.id),
                "block_idx": 1,
                "kind": "visual",
                "visual_id": "tree",
                "step": 0,
                "elements": ["leaf"],
                "x": 42,
                "y": 15,
            }
            pin = {"anchor": anchor, "kind": "comment", "body": "叶节点", "expected_revision": 1}
            stale = {**pin, "expected_revision": 2}
            assert (await stranger.post(annotations, json=stale, headers=theirs)).status_code == 404
            assert (await owner.post(annotations, json=stale, headers=mine)).status_code == 409
            for patch in ({"visual_id": "other"}, {"x": -1}, {"step": True}, {"block_idx": 2}):
                invalid_pin = {**pin, "anchor": {**anchor, **patch}}
                assert (
                    await owner.post(annotations, json=invalid_pin, headers=mine)
                ).status_code == 422
            created_pin = await owner.post(annotations, json=pin, headers=mine)
            assert created_pin.status_code == 201 and created_pin.json()["anchor"] == anchor
            mark_id = created_pin.json()["id"]
            reply_path = f"{annotations}/{mark_id}/replies"
            reply_data = {"text": "确认", "version": 1}
            assert (await owner.post(reply_path, json=reply_data, headers=mine)).json()[
                "version"
            ] == 2
            comment, wording = f"{annotations}/{mark_id}", {"body": "叶子节点", "version": 1}
            assert (await owner.patch(comment, json=wording, headers=mine)).status_code == 409
            wording["version"] = 2
            assert (await owner.patch(comment, json=wording)).status_code == 403
            assert (await stranger.patch(comment, json=wording, headers=theirs)).status_code == 404
            assert (
                await owner.patch(comment, json={**wording, "body": ""}, headers=mine)
            ).status_code == 422
            events = PostgresEventLog(db, SystemClock())
            chats = PostgresConversationStore(db, events)
            scope = f"user:{OWNER}"
            answered = await chats.create(
                TenantContext(OWNER),
                ConversationDraft(UUID(int=9101), "quick", scope, "问", (UUID(writer),)),
                SystemClock().now(),
            )
            said = [
                await chats.post(
                    TenantContext(OWNER),
                    MessageDraft(
                        UUID(int=9102 + n),
                        answered.id,
                        kind,
                        who,
                        role,
                        [{"type": "text", "text": "叶子存整行"}],
                        "叶子存整行",
                    ),
                    SystemClock().now(),
                )
                for n, (kind, who, role) in enumerate(
                    (("bot", UUID(writer), "assistant"), ("user", OWNER, "user"))
                )
            ]
            filed = {"message_id": str(UUID(int=9102)), "version": 2}
            assert len(said) == 2
            for wrong in ({"text": "x"}, {"message_id": None}):
                assert (
                    await owner.post(reply_path, json={**filed, **wrong}, headers=mine)
                ).status_code == 422
            assert (
                await owner.post(
                    reply_path, json={**filed, "message_id": str(UUID(int=9103))}, headers=mine
                )
            ).status_code == 404
            assert (await stranger.post(reply_path, json=filed, headers=theirs)).status_code == 404
            signed = await owner.post(reply_path, json=filed, headers=mine)
            assert signed.status_code == 200
            assert signed.json()["replies"][-1]["who"] == f"bot:{writer}"
            assert signed.json()["replies"][-1]["text"] == "叶子存整行"
            wording["version"] = 3
            reworded = await owner.patch(comment, json=wording, headers=mine)
            assert reworded.json()["body"] == "叶子节点" and reworded.json()["version"] == 4
            remove_mark = f"/v1/learning/annotations/{mark_id}"
            assert (await owner.delete(remove_mark, headers=mine)).status_code == 422
            assert (await owner.delete(remove_mark + "?version=1", headers=mine)).status_code == 409
            assert (
                await stranger.delete(remove_mark + "?version=4", headers=theirs)
            ).status_code == 404
            assert (await owner.delete(remove_mark + "?version=4", headers=mine)).status_code == 204
            sentence = {
                "chapter_id": chapter["id"],
                "section_id": str(section.id),
                "block_idx": 2,
                "sid": "s_aa",
                "offset": 1,
                "quote": "树的叶子",
            }
            highlight = {"kind": "highlight", "anchor": sentence, "expected_revision": 1}
            assert (await owner.post(annotations, json=highlight, headers=mine)).status_code == 201
            sentence["offset"] = 2
            assert (await owner.post(annotations, json=highlight, headers=mine)).status_code == 422
            site = book_path + "/site"
            preview_path = site + "/preview"
            assert (await stranger.get(preview_path)).status_code == 404
            assert (await owner.get(preview_path)).status_code == 422
            finalize = chapter_path + "/finalize"
            body = {
                "version": draft["chapter"]["version"],
                "section_versions": {str(section.id): section.version},
            }
            assert (await owner.post(finalize, json=body, headers=mine)).status_code == 422
            feedback = {"version": section.version, "state": "wrong", "feedback": "请补全例子"}
            review = section_path + "/review"
            assert (await stranger.post(review, json=feedback, headers=theirs)).status_code == 404
            response = await owner.post(review, json=feedback, headers=mine)
            assert (
                response.status_code == 200 and response.json()["feedback"] == feedback["feedback"]
            )
            assert (await owner.post(review, json=feedback, headers=mine)).status_code == 409
            # A user must re-confirm the newer draft, even if the chapter version did not change.
            body["confirm"] = True
            assert (await owner.post(finalize, json=body, headers=mine)).status_code == 409
            body["section_versions"] = {str(section.id): response.json()["version"]}
            assert (await stranger.post(finalize, json=body, headers=theirs)).status_code == 404
            decided = await owner.post(finalize, json=body, headers=mine)
            assert decided.status_code == 200 and decided.json()["status"] == "final"
            snapshot = decided.json()["finalized_snapshot"]["sections"][0]
            assert snapshot["id"] == str(section.id) and snapshot["review"] == "wrong"
            assert snapshot["version"] == response.json()["version"]
            assert (await owner.post(finalize, json=body, headers=mine)).status_code == 409
            assert (await owner.get("/v1/learning/shelf")).json()[0]["status"] == "done"
            assert (await owner.post(section_path + "/read", headers=mine)).json()["read_at"]
            assert (await owner.get(section_path + "/revisions")).headers[
                "cache-control"
            ] == "no-store"
            preview = await owner.get(preview_path)
            assert preview.headers["Cache-Control"] == "no-store"
            assert preview.status_code == 200
            assert "聚簇索引" in preview.text
            assert not any(
                x in preview.text for x in ("叶子", "叶节点", "tree", mark_id, "feedback", "s_aa")
            )
            assert not (await owner.get(site)).json()["live"]
            publish = {"preview_digest": preview.json()["preview_digest"]}
            export = site + "/export"
            assert (await owner.get(preview_path + "?map=everything")).status_code == 422
            assert (await owner.get(preview_path + "?notes=true&map=all")).status_code == 200
            assert (await owner.post(export, json=publish, headers=mine)).status_code == 401
            assert (await owner.post(site, json=publish, headers=mine)).status_code == 401
            for client, headers in ((owner, mine), (stranger, theirs)):
                step = await client.post(
                    "/v1/auth/step-up", json={"password": PASSWORD}, headers=headers
                )
                assert step.status_code == 204
                headers[CSRF_HEADER] = step.headers[CSRF_HEADER]
            assert (await stranger.post(site, json=publish, headers=theirs)).status_code == 404
            assert (await owner.post(site, json=publish)).status_code == 403
            for invalid in ({}, {**publish, "keep_unsourced": True}):
                assert (await owner.post(site, json=invalid, headers=mine)).status_code == 422
            assert (
                await owner.post(site, json={"preview_digest": "0" * 64}, headers=mine)
            ).status_code == 409
            assert (await stranger.post(export, json=publish, headers=theirs)).status_code == 404
            assert (await owner.post(export, json=publish)).status_code == 403
            assert (await owner.post(export, json={}, headers=mine)).status_code == 422
            stale = {"preview_digest": "0" * 64}
            assert (await owner.post(export, json=stale, headers=mine)).status_code == 409
            archive = await owner.post(export, json=publish, headers=mine)
            assert archive.status_code == 200 and archive.content.startswith(b"PK")
            assert archive.headers["Content-Type"] == "application/zip"
            assert archive.headers["Cache-Control"] == "no-store"
            assert not (await owner.get(site)).json()["live"]
            sent = await owner.post(site, json=publish, headers=mine)
            assert sent.status_code == 200
            public = sent.json()["path"]
            assert (await owner.post(site, json=publish, headers=mine)).status_code == 409
            async with AsyncClient(base_url=origin, transport=transport) as anon:
                assert (await anon.get(preview_path)).status_code == 401
                response = await anon.get(public)
                assert response.json()["manifest"] == preview.json()["manifest"]
                assert response.headers["cache-control"] == "no-store"
                page = await anon.get(public, headers={"Accept": "text/html"})
                assert "text/html" in page.headers["Content-Type"]
                assert "sandbox" in page.headers["Content-Security-Policy"]
                assert "聚簇索引" in page.text and "叶子" not in page.text
                remove = site + "?slug=" + sent.json()["slug"]
                assert (await stranger.delete(remove, headers=theirs)).status_code == 404
                assert (
                    await owner.delete(site + "?slug=staleslug123", headers=mine)
                ).status_code == 409
                assert (await anon.get(public)).status_code == 200
                assert (await owner.delete(remove, headers=mine)).status_code == 204
                assert (await anon.get(public)).status_code == 404
                assert (await owner.post(site, json=publish, headers=mine)).status_code == 409
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            for sql in (
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                # A note sent back with a question is remembered by the bot that redoes it.
                "DELETE FROM public.memory_items WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM admin.jobs WHERE kind IN ('duty.run','conversation.quick.expire')"
                " AND owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])"
                " AND kind IN ('agent', 'project', 'domain')",
                "DELETE FROM public.learn_books WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.learn_notes WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.learn_sources WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.learn_links WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.learn_memberships WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.learn_nodes WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.learn_spaces WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.learn_settings WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
            ):
                conn.execute(sql, owners)
