"""Use browser authentication, live workflow jobs, approval routes and the supervisor."""

import asyncio
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from httpx2 import AsyncClient
from test_realtime_socket import PASSWORD, USERS, _gateway, _login_users
from test_realtime_socket import users as users
from test_workflow_store import NOTICE, approval, clear_workflows, task

from mantle.auth.sessions import CSRF_HEADER
from mantle.runtime.supervisor import Supervisor
from mantle.substrate.tasks_protocol import Transition
from mantle.worker import run_triggers


@pytest.fixture(autouse=True)
def cleanup_api(migrated_database):
    yield
    clear_workflows(migrated_database.admin, list(USERS))


@pytest.mark.integration
async def test_owner_only_workflow_approval_signal_and_task(
    migrated_database: DatabaseUrls, users: None, tmp_path: Path, monkeypatch
):
    captured = []

    async def finish(self, handle):
        captured.append(handle)
        await self._service.move(
            handle.tenant, handle.task.id, Transition("done"), lease=handle.run
        )

    monkeypatch.setattr(Supervisor, "_stream", finish)
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, automation=True, pool_size=2) as server,
    ):
        base, app = server
        owner, other = await _login_users(migrated_database, server, http)
        bot = await owner.post(
            "/v1/bots",
            {"template": "research", "slug": "reviewer", "name": "Reviewer"},
            key=UUID(int=9200),
        )
        url = base + "/v1/workflows"
        gate = {"kind": "wait", "id": "gate", "signal": "release", "condition": "signal.ok"}
        body = {
            "name": "Daily",
            "graph": {
                "nodes": [
                    {**approval(bot["id"]), "timeout_seconds": 120},
                    gate,
                    task(bot["id"]),
                    NOTICE,
                ]
            },
        }
        unauth = await http.get(url)
        assert unauth.status_code == 401
        unauth = await http.post(url, json=body)
        assert unauth.status_code == 401
        bad = await http.post(url, json=body, headers={"Cookie": owner.cookie})
        assert bad.status_code == 403

        async def elevate(session):
            response = await http.post(
                base + "/v1/auth/step-up",
                json={"password": PASSWORD},
                headers={"Cookie": session.cookie, CSRF_HEADER: session.csrf},
            )
            assert response.status_code == 204
            return {
                "Cookie": "; ".join(
                    row.split(";", 1)[0] for row in response.headers.get_list("set-cookie")
                ),
                CSRF_HEADER: response.headers[CSRF_HEADER],
            }

        mine = await elevate(owner)
        theirs = await elevate(other)
        bad = await http.post(url, json=body, headers=theirs)
        assert bad.status_code == 404
        bad = await http.post(
            url, json={"name": "Broken", "graph": {"nodes": [gate, gate]}}, headers=mine
        )
        assert bad.status_code == 422

        def headers(n):
            return {**mine, "Idempotency-Key": str(UUID(int=n))}

        first = await http.post(url, json=body, headers=headers(9201))
        replay = await http.post(url, json=body, headers=headers(9201))
        assert first.status_code == 201 and replay.json() == first.json(), first.text
        workflow = url + "/" + first.json()["id"]
        response = await http.get(url, headers=theirs)
        assert response.json() == []
        response = await http.get(workflow, headers=theirs)
        assert response.status_code == 404
        response = await http.get(workflow, headers=mine)
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        response = await http.post(workflow + "/runs", json={}, headers=theirs)
        assert response.status_code == 404
        inputs = {"version": 1, "inputs": {"note": "private-run-marker"}}
        first = await http.post(workflow + "/runs", json=inputs, headers=headers(9202))
        replay = await http.post(workflow + "/runs", json=inputs, headers=headers(9202))
        assert (
            first.status_code == 201
            and replay.json() == first.json()
            and "private-run-marker" not in first.text
        )
        run = base + "/v1/workflow-runs/" + first.json()["id"]
        response = await http.get(run, headers=theirs)
        assert response.status_code == 404
        response = await http.post(run + "/cancel", headers=theirs)
        assert response.status_code == 404
        patch = {"version": 1, "name": "New name"}
        response = await http.patch(workflow, json=patch, headers=theirs)
        assert response.status_code == 404
        response = await http.patch(workflow, json=patch, headers=mine)
        assert response.status_code == 200 and response.json()["version"] == 2
        response = await http.patch(workflow, json=patch, headers=mine)
        assert response.status_code == 409
        response = await http.post(workflow + "/runs", json={}, headers=headers(9203))
        other_run = base + "/v1/workflow-runs/" + response.json()["id"]
        response = await http.post(other_run + "/cancel", headers=mine)
        assert response.json()["status"] == "cancelled"
        response = await http.delete(workflow + "?version=2", headers=theirs)
        assert response.status_code == 404
        response = await http.delete(workflow + "?version=2", headers=mine)
        assert response.status_code == 204
        response = await http.get(workflow, headers=mine)
        assert response.status_code == 404

        async def until(nodes):
            async with asyncio.timeout(15):
                while True:
                    response = await http.get(run, headers=mine)
                    assert response.status_code == 200, response.text
                    state = response.json()
                    if state["active_nodes"] == nodes and state["status"] in ("waiting", "done"):
                        return state
                    assert state["status"] not in ("failed", "cancelled"), state["stop"]
                    await asyncio.sleep(0.1)

        stop = asyncio.Event()
        worker = asyncio.create_task(
            run_triggers(
                await app.state.databases.get(), migrated_database.app, app.state.task_clock, stop
            )
        )
        try:
            state = await until(["decision"])
            approval_url = base + "/v1/approvals/" + state["steps"][0]["approval_id"] + "/approve"
            signal = {"node_id": "gate", "attempt": 1, "name": "release", "payload": {"ok": True}}
            response = await http.post(run + "/signal", json=signal, headers=theirs)
            assert response.status_code == 404
            response = await http.post(run + "/signal", json=signal, headers=mine)
            assert response.status_code == 409
            response = await http.post(approval_url, headers=theirs)
            assert response.status_code == 404
            response = await http.post(approval_url, json={"remember": True}, headers=mine)
            assert response.status_code == 409, response.text
            response = await http.post(approval_url, headers=mine)
            assert response.status_code == 200, response.text
            await until(["gate"])
            signal_url = run + "/signal"
            response = await http.post(signal_url, json=signal, headers=headers(9204))
            replay = await http.post(signal_url, json=signal, headers=headers(9204))
            assert response.status_code == 200 and response.json() == replay.json()
            response = await http.post(signal_url, json=signal, headers=mine)
            assert response.status_code == 409
            final = await until([])
            assert final["workflow_version"] == 1 and final["status"] == "done"
            assert [s["status"] for s in final["steps"]] == ["done"] * 4
            [handle] = captured
            assert "private-run-marker" in handle.task.description and handle.task.untrusted_handoff
            assert handle.run.tainted_by == (f"task:{handle.task.id}",)
            assert str(handle.task.workflow_run_id) == final["id"]
        finally:
            stop.set()
            await asyncio.wait_for(worker, 10)


@pytest.mark.integration
async def test_import_preview_confirmation_and_replay(migrated_database, users, tmp_path):
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, automation=True) as server,
    ):
        base, _ = server
        owner, other = await _login_users(migrated_database, server, http)
        bot = await owner.post(
            "/v1/bots",
            {"template": "research", "slug": "importer", "name": "Import"},
            key=UUID(int=9700),
        )
        url = base + "/v1/workflows"
        preview = url + "/import"
        commit = preview + "/confirm"
        src = {
            "format": "github_actions",
            "bot_id": bot["id"],
            "source": """name: Lab
on: workflow_dispatch
jobs:
  first:
    steps:
      - uses: mantle/task@v1
        with: {title: Trial}
      - run: sleep 2
""",
        }
        unauth = await http.post(preview, json=src)
        assert unauth.status_code == 401
        csrf = await http.post(preview, json=src, headers={"Cookie": owner.cookie})
        assert csrf.status_code == 403

        async def recent(session):
            step = await http.post(
                base + "/v1/auth/step-up",
                json={"password": PASSWORD},
                headers={"Cookie": session.cookie, CSRF_HEADER: session.csrf},
            )
            assert step.status_code == 204
            return {
                "Cookie": "; ".join(
                    h.split(";", 1)[0] for h in step.headers.get_list("set-cookie")
                ),
                CSRF_HEADER: step.headers[CSRF_HEADER],
            }

        mine = await recent(owner)
        theirs = await recent(other)

        async def oversized():
            yield b'{"source":"'
            for _ in range(13):
                yield b"x" * 65536
            yield b'"}'

        for endpoint in (preview, commit):
            too_large = await http.post(
                endpoint, content=oversized(), headers={**mine, "Content-Type": "application/json"}
            )
            assert too_large.status_code == 413, too_large.text[:120]
        slots = server[1].state.workflow_import_slots
        async with slots, slots:
            limited = await http.post(preview, json=src, headers=mine)
            assert limited.status_code == 429
        wrong = await http.post(preview, json=src, headers=theirs)
        assert wrong.status_code == 404
        unsupported = {**src, "source": src["source"].replace("sleep 2", "unsupported SECRET_DATA")}
        bad = await http.post(preview, json=unsupported, headers=mine)
        assert (
            bad.status_code == 200
            and bad.json()["definition"] is None
            and bad.json()["digest"] is None
        )
        assert "SECRET_DATA" not in bad.text and bad.json()["issues"] == [
            {"at": "jobs[1].steps[2]", "code": "unsupported"}
        ]
        result = await http.post(preview, json=src, headers=mine)
        assert result.status_code == 200 and "no-store" in result.headers["Cache-Control"]
        assert result.json()["definition"]["graph"]["nodes"][0]["bot_id"] == bot["id"]
        body = {**src, "digest": result.json()["digest"]}
        headers = {**mine, "Idempotency-Key": str(UUID(int=9701))}
        for value in (unsupported, {**src, "source": src["source"].replace("sleep 2", "sleep 3")}):
            mismatch = await http.post(commit, json={**body, **value}, headers=headers)
            assert mismatch.status_code == 422
        forbidden = await http.post(commit, json=body, headers=theirs)
        assert forbidden.status_code == 404
        before = await http.get(url, headers=mine)
        assert before.json() == []
        created = await http.post(commit, json=body, headers=headers)
        replay = await http.post(commit, json=body, headers=headers)
        assert created.status_code == 201 and replay.json() == created.json()
        stored = await http.get(url + "/" + created.json()["id"], headers=mine)
        assert (
            stored.json()["source"] == "import"
            and stored.json()["graph"] == result.json()["definition"]["graph"]
        )
        after = await http.get(url, headers=mine)
        assert len(after.json()) == 1
