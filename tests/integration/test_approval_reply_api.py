"""The real browser/session, approval ledger and chat. Only the model is simulated."""

import asyncio
import json
from datetime import timedelta
from uuid import UUID

import pytest
from httpx2 import AsyncClient
from test_realtime_socket import USERS, _gateway, _login_users
from test_realtime_socket import users as users

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.tenancy import TenantContext
from mantle.gateway.model_router import RouterCaller
from mantle.runtime.model import ModelPiece, ModelReply
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import (
    ConversationChanges,
    ConversationDraft,
    MessageDraft,
    validate_content,
)
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_protocol import AccessNotFound, ApprovalDraft, Review
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft, Transition


@pytest.mark.integration
async def test_reply_scope_clarification_snapshot_concurrency_and_chat(
    migrated_database, users, tmp_path, monkeypatch
):
    captured = []
    answer = {"decision": "once", "target": 1, "confidence": 0.89}
    classified, resume = asyncio.Event(), asyncio.Event()
    resume.set()

    async def model(self, ctx, call):
        captured.append(call)
        classified.set()
        await resume.wait()
        yield ModelPiece("done", reply=ModelReply(json.dumps(answer), (), "sim"))

    monkeypatch.setattr(RouterCaller, "stream", model)
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, automation=True, documents=True) as server,
    ):
        base, app = server
        app.state.run_bots = False
        owner, other = await _login_users(migrated_database, server, http)
        mine = {"Cookie": owner.cookie, CSRF_HEADER: owner.csrf}
        theirs = {"Cookie": other.cookie, CSRF_HEADER: other.csrf}
        ctx = TenantContext(next(iter(USERS)))
        db = await app.state.databases.get()
        clock = app.state.supervision_clock
        events = PostgresEventLog(db, clock)
        tasks = PostgresTaskStore(db, events)
        messages = PostgresConversationStore(db, events)
        access = PostgresDeviceAccessStore(db, clock)
        url = base + "/v1/approvals/reply"

        async def pending(n, *, chat=False):
            bot = await owner.post(
                "/v1/bots",
                {"template": "research", "slug": f"bot{n}", "name": f"Bot {n}"},
                key=UUID(int=n),
            )
            bid = UUID(bot["id"])
            tid, rid, aid, cid, mid = (UUID(int=n + i) for i in range(1, 6))
            now = clock.now()
            if chat:
                await messages.create(
                    ctx, ConversationDraft(cid, "direct", f"user:{ctx.user_id}", None, (bid,)), now
                )
            await tasks.create(
                ctx, TaskDraft(tid, bid, "Review", {}, conversation_id=cid if chat else None), now
            )
            run = await tasks.start_next(ctx, bid, rid, now, user_limit=5)
            review = Review(
                {"class": "files.write", "scope": bot["scope_id"], "bot_version": bot["version"]},
                "private-summary",
                now + timedelta(hours=1),
            )
            await access.request(
                ctx,
                ApprovalDraft(
                    aid,
                    None,
                    bid,
                    "tool.execute",
                    bot["scope_id"],
                    tid,
                    rid,
                    {"lease_epoch": run.lease_epoch, "fingerprint": "private-value"},
                    review,
                ),
                now,
            )
            await tasks.checkpoint(ctx, rid, {"approval_id": str(aid)}, None)
            await tasks.transition(
                ctx, tid, Transition("waiting", "approval", "Approve"), None, now
            )
            if chat:
                content, plain = validate_content(
                    [
                        {
                            "type": "choice",
                            "question_id": str(aid),
                            "prompt": "Allow write?",
                            "options": [
                                {"id": "once", "label": "Allow once"},
                                {"id": "deny", "label": "Deny"},
                            ],
                        }
                    ]
                )
                await messages.post(
                    ctx,
                    MessageDraft(
                        mid,
                        cid,
                        "bot",
                        bid,
                        "assistant",
                        content,
                        plain,
                        task_id=tid,
                        run_id=rid,
                        provenance={"approval": str(aid)},
                    ),
                    now,
                )
                await access.attach_message(ctx, aid, mid)
            return aid, mid

        first, mid = await pending(9430, chat=True)
        body = {"approval_ids": [str(first)], "text": "可以"}
        for headers, expected in (({}, 401), ({"Cookie": owner.cookie}, 403), (theirs, 404)):
            response = await http.post(url, json=body, headers=headers)
            assert response.status_code == expected
        for updates in (
            {"text": " "},
            {"text": "A" * 257},
            {"approval_ids": []},
            {"approval_ids": [str(first)] * 2},
            {"remember": True},
        ):
            response = await http.post(url, json={**body, **updates}, headers=mine)
            assert response.status_code == 422
        response = await http.post(
            url, json={**body, "message_id": str(UUID(int=999))}, headers=mine
        )
        assert response.status_code == 404
        with pytest.raises(AccessNotFound):
            await access.decide(ctx, first, True, True, UUID(int=9400), clock.now(), via_reply=True)
        for text in ("不要？", "记住并允许", "yes, but change the path"):
            response = await http.post(url, json={**body, "text": text}, headers=mine)
            assert response.json()["result"] == "clarify"
        assert not captured
        response = await http.post(url, json=body, headers=mine)
        assert response.json() == {"result": "clarify", "approval_id": None}
        assert response.headers["cache-control"] == "no-store"
        assert (await access.get(ctx, first)).status == "pending"
        [call] = captured
        assert call.profile == "classify" and call.messages[-1].content == "可以"
        assert "private-" not in repr(call.messages) and str(first) not in repr(call.messages)
        answer["confidence"] = 0.95
        classified.clear()
        resume.clear()
        sending = asyncio.create_task(http.post(url, json=body, headers=mine))
        try:
            await asyncio.wait_for(classified.wait(), 4)
            second, _ = await pending(9440)
        finally:
            resume.set()
        assert (await sending).status_code == 409
        ids = [str(second), str(first)]
        response = await http.post(url, json={"approval_ids": ids, "text": "可以"}, headers=mine)
        assert response.json()["result"] == "clarify"
        response = await http.post(
            url, json={"approval_ids": ids, "text": "只批准第一个"}, headers=mine
        )
        assert response.json() == {"result": "approved", "approval_id": str(second)}
        decided = await access.get(ctx, second)
        assert decided.decided_via == "reply" and not decided.remember
        assert (await access.get(ctx, first)).status == "pending"
        answer["decision"] = "deny"
        card = {**body, "text": "不要", "message_id": str(mid)}
        results = await asyncio.gather(*(http.post(url, json=card, headers=mine) for _ in range(2)))
        assert sorted(r.status_code for r in results) in ([200, 404], [200, 409])
        assert (await access.get(ctx, first)).status == "denied"
        assert (await messages.get_message(ctx, mid)).content[0]["answered"] == "deny"
        assert (await tasks.get(ctx, UUID(int=9431))).status == "failed"
        assert (await tasks.get_run(ctx, UUID(int=9432))).error_code == "approval_denied"
        async with db.tenant_transaction(ctx) as connection:
            actors = await connection.fetch(
                """
                SELECT actor FROM public.events WHERE type='approval.decided'
                AND payload->>'approval_id'=ANY($1::text[])
            """,
                ids,
            )
        assert len(actors) == 2
        assert all(
            row["actor"] == {"kind": "user", "id": str(ctx.user_id), "via": "session"}
            for row in actors
        )

        late, late_message = await pending(9460, chat=True)
        await access.expire(ctx, late, clock.now() + timedelta(hours=2))
        before = len(captured)
        expired = await http.post(
            url,
            json={"text": "不要", "approval_ids": [str(late)], "message_id": str(late_message)},
            headers=mine,
        )
        assert expired.status_code in (404, 409)
        assert (await access.get(ctx, late)).status == "expired" and len(captured) == before

        # Pause after the supervisor's last check, just before the write transaction.
        original = PostgresDeviceAccessStore.decide
        committing, proceed = asyncio.Event(), asyncio.Event()

        async def pause(self, *args, **kwargs):
            committing.set()
            await proceed.wait()
            return await original(self, *args, **kwargs)

        monkeypatch.setattr(PostgresDeviceAccessStore, "decide", pause)
        answer["decision"] = "once"
        for n in (9470, 9480):
            withdrawn, message_id = await pending(n, chat=True)
            committing.clear()
            proceed.clear()
            submission = asyncio.create_task(
                http.post(
                    url,
                    headers=mine,
                    json={
                        "approval_ids": [str(withdrawn)],
                        "message_id": str(message_id),
                        "text": "允许一次",
                    },
                )
            )
            try:
                await asyncio.wait_for(committing.wait(), 5)
                if n == 9470:
                    await messages.redact(ctx, message_id, clock.now())
                else:
                    thread = await messages.get(ctx, UUID(int=n + 4))
                    await messages.update(
                        ctx,
                        thread.id,
                        ConversationChanges(archived=True),
                        thread.version,
                        clock.now(),
                    )
            finally:
                proceed.set()
            rejected = await submission
            assert rejected.status_code == 409
            assert (await access.get(ctx, withdrawn)).status == "pending"
