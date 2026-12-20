"""Exercise the actual HTTP, WebSocket, RLS and webhook boundaries together."""

import asyncio
import json
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from httpx2 import AsyncClient
from test_realtime_socket import PASSWORD, USERS, _gateway, _login_users, _next
from test_realtime_socket import users as users

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.tenancy import TenantContext
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.triggers import PostgresTriggerStore


@pytest.mark.integration
async def test_trigger_crud_realtime_and_hook_secrecy(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path, caplog
):
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, automation=True, pool_size=1) as server,
    ):
        base, app = server
        app.state.run_bots = False
        owner, other = await _login_users(migrated_database, server, http)
        bot = await owner.post(
            "/v1/bots",
            {"template": "research", "slug": "scout", "name": "Scout"},
            key=UUID(int=8890),
        )
        url = base + "/v1/triggers"
        body = {
            "name": "Reports",
            "bot_id": bot["id"],
            "kind": "webhook",
            "task_template": {"title": "Review report"},
        }
        response = await http.get(url)
        assert response.status_code == 401
        response = await http.post(url, json=body)
        assert response.status_code == 401
        response = await http.post(url, json=body, headers={"Cookie": owner.cookie})
        assert response.status_code == 403

        async def elevate(session):
            result = await http.post(
                base + "/v1/auth/step-up",
                json={"password": PASSWORD},
                headers={"Cookie": session.cookie, CSRF_HEADER: session.csrf},
            )
            assert result.status_code == 204
            session.cookie = "; ".join(
                row.split(";", 1)[0] for row in result.headers.get_list("set-cookie")
            )
            return {"Cookie": session.cookie, CSRF_HEADER: result.headers[CSRF_HEADER]}

        mine = await elevate(owner)
        theirs = await elevate(other)
        response = await http.post(url, json=body, headers=theirs)
        assert response.status_code == 404
        for bad in (
            {"kind": "schedule", "spec": {"cron": "* * * * 9"}},
            {"kind": "event", "spec": {"event_type": "unknown.event"}},
            {"kind": "event", "spec": {"event_type": "task.created", "condition": "unknown()"}},
            {"task_template": {"title": "Invalid", "device_job": {}}},
        ):
            response = await http.post(url, json={**body, **bad}, headers=mine)
            assert response.status_code == 422
        channel = "triggers:" + bot["id"]
        subscribe = json.dumps({"op": "subscribe", "channels": [{"name": channel}]})
        async with other.socket() as ws:
            await ws.send(subscribe)
            assert (await _next(ws, "error"))["code"] == "not_found"
        headers = {**mine, "Idempotency-Key": str(UUID(int=8891))}
        async with owner.socket() as ws:
            await ws.send(subscribe)
            await _next(ws, "subscribed")
            created = await http.post(url, json=body, headers=headers)
            assert created.status_code == 201, created.text
            assert created.headers["Cache-Control"] == "no-store"
            key = created.json()["id"]
            secret = created.json()["webhook_secret"]
            assert secret.startswith("mtl_hook_")
            notice = await _next(ws, "trigger.created")
            assert notice["data"]["payload"]["trigger_id"] == key and secret not in str(notice)
        replay = await http.post(url, json=body, headers=headers)
        assert (
            replay.status_code == 201
            and replay.json()["secret_shown"]
            and secret not in replay.text
        )
        item = url + "/" + key
        hook = base + "/v1/hooks/" + key + "/"
        response = await http.get(item, headers=theirs)
        assert response.status_code == 404
        response = await http.get(item + "/fires", headers=theirs)
        assert response.status_code == 404
        response = await http.get(url, headers=theirs)
        assert response.json() == []
        response = await http.patch(item, json={"version": 1, "enabled": False}, headers=theirs)
        assert response.status_code == 404
        response = await http.post(hook + "wrong", json={})
        assert response.status_code == 404
        response = await http.post(hook + secret, json=["bad"])
        assert response.status_code == 422
        response = await http.post(hook + secret, json={"large": "x" * 17000})
        assert response.status_code == 422
        external = {"Idempotency-Key": "report-17"}
        payload = {"report": "sensitive-hook-context"}
        results = await asyncio.gather(
            *(http.post(hook + secret, json=payload, headers=external) for _ in range(2))
        )
        assert [r.status_code for r in results] == [202, 202], [
            (r.status_code, r.text) for r in results
        ]
        assert results[0].json() == {"accepted": True}
        for _ in range(58):
            repeated = await http.post(hook + secret, json=payload, headers=external)
            assert repeated.status_code == 202
        limited = await http.post(hook + secret, json=payload)
        assert limited.status_code == 429 and limited.json()["error"]["code"] == "rate_limited"
        [fire] = (await http.get(item + "/fires", headers=mine)).json()
        task_id = UUID(fire["task_id"])
        ctx = TenantContext(next(iter(USERS)))
        db = await app.state.databases.get()
        events = PostgresEventLog(db, app.state.task_clock)
        task = await PostgresTaskStore(db, events).get(ctx, task_id)
        assert task.trigger_id == UUID(key) and task.untrusted_handoff
        assert await PostgresTriggerStore(db, events).input_for(ctx, task_id) == {
            "source": "webhook",
            "payload": payload,
        }
        async with db.tenant_transaction(ctx) as conn:
            ciphertext = await conn.fetchval(
                "SELECT context::text FROM public.trigger_fires WHERE task_id=$1", task_id
            )
        assert "sealed" in ciphertext
        for text in [
            ciphertext,
            repr(task),
            str(await events.list(ctx)),
            caplog.text,
            (await http.get(item, headers=mine)).text,
            (await http.get(url, headers=mine)).text,
        ]:
            assert (
                secret not in text
                and payload["report"] not in text
                and "webhook_secret_hash" not in text
            )
        fire_headers = {**mine, "Idempotency-Key": str(UUID(int=8892))}
        a = await http.post(item + "/fire", headers=fire_headers)
        b = await http.post(item + "/fire", headers=fire_headers)
        assert a.status_code == 201 and a.json() == b.json() and a.json()["task_id"] != str(task_id)
        response = await http.get(item + "/fires", headers=mine)
        assert len(response.json()) == 2
        change = {"version": 1, "enabled": False}
        response = await http.patch(item, json=change, headers=mine)
        assert response.status_code == 200
        response = await http.patch(item, json=change, headers=mine)
        assert response.status_code == 409
        response = await http.post(item + "/fire", headers=mine)
        assert response.status_code == 409
        response = await http.post(hook + secret, json={})
        assert response.status_code == 404
        response = await http.patch(item, json={"version": 2, "enabled": True}, headers=mine)
        assert response.status_code == 200
        deleted = await http.delete(item + "?version=3", headers=mine)
        assert deleted.status_code == 204
        response = await http.post(hook + secret, json={})
        assert response.status_code == 404
        response = await http.get(item, headers=mine)
        assert response.status_code == 404

        # The workspace decision and webhook receipt share the single pooled
        # connection. Never store a skipped submission as a task or hook input.
        spaces = (await http.get(base + "/v1/workspaces", headers=mine)).json()
        workspace = next(s for s in spaces if bot["id"] in s["bot_ids"])
        updated = await http.patch(
            base + "/v1/workspaces/" + workspace["id"],
            headers=mine,
            json={"if_version": workspace["version"], "settings": {"automation.paused": True}},
        )
        assert updated.status_code == 200
        paused = await http.post(
            url, json=body, headers={**mine, "Idempotency-Key": str(UUID(int=8893))}
        )
        assert paused.status_code == 201
        paused_id = paused.json()["id"]
        incoming = base + "/v1/hooks/" + paused_id + "/" + paused.json()["webhook_secret"]
        assert (await http.post(incoming, json=payload, headers=external)).status_code == 202
        paused_item = url + "/" + paused_id
        [skipped] = (await http.get(paused_item + "/fires", headers=mine)).json()
        assert skipped["outcome"] == "skipped" and skipped["task_id"] is None
        async with db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                "SELECT context FROM public.trigger_fires WHERE trigger_id=$1", UUID(paused_id)
            )
            assert row and row["context"] is None
        manual = await http.post(
            paused_item + "/fire", headers={**mine, "Idempotency-Key": str(UUID(int=8894))}
        )
        assert manual.status_code == 201 and manual.json()["task_id"]


@pytest.mark.integration
async def test_due_to_running_via_live_worker_and_gateway(
    migrated_database, users, tmp_path, monkeypatch
):
    from datetime import timedelta
    from time import perf_counter

    from mantle.automation.models import TriggerDefinition, TriggerSpec, TriggerTemplate
    from mantle.automation.service import TriggerEngine
    from mantle.core.fakes import FakeClock
    from mantle.runtime.supervisor import Supervisor
    from mantle.substrate.bots import PostgresBotStore
    from mantle.substrate.tasks_protocol import Transition
    from mantle.worker import run_triggers

    started = asyncio.Queue()

    async def finish_without_model(self, handle):
        await started.put((perf_counter(), handle))
        await self._service.move(
            handle.tenant, handle.task.id, Transition("done"), lease=handle.run
        )

    monkeypatch.setattr(Supervisor, "_stream", finish_without_model)
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, automation=True) as server,
    ):
        _, app = server
        owner, _ = await _login_users(migrated_database, server, http)
        bot = await owner.post(
            "/v1/bots",
            {"template": "research", "slug": "pulse", "name": "Pulse"},
            key=UUID(int=8895),
        )
        ctx = TenantContext(next(iter(USERS)))
        db = await app.state.databases.get()
        clock = FakeClock(app.state.task_clock.now())
        events = PostgresEventLog(db, clock)
        engine = TriggerEngine(
            PostgresTriggerStore(db, events),
            PostgresTaskStore(db, events),
            PostgresBotStore(db, events),
            clock,
            app.state.task_ids,
        )
        rule, _ = await engine.create(
            ctx,
            TriggerDefinition(
                bot_id=UUID(bot["id"]),
                name="Pulse",
                kind="schedule",
                spec=TriggerSpec(cron="* * * * *"),
                task_template=TriggerTemplate(title="Check in"),
            ),
        )
        stop = asyncio.Event()
        worker = asyncio.create_task(run_triggers(db, migrated_database.app, clock, stop))
        elapsed = []
        try:
            for i in range(20):
                slot = rule.next_fire_at + timedelta(minutes=i)
                start = perf_counter()
                clock.advance(slot - clock.now())
                arrival, handle = await asyncio.wait_for(started.get(), timeout=5)
                elapsed.append(arrival - start)
                assert handle.task.trigger_id == rule.id
                assert slot.isoformat() in handle.task.description
                assert handle.wake and "schedule Pulse" in handle.wake.cause
                if i == 0:
                    async with db.tenant_transaction(ctx) as conn:
                        saved = await conn.fetchrow(
                            "SELECT checkpoint,wake FROM public.runs WHERE id=$1", handle.run.id
                        )
                    assert saved["checkpoint"]["wake"] == handle.wake.checkpoint(
                        handle.run.lease_epoch
                    )
                    assert saved["wake"] == {"role": "system", "content": [handle.wake.notice()]}
                    assert slot.isoformat() not in str(saved["checkpoint"]["wake"])
                assert f"task:{handle.task.id}" in handle.run.tainted_by
            assert sorted(elapsed)[18] < 1
            assert max(elapsed) < 5
            assert (await engine.fetch(ctx, rule.id)).fire_count == 20
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=10)
