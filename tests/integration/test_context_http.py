"""Verify preview and simulated model calls through the real M3 gateway."""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.context.protocol import KnowledgeBoundary
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, origin
from mantle.gateway.app import create_app
from mantle.gateway.context_recall import ContextRecall
from mantle.gateway.model_router import RouterCaller
from mantle.runtime.long_results import LongResults
from mantle.runtime.model import CallRef, LocalModelUnavailable, ModelCall, ModelPiece, ModelReply
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.context_protocol import ContextPiece, ContextSearch, RecallSelection
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.context_traces import PostgresContextRetention, PostgresContextTraceStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import MemoryDraft
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.records_protocol import RecordDraft
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.refs_protocol import RefDraft
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.tasks import PostgresTaskStore

PASSWORD = "synthetic context preview login fixture"
PRIVATE_PROJECT = "context-preview-hidden"
BOT_ID, VISIBLE, HIDDEN, WITHDRAWN = (UUID(int=78_130 + i) for i in range(4))
EXPLICIT, REVOKED, PRIVATE_NOTE, PRIVATE_PIN, URL_PIN = (UUID(int=78_155 + i) for i in range(5))


@pytest.mark.integration
@pytest.mark.parametrize("m5", [False, True])
async def test_preview_and_native_task_share_the_context_boundary(
    m5: bool,
    migrated_database: DatabaseUrls,
    group_db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = SystemClock()
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, clock)
    address = "https://preview.example.test"
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=3,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m3"} | ({"m5"} if m5 else set())),
            public_url=address,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )

    def unavailable(*args: object, **kwargs: object) -> None:
        pytest.fail("The preview must not call a model")

    monkeypatch.setattr(RouterCaller, "stream", unavailable)
    events = PostgresEventLog(group_db, clock)
    ctx = TenantContext(OWNER)
    root = f"user:{OWNER}"
    path = f"{root}/project:{PRIVATE_PROJECT}"
    auth = PostgresAuthStore(group_db)

    async def login(client: AsyncClient, user_id: UUID) -> dict[str, str]:
        user = await auth.user_by_id(user_id)
        assert user is not None
        digest = await app.state.password_hasher.hash_new(
            PASSWORD, username=user.username, email=user.email
        )
        await auth.update_user(user.id, {"password_hash": digest})
        login = await client.post(
            "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
        )
        assert login.status_code == 200
        return {CSRF_HEADER: login.json()["csrf_token"]}

    try:
        await PostgresBotStore(group_db, events).create(
            ctx,
            BotDraft(
                BOT_ID,
                "context-test",
                "Context Test",
                "#345678",
                replace(
                    sample_template(),
                    tools=["memory.recall", "ask_user", *(["memory.remember"] if m5 else [])],
                ),
                instructions="Use project evidence.",
            ),
            clock.now(),
        )
        await PostgresScopeStore(group_db, events).create(
            ctx, root, "project", PRIVATE_PROJECT, "Unrelated project", clock.now()
        )
        memory = PostgresMemoryStore(group_db, events)
        for memory_id, scope, text in (
            (VISIBLE, root, "Nebula experiment uses the validation split"),
            (HIDDEN, path, "Nebula belongs to another project"),
            (WITHDRAWN, root, "Nebula material scheduled for withdrawal"),
            (EXPLICIT, root, "Stratified validation is reproducible"),
            (REVOKED, root, "Private validation evidence scheduled for deletion"),
        ):
            trust: TrustLevel = "untrusted" if memory_id == VISIBLE else "trusted"
            source = origin("file", "file:nebula") if memory_id == VISIBLE else origin("user", root)
            await memory.remember(
                ctx,
                MemoryDraft(memory_id, scope, "fact", text, trust=trust, provenance=source),
                clock.now(),
            )
        await PostgresRecordStore(group_db, events).create(
            ctx,
            RecordDraft(
                PRIVATE_NOTE, path, "note", {"text": "Private notes for the other project"}
            ),
            clock.now(),
        )
        refs = PostgresRefStore(group_db, events)
        for draft in (
            RefDraft(PRIVATE_PIN, root, "record", str(PRIVATE_NOTE), {}),
            RefDraft(URL_PIN, root, "url", "https://example.test/context-reference", {}),
        ):
            await refs.create(ctx, draft, clock.now())
            await refs.pin(ctx, root, draft.id, 0, clock.now())
        transport = ASGITransport(app=app, client=("192.0.2.231", 12345))
        body = {"bot_id": str(BOT_ID), "query": "Nebula"}
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=transport, base_url=address) as owner,
            AsyncClient(transport=transport, base_url=address) as stranger,
        ):
            browser = "/v1/memory/browse"
            assert (await owner.post(browser, json={})).status_code == 401
            route = "/v1/context/preview"
            assert (await owner.post(route, json=body)).status_code == 401
            headers = await login(owner, OWNER)
            outsider = await login(stranger, STRANGER)
            assert (await owner.post(browser, json={})).status_code == 403
            assert (
                await owner.post(browser, json={"limit": 101}, headers=headers)
            ).status_code == 422
            assert (
                await owner.post(browser, json={"cursor": "bad"}, headers=headers)
            ).status_code == 422
            search = {"text": "nebula", "weekly": True, "limit": 2}
            page = await owner.post(browser, json=search, headers=headers)
            assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
            next_page = await owner.post(
                browser, json={**search, "cursor": page.json()["next_cursor"]}, headers=headers
            )
            assert {row["id"] for row in page.json()["items"] + next_page.json()["items"]} == {
                str(VISIBLE),
                str(HIDDEN),
                str(WITHDRAWN),
            }
            assert (
                await stranger.post(browser, json={**search, "scope": root}, headers=outsider)
            ).status_code == 404
            assert (await stranger.post(browser, json=search, headers=outsider)).json()[
                "items"
            ] == []
            listed = await owner.get(
                "/v1/memory", params={"scope": root, "tier": "tentative", "q": "nebula"}
            )
            assert [row["id"] for row in listed.json()["items"]] == [str(VISIBLE)]
            tentative = await owner.post(
                browser, json={**search, "tier": "tentative"}, headers=headers
            )
            assert [row["id"] for row in tentative.json()["items"]] == [str(VISIBLE)]
            assert (await owner.post(route, json=body)).status_code == 403
            assert (await stranger.post(route, json=body, headers=outsider)).status_code == 404
            assert (
                await owner.post(route, json={**body, "query": " "}, headers=headers)
            ).status_code == 422
            result = await owner.post(route, json=body, headers=headers)
            assert result.status_code == 200, result.text
            assert result.headers["cache-control"] == "no-store"
            compiled = result.json()
            assert {item["id"] for item in compiled["included"]} == {
                str(VISIBLE),
                str(WITHDRAWN),
                str(URL_PIN),
            }
            assert compiled["messages"][-1] == {"role": "user", "text": "Nebula"}
            assert "Use project evidence." in compiled["messages"][0]["text"]
            assert "another project" not in result.text
            assert "context-reference" in result.text and "Private notes" not in result.text
            assert set(compiled["tainted_by"]) == {f"memory:{VISIBLE}", f"ref:{URL_PIN}"}
            calls: asyncio.Queue[ModelCall] = asyncio.Queue()
            respond = asyncio.Event()
            withdrawn_text = "Private validation evidence scheduled for deletion"

            async def stream(
                _client: RouterCaller, tenant: TenantContext, call: ModelCall
            ) -> AsyncIterator[ModelPiece]:
                if call.profile != "chat":
                    raise LocalModelUnavailable
                assert tenant.user_id == OWNER
                calls.put_nowait(call)
                await respond.wait()
                last = call.messages[-1]
                if last.tool_call_id == "recall-two":
                    yield ModelPiece(
                        "done",
                        reply=ModelReply(
                            f"Reviewed the validation split ({VISIBLE}) and ({EXPLICIT}).",
                            (),
                            "test",
                        ),
                    )
                    return
                if last.tool_call_id == "recall-one":
                    async with group_db.tenant_transaction(ctx) as conn:
                        await conn.execute(
                            "UPDATE public.memory_items SET status = 'archived' WHERE id = $1",
                            WITHDRAWN,
                        )
                recall = CallRef(
                    "recall-two" if last.role == "tool" else "recall-one",
                    "memory.recall",
                    json.dumps(
                        {
                            "query": "validation",
                            "scope": root,
                            "kinds": ["fact"],
                            "include_archived": True,
                        }
                    ),
                )
                yield ModelPiece("done", reply=ModelReply(withdrawn_text, (recall,), "test"))

            monkeypatch.setattr(RouterCaller, "stream", stream)
            refresh = ContextRecall.refresh

            async def withdraw_before_use(
                self: ContextRecall,
                tenant: TenantContext,
                boundary: KnowledgeBoundary,
                selection: RecallSelection,
            ) -> RecallSelection:
                ids = {piece.id for piece in selection.pieces}
                # Recalled material, and what is missing from the next selection of memories.
                assert EXPLICIT in ids or ids == {WITHDRAWN}
                if REVOKED in ids:
                    async with group_db.tenant_transaction(ctx) as conn:
                        await conn.execute(
                            "UPDATE public.memory_items SET status = 'deleted' WHERE id = $1",
                            REVOKED,
                        )
                return await refresh(self, tenant, boundary, selection)

            monkeypatch.setattr(ContextRecall, "refresh", withdraw_before_use)
            forgotten: set[str] = set()
            withdraw = LongResults.withdraw

            def forget(self: LongResults, live: set[str], given: list[str]) -> None:
                forgotten.update(set(given) - live)
                withdraw(self, live, given)

            monkeypatch.setattr(LongResults, "withdraw", forget)
            task = await owner.post(
                "/v1/tasks",
                json={"bot_id": str(BOT_ID), "title": "Nebula"},
                headers={**headers, "Idempotency-Key": str(UUID(int=78_140 + 1000 * int(m5)))},
            )
            assert task.status_code == 201, task.text
            async with asyncio.timeout(10):
                call = await calls.get()
                assert call.messages[-1].content == "Nebula"
                assert (call.max_output_tokens, call.minimum_context_tokens) == (4096, 16_384)
                assert call.run_id is not None
                prompt = "\n".join(message.content for message in call.messages)
                assert f'<external source="memory:{VISIBLE}">' in prompt
                assert "another project" not in prompt
                trace_route = f"/v1/runs/{call.run_id}/context"
                trace_reply = await owner.get(trace_route)
                assert trace_reply.status_code == 200, trace_reply.text
                assert trace_reply.headers["cache-control"] == "no-store"
                assert {item["id"] for item in trace_reply.json()["blocks"]} == {
                    str(VISIBLE),
                    str(WITHDRAWN),
                    str(URL_PIN),
                }
                assert "experiment uses the validation split" not in trace_reply.text
                assert (await stranger.get(trace_route)).status_code == 404
                traces = PostgresContextTraceStore(group_db)
                stored = await traces.get(ctx, call.run_id, clock.now())
                assert stored is not None
                (lease,) = await PostgresTaskStore(group_db, events).runs(
                    ctx, UUID(task.json()["id"])
                )
                assert lease.id == call.run_id
                assert not await traces.save(TenantContext(STRANGER), lease, stored)
                assert not await traces.save(
                    ctx, replace(lease, lease_epoch=lease.lease_epoch + 1), stored
                )
                await traces.mark_used(
                    TenantContext(STRANGER), lease, frozenset({VISIBLE}), clock.now()
                )
                await traces.mark_used(
                    ctx,
                    replace(lease, lease_epoch=lease.lease_epoch + 1),
                    frozenset({VISIBLE}),
                    clock.now(),
                )
                original = await memory.get(ctx, VISIBLE)
                assert original is not None and original.use_count == 0
                respond.set()
                after_recall = await calls.get()
                assert after_recall.messages[-1].role == "tool"
                if m5:
                    assert after_recall.messages[-1].content == "Earlier tool output was withheld."
                    assert all(
                        "Stratified validation" not in part.content
                        for part in after_recall.messages
                    )
                else:
                    assert str(VISIBLE) in after_recall.messages[-1].content
                    assert str(EXPLICIT) in after_recall.messages[-1].content
                assert str(REVOKED) not in after_recall.messages[-1].content
                assert "another project" not in after_recall.messages[-1].content
                assert all(withdrawn_text not in entry.content for entry in after_recall.messages)
                assert any(
                    "material scheduled for withdrawal" in entry.content
                    for entry in after_recall.messages
                )
                after_archive = await calls.get()
                assert all(
                    "material scheduled for withdrawal" not in entry.content
                    for entry in after_archive.messages
                )
                # Nor can the run read on in a copy of it.
                assert forgotten == ({f"memory:{WITHDRAWN}"} if m5 else set())
                while True:
                    async with group_db.tenant_transaction(ctx) as conn:
                        run = await conn.fetchrow(
                            "SELECT status, tainted_by, checkpoint FROM public.runs WHERE id = $1",
                            call.run_id,
                        )
                    if run is not None and run["status"] == "done":
                        assert set(run["tainted_by"]) == {f"memory:{VISIBLE}", f"ref:{URL_PIN}"}
                        assert withdrawn_text not in str(run["checkpoint"])
                        break
                    await asyncio.sleep(0.05)
            used = await memory.get(ctx, VISIBLE)
            assert used is not None and used.use_count == 1 and used.last_used_at is not None
            used = await memory.get(ctx, EXPLICIT)
            if m5:
                assert used is not None and used.use_count == 0
                # Task, policy, approval, job and exact continuation all use real stores.
                # Only the two chat responses are simulated. The model never re-issues the write.
                saved_text = "One specifically approved preference"
                calls_seen = []

                async def remember(
                    _client: RouterCaller, tenant: TenantContext, request: ModelCall
                ) -> AsyncIterator[ModelPiece]:
                    if request.profile != "chat":
                        raise LocalModelUnavailable
                    calls_seen.append(request)
                    if len(calls_seen) == 1:
                        action = CallRef(
                            "save",
                            "memory.remember",
                            json.dumps({"kind": "preference", "content": saved_text}),
                        )
                        yield ModelPiece("done", reply=ModelReply("", (action,), "test"))
                    else:
                        yield ModelPiece("done", reply=ModelReply("Done", (), "test"))

                monkeypatch.setattr(RouterCaller, "stream", remember)
                start = await owner.post(
                    "/v1/tasks",
                    json={"bot_id": str(BOT_ID), "title": "Nebula"},
                    headers={**headers, "Idempotency-Key": str(UUID(int=79_141))},
                )
                assert start.status_code == 201, start.text
                async with asyncio.timeout(12):
                    while True:
                        pending = await owner.get("/v1/approvals")
                        if pending.json():
                            break
                        await asyncio.sleep(0.05)
                    (item,) = pending.json()
                    assert item["action"]["class"] == "memory.write"
                    assert item["tainted_by"] and saved_text not in pending.text
                    approved = await owner.post(
                        "/v1/approvals/" + item["id"] + "/approve", headers=headers
                    )
                    assert approved.status_code == 200, approved.text
                    while True:
                        async with group_db.tenant_transaction(ctx) as conn:
                            status = await conn.fetchval(
                                "SELECT status FROM public.runs WHERE id=$1", UUID(item["run_id"])
                            )
                        if status in ("failed", "done", "cancelled"):
                            break
                        await asyncio.sleep(0.05)
                    assert status == "done" and len(calls_seen) == 2
                    assert calls_seen[1].messages[-1].role == "tool"
                    async with group_db.tenant_transaction(ctx) as conn:
                        assert (
                            await conn.fetchval(
                                "SELECT count(*) FROM public.memory_items WHERE content=$1",
                                saved_text,
                            )
                            == 1
                        )
                        assert await conn.fetchval(
                            "SELECT consumed_at IS NOT NULL AND invocation IS NULL FROM public.approvals WHERE id=$1",
                            UUID(item["id"]),
                        )
                # Another task ends and its notes rank above a memory this run began with.
                # Nothing was taken back, so the run keeps the memory and its tool results.
                candidates = PostgresContextSource.candidates
                outranked, later = False, []

                async def ranked(
                    self: PostgresContextSource, tenant: TenantContext, search: ContextSearch
                ) -> tuple[ContextPiece, ...]:
                    found = await candidates(self, tenant, search)
                    return tuple(p for p in found if not (outranked and p.id == VISIBLE))

                async def look(
                    _client: RouterCaller, tenant: TenantContext, request: ModelCall
                ) -> AsyncIterator[ModelPiece]:
                    nonlocal outranked
                    if request.profile != "chat":
                        raise LocalModelUnavailable
                    later.append(request)
                    if len(later) == 3:
                        yield ModelPiece("done", reply=ModelReply("Done", (), "test"))
                        return
                    if len(later) == 2:
                        async with group_db.tenant_transaction(ctx) as conn:
                            await conn.execute(
                                "UPDATE public.memory_items SET status='archived' WHERE id = $1",
                                VISIBLE,
                            )
                    outranked = True
                    ask = json.dumps({"query": "reproducible", "scope": root})
                    recall = CallRef(f"look-{len(later)}", "memory.recall", ask)
                    yield ModelPiece("done", reply=ModelReply("", (recall,), "test"))

                monkeypatch.setattr(PostgresContextSource, "candidates", ranked)
                monkeypatch.setattr(ContextRecall, "refresh", refresh)
                monkeypatch.setattr(RouterCaller, "stream", look)
                start = await owner.post(
                    "/v1/tasks",
                    json={"bot_id": str(BOT_ID), "title": "Nebula"},
                    headers={**headers, "Idempotency-Key": str(UUID(int=79_142))},
                )
                assert start.status_code == 201, start.text
                async with asyncio.timeout(12):
                    while len(later) < 3:
                        await asyncio.sleep(0.05)
                fact = "experiment uses the validation split"
                shown = ["\n".join(m.content for m in request.messages) for request in later]
                assert [fact in text for text in shown] == [True, True, False]
                assert "Stratified validation" in later[1].messages[-1].content
                assert later[2].messages[-1].content == "Earlier tool output was withheld."
                return
            assert used is not None and used.use_count == 1 and used.last_used_at is not None
            detail = f"/v1/memory/{VISIBLE}"
            use = (await owner.get(detail)).json()["latest_use"]
            assert use["run_id"] == str(call.run_id) and use["tokens"] > 0
            assert set(use) == {"run_id", "tokens", "created_at", "block", "score"}
            assert (await stranger.get(detail)).status_code == 404
            assert await traces.latest_use(TenantContext(STRANGER), VISIBLE, clock.now()) is None
            final_trace = await traces.get(ctx, call.run_id, clock.now())
            assert final_trace is not None
            signals_path = "/v1/evals/signals"
            snapshot = await owner.get(signals_path)
            assert snapshot.status_code == 200, snapshot.text
            assert snapshot.json() == {
                "uses": 2,
                "wrong": 0,
                "questions": 0,
                "questions_median": 0,
                "contexts": 1,
                "tokens_latest": final_trace.tokens,
                "tokens_median": final_trace.tokens,
            }
            assert (await stranger.get(signals_path)).json()["uses"] == 0
            await memory.feedback(ctx, VISIBLE, "wrong", clock.now())
            assert (await owner.get(signals_path)).json()["wrong"] == 1
            line_id = (await owner.get(detail)).json()["lineage"][0]["id"]
            undone = await owner.post(f"/v1/memory/lineage/{line_id}/undo", headers=headers)
            assert undone.status_code == 204, undone.text
            assert (await owner.get(signals_path)).json()["wrong"] == 0
            clock_now = clock.now()
            retention = PostgresContextRetention(group_db)
            assert await retention.purge(clock_now + timedelta(days=60)) == 0
            with psycopg.connect(psycopg_url(migrated_database.admin)) as cleanup:
                cleanup.execute(
                    "UPDATE public.context_traces SET created_at = %s WHERE run_id = %s",
                    (clock_now - timedelta(days=31), call.run_id),
                )
            assert (await owner.get(detail)).json()["latest_use"] is None
            assert (await owner.get(signals_path)).json()["contexts"] == 0
            assert await retention.purge(clock_now) == 1
            assert (await owner.get(trace_route)).status_code == 404

            async def follow_up(
                _client: RouterCaller, tenant: TenantContext, call: ModelCall
            ) -> AsyncIterator[ModelPiece]:
                if call.profile != "chat":
                    raise LocalModelUnavailable
                assert tenant.user_id == OWNER
                calls.put_nowait(call)
                question = CallRef(
                    "choose-plan", "ask_user", '{"question":"Which plan should I use?"}'
                )
                reply = (
                    ModelReply("I will use the blue plan.", (), "test")
                    if call.messages[-1].content == "Use the blue plan"
                    else ModelReply("", (question,), "test")
                )
                yield ModelPiece("done", reply=reply)

            monkeypatch.setattr(RouterCaller, "stream", follow_up)
            created = await owner.post(
                "/v1/conversations", json={"bot_ids": [str(BOT_ID)]}, headers=headers
            )
            assert created.status_code == 201, created.text
            conversation_id = created.json()["id"]
            posts = f"/v1/conversations/{conversation_id}/messages"
            first = await owner.post(
                posts,
                json={"content": [{"type": "text", "text": "@context-test plan this run"}]},
                headers={**headers, "Idempotency-Key": str(UUID(int=78_141))},
            )
            assert first.status_code == 201, first.text
            async with asyncio.timeout(12):
                planning = await calls.get()
                assert planning.messages[-1].content == "@context-test plan this run"
                while True:
                    listing = await owner.get("/v1/tasks", params={"conversation": conversation_id})
                    waiting = next(
                        (item for item in listing.json() if item["status"] == "waiting"), None
                    )
                    if waiting is not None:
                        break
                    await asyncio.sleep(0.05)
                answer = await owner.post(
                    posts,
                    json={
                        "task_id": waiting["id"],
                        "content": [{"type": "text", "text": "Use the blue plan"}],
                    },
                    headers={**headers, "Idempotency-Key": str(UUID(int=78_142))},
                )
                assert answer.status_code == 201, answer.text
                resumed = await calls.get()
                assert resumed.run_id == planning.run_id
                assert resumed.messages[-1].content == "Use the blue plan"
                assert any("plan this run" in message.content for message in resumed.messages[:-1])
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as cleanup:
            cleanup.execute("DELETE FROM admin.jobs WHERE owner_id = %s", (OWNER,))
            cleanup.execute("DELETE FROM public.episodes WHERE owner_id = %s", (OWNER,))
            cleanup.execute("DELETE FROM public.summaries WHERE owner_id = %s", (OWNER,))
            cleanup.execute("DELETE FROM public.messages WHERE owner_id = %s", (OWNER,))
            cleanup.execute(
                "DELETE FROM public.memory_items WHERE owner_id = %s AND content = %s",
                (OWNER, "One specifically approved preference"),
            )
            cleanup.execute("DELETE FROM public.runs WHERE bot_id = %s", (BOT_ID,))
            cleanup.execute("DELETE FROM public.tasks WHERE bot_id = %s", (BOT_ID,))
            cleanup.execute("DELETE FROM public.conversations WHERE owner_id = %s", (OWNER,))
            cleanup.execute(
                "DELETE FROM public.memory_items WHERE id = ANY(%s::uuid[])",
                ([VISIBLE, HIDDEN, WITHDRAWN, EXPLICIT, REVOKED],),
            )
            cleanup.execute("DELETE FROM public.bots WHERE id = %s", (BOT_ID,))
