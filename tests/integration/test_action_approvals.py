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


@pytest.mark.integration
async def test_browser_placement_approval_and_fenced_result(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from mantle_protocol import ResultPayload

    from mantle.fabric.links import InvokeEvent

    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, automation=True, pool_size=1) as server,
    ):
        base, app = server
        owner, other = await _login_users(migrated_database, server, http)
        mine = {"Cookie": owner.cookie, CSRF_HEADER: owner.csrf}
        theirs = {"Cookie": other.cookie, CSRF_HEADER: other.csrf}
        bot = await owner.post(
            "/v1/bots",
            {"template": "research", "slug": "runner", "name": "Runner"},
            key=UUID(int=8810),
        )
        ctx = TenantContext(next(iter(USERS)))
        device = UUID(int=8811)
        db = await app.state.databases.get()
        now = app.state.supervision_clock.now()
        async with db.tenant_transaction(ctx) as conn:
            await conn.execute(
                """
              INSERT INTO public.devices (
              id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,excluded,public_key,
              cert_serial,cert_expires_at,enrolled_at,last_inventory_at,protocol_version,client_version)
              VALUES ($1,'user',$2,'Build host','{}','{}','{}',$3,'{}',$4,$5,$6,$7,$7,4,'0.1.0')
            """,
                device,
                ctx.user_id,
                b"h" * 32,
                b"d" * 32,
                "a502",
                now + timedelta(days=30),
                now,
            )

        class Links:
            sent: list[tuple[UUID, int]] = []

            def online(self, owner_id, device_id):
                if owner_id == ctx.user_id and device_id == device:
                    return frozenset({"invoke.v1", "jobs.v1"})
                return None

            async def invoke(self, owner_id, device_id, op, args, *, run_id, lease_epoch, **kwargs):
                assert owner_id == ctx.user_id and device_id == device and op == "compute.job"
                assert (
                    args["argv"] == ["program", "secret-argument"]
                    and args["allowed_root"] == "/project"
                )
                await kwargs["listener"](InvokeEvent("progress", "private-output", percent=50))
                live = await PostgresTaskStore(
                    db, PostgresEventLog(db, app.state.supervision_clock)
                ).get_run(ctx, run_id)
                assert live is not None and live.checkpoint["in_flight"]
                self.sent.append((run_id, lease_epoch))
                return ResultPayload(
                    ok=True,
                    data={"exit_code": 0, "timed_out": False, "stdout_tail": "private-output"},
                )

        links = Links()
        monkeypatch.setattr(app.state, "device_links", links, raising=False)
        url = base + f"/v1/bots/{bot['id']}/placement"
        placement = {"version": bot["version"], "home_device": str(device), "allowed_devices": []}
        job = {
            "bot_id": bot["id"],
            "title": "Run on desktop",
            "device_job": {
                "op": "compute.job",
                "cwd": "/project",
                "steps": [["program", "secret-argument"]],
            },
        }
        key = {"Idempotency-Key": str(UUID(int=8812))}
        assert (await http.put(url, json=placement)).status_code == 401
        assert (
            await http.put(url, json=placement, headers={"Cookie": owner.cookie})
        ).status_code == 403
        other_step = await http.post(
            base + "/v1/auth/step-up", json={"password": PASSWORD}, headers=theirs
        )
        assert other_step.status_code == 204
        theirs[CSRF_HEADER] = other_step.headers[CSRF_HEADER]
        theirs["Cookie"] = "; ".join(
            row.split(";", 1)[0] for row in other_step.headers.get_list("set-cookie")
        )
        assert (await http.put(url, json=placement, headers=theirs)).status_code == 404
        assert (await http.put(url, json=placement, headers=mine)).status_code == 401
        assert (
            await http.post(base + "/v1/tasks", json=job, headers={**mine, **key})
        ).status_code == 401
        step = await http.post(base + "/v1/auth/step-up", json={"password": PASSWORD}, headers=mine)
        assert step.status_code == 204
        mine[CSRF_HEADER] = step.headers[CSRF_HEADER]
        mine["Cookie"] = "; ".join(
            row.split(";", 1)[0] for row in step.headers.get_list("set-cookie")
        )
        assert (
            await http.put(url, json={**placement, "home_device": str(UUID(int=999))}, headers=mine)
        ).status_code == 404
        duplicate = {**placement, "allowed_devices": [str(device), str(device)]}
        assert (await http.put(url, json=duplicate, headers=mine)).status_code == 422
        malformed = {
            **job,
            "device_job": {**job["device_job"], "steps": [["private-argument"], []]},
        }
        rejected = await http.post(base + "/v1/tasks", json=malformed, headers={**mine, **key})
        assert rejected.status_code == 422 and "private-argument" not in rejected.text
        placed = await http.put(url, json=placement, headers=mine)
        assert placed.status_code == 200 and placed.json()["home_device"] == str(device)
        assert (await http.put(url, json=placement, headers=mine)).status_code == 409
        created = await http.post(base + "/v1/tasks", json=job, headers={**mine, **key})
        assert created.status_code == 201 and created.json()["has_device_job"]
        assert "secret-argument" not in created.text
        tid = created.json()["id"]
        replay = await http.post(base + "/v1/tasks", json=job, headers={**mine, **key})
        assert replay.status_code == 201 and replay.json()["id"] == tid
        view = base + "/v1/tasks/" + tid
        assert (await http.get(view, headers=theirs)).status_code == 404

        async def until(status):
            async with asyncio.timeout(10):
                while True:
                    reply = await http.get(view, headers=mine)
                    assert reply.status_code == 200 and "secret-argument" not in reply.text
                    if reply.json()["status"] in (status, "failed"):
                        assert reply.json()["status"] == status
                        return reply.json()
                    await asyncio.sleep(0.05)

        assert (await until("waiting"))["waiting_on"] == "approval"
        approvals = await http.get(base + "/v1/approvals", headers=mine)
        assert "secret-argument" not in approvals.text and not links.sent
        [item] = approvals.json()
        assert item["device_id"] == str(device)
        approved = await http.post(
            base + f"/v1/approvals/{item['id']}/approve", json={}, headers=mine
        )
        assert approved.status_code == 200
        assert (await until("done"))["progress"] == {"total": 1, "completed": 1}
        runs = await http.get(view + "/runs", headers=mine)
        [run] = runs.json()
        assert "private-output" not in runs.text and "secret-argument" not in runs.text
        assert run["device_id"] == str(device) and run["lease_epoch"] > 1
        assert links.sent == [(UUID(run["id"]), run["lease_epoch"])]
        cleared = await http.put(
            url,
            json={"version": placed.json()["version"], "home_device": None, "allowed_devices": []},
            headers=mine,
        )
        assert cleared.status_code == 200 and cleared.json()["home_device"] is None
        fixed = {**job, "device_job": {**job["device_job"], "device_id": str(device)}}
        async with asyncio.timeout(5):
            pinned = await http.post(
                base + "/v1/tasks",
                json=fixed,
                headers={**mine, "Idempotency-Key": str(UUID(int=8813))},
            )
        assert pinned.status_code == 201
        tid = pinned.json()["id"]
        view = base + "/v1/tasks/" + tid
        assert (await until("waiting"))["waiting_on"] == "approval"
        assert (await http.post(view + "/cancel", headers=mine)).status_code == 200
