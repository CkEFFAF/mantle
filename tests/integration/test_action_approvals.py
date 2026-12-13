"""Browser-only bot policy preview, approval and recovery, using the live gateway."""

from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from httpx2 import AsyncClient
from test_realtime_socket import PASSWORD, USERS, _gateway, _login_users
from test_realtime_socket import users as users

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.tenancy import TenantContext
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_protocol import ApprovalDraft, Review
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft, Transition


@pytest.mark.integration
async def test_browser_reviews(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path
) -> None:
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
        tasks = PostgresTaskStore(db, PostgresEventLog(db, clock))
        access = PostgresDeviceAccessStore(db, clock)
        bot = await owner.post(
            "/v1/bots",
            {"template": "research", "slug": "scout", "name": "Scout"},
            key=UUID(int=8700),
        )
        bot_id = UUID(bot["id"])
        preview = base + f"/v1/bots/{bot_id}/permissions/preview"
        url = base + "/v1/approvals"
        assert (await http.get(preview, params={"action": "read"})).status_code == 401
        assert (
            await http.get(preview, params={"action": "read"}, headers=theirs)
        ).status_code == 404
        assert (
            await http.get(preview, params={"action": "other"}, headers=mine)
        ).status_code == 422
        assert (
            await http.get(preview, params={"action": "spend", "unit": "usd"}, headers=mine)
        ).status_code == 422
        answer = await http.get(preview, params={"action": "files.write"}, headers=mine)
        assert answer.status_code == 200 and answer.json()["result"] == "ask"
        assert "no-store" in answer.headers["cache-control"]
        assert (await http.get(url, headers=mine)).json() == []
        scope = bot["scope_id"]

        async def pending(n: int) -> str:
            now = clock.now()
            task_id, run_id, key = (UUID(int=n + i) for i in range(3))
            await tasks.create(ctx, TaskDraft(task_id, bot_id, "Write file", {}), now)
            run = await tasks.start_next(ctx, bot_id, run_id, now, user_limit=5)
            assert run is not None
            review = Review(
                {"class": "files.write", "scope": scope, "bot_version": bot["version"]},
                "Write file",
                now + timedelta(hours=1),
            )
            await access.request(
                ctx,
                ApprovalDraft(
                    key,
                    None,
                    bot_id,
                    "tool.execute",
                    scope,
                    task_id,
                    run_id,
                    {"lease_epoch": run.lease_epoch, "fingerprint": "restricted"},
                    review,
                ),
                now,
            )
            await tasks.checkpoint(ctx, run_id, {"approval_id": str(key)}, None)
            await tasks.transition(
                ctx, task_id, Transition("waiting", "approval", "Approve"), None, now
            )
            return url + "/" + str(key)

        path = await pending(8710)
        (item,) = (await http.get(url, headers=mine)).json()
        assert item["summary"] == "Write file" and item["detail"] == {} and item["expires_at"]
        assert (await http.get(url, headers=theirs)).json() == []
        for op in ("/approve", "/deny"):
            assert (await http.post(path + op, json={})).status_code == 401
            assert (
                await http.post(path + op, json={}, headers={"Cookie": owner.cookie})
            ).status_code == 403
            assert (await http.post(path + op, json={}, headers=theirs)).status_code == 404
        assert (
            await http.post(path + "/approve", json={"remember": "yes"}, headers=mine)
        ).status_code == 422
        for op, data in (("/approve", {"remember": True}), ("/decide", {"decision": "always"})):
            assert (await http.post(path + op, json=data, headers=mine)).status_code == 401
        denied = await http.post(path + "/deny", json={}, headers=mine)
        assert denied.status_code == 200 and denied.json()["status"] == "denied"
        task = await tasks.get(ctx, UUID(int=8710))
        assert task and task.status == "failed"
        assert (await http.post(path + "/approve", json={}, headers=mine)).status_code == 409
        path = await pending(8720)
        step = await http.post(base + "/v1/auth/step-up", json={"password": PASSWORD}, headers=mine)
        assert step.status_code == 204
        mine[CSRF_HEADER] = step.headers[CSRF_HEADER]
        mine["Cookie"] = "; ".join(
            row.split(";", 1)[0] for row in step.headers.get_list("set-cookie")
        )
        approved = await http.post(path + "/approve", json={"remember": True}, headers=mine)
        assert approved.status_code == 200, approved.text
        assert approved.json()["remember"] and approved.json()["decided_via"] == "ui"
        task = await tasks.get(ctx, UUID(int=8720))
        assert task and task.status == "running"
        assert (await http.get(preview, params={"action": "files.write"}, headers=mine)).json()[
            "result"
        ] == "allow"
        assert (await http.get(url, headers=mine)).json() == []
        assert (await http.get(url + "?status=approved", headers=mine)).json()[0][
            "id"
        ] == path.split("/")[-1]
