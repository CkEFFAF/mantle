"""Exercise the group routes and group-aware principals over HTTP."""

import asyncio
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import EDITOR, OWNER, STRANGER, USERS
from test_group_store import group_db as group_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.records_protocol import RECORD_SCHEMAS

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_group_http_journey(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path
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
    transport = ASGITransport(app=app, client=("192.0.2.118", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as editor,
        AsyncClient(base_url=origin, transport=transport) as stranger,
        asyncio.timeout(30),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)

        async def login(client: AsyncClient, user_id: UUID) -> dict[str, str]:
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
            return {CSRF_HEADER: reply.json()["csrf_token"]}

        owner_headers = await login(owner, OWNER)
        editor_headers = await login(editor, EDITOR)
        stranger_headers = await login(stranger, STRANGER)

        assert (await owner.post("/v1/groups", json={"name": "Lab"})).status_code == 403
        bad = await owner.post("/v1/groups", json={"name": "  "}, headers=owner_headers)
        assert bad.status_code == 422
        created = await owner.post(
            "/v1/groups",
            json={"name": " Vision lab "},
            headers={**owner_headers, "Idempotency-Key": str(UUID(int=1890))},
        )
        assert created.status_code == 201
        group = created.json()
        assert group["name"] == "Vision lab" and group["role"] == "owner"
        assert group["scope_id"] == f"group:{group['id']}"
        root = f"/v1/groups/{group['id']}"
        assert (await owner.get(root)).json()["id"] == group["id"]
        assert (await stranger.get(root)).status_code == 404
        assert (await stranger.get(root + "/members")).status_code == 404

        member = root + "/members/" + USERS[EDITOR]
        add = await owner.put(member, json={"role": "editor"}, headers=owner_headers)
        assert add.status_code == 401  # Changing membership needs a recent confirmation.
        stepped = await owner.post(
            "/v1/auth/step-up", json={"password": PASSWORD}, headers=owner_headers
        )
        assert stepped.status_code == 204
        owner_headers = {CSRF_HEADER: stepped.headers[CSRF_HEADER]}
        add = await owner.put(member, json={"role": "editor"}, headers=owner_headers)
        assert add.status_code == 200 and add.json() == {
            "user_id": str(EDITOR),
            "role": "editor",
            "changed": True,
        }
        missing = await owner.put(
            root + "/members/nobody_here", json={"role": "viewer"}, headers=owner_headers
        )
        assert missing.status_code == 404

        # The editor sees the group at once from another process' point of view after the
        # short membership cache; this process forgot the entry when the owner changed it.
        assert (await editor.get(root)).json()["role"] == "editor"
        names = [m["username"] for m in (await editor.get(root + "/members")).json()]
        assert names == [USERS[OWNER], USERS[EDITOR]]
        renamed = await editor.patch(root, json={"name": "Mine"}, headers=editor_headers)
        assert renamed.status_code == 404
        last = await owner.delete(f"{root}/members/{OWNER}", headers=owner_headers)
        assert last.status_code == 409 and last.json()["error"]["details"]["reason"] == "last_owner"
        # Group scopes follow the same roles: editors write, strangers see nothing.
        roots = (await editor.get("/v1/scopes")).json()["items"]
        assert group["scope_id"] in [scope["id"] for scope in roots]
        project = await editor.post(
            "/v1/scopes",
            json={"parent": group["scope_id"], "kind": "project", "slug": "survey"},
            headers={**editor_headers, "Idempotency-Key": str(UUID(int=1891))},
        )
        assert project.status_code == 201 and project.json()["owner_id"] == group["id"]
        schemas = await owner.get("/v1/record-schemas")
        assert schemas.status_code == 200 and schemas.json() == {
            name: {"version": 1, "schema": schema} for name, schema in RECORD_SCHEMAS.items()
        }
        project_rows = await owner.post(
            "/v1/records/query",
            json={"scope": project.json()["id"], "types": ["project"]},
            headers=owner_headers,
        )
        assert project_rows.status_code == 200
        (project_record,) = project_rows.json()["items"]
        assert project_record["body"] == {"title": "survey", "status": "active"}
        assert project_record["trust"] == "untrusted"
        project_path = "/v1/scopes/" + project.json()["id"]
        assert (await owner.get(project_path)).status_code == 200
        assert (await stranger.get(project_path)).status_code == 404
        assert (
            await stranger.patch(project_path, json={"title": "Mine"}, headers=stranger_headers)
        ).status_code == 404
        note = await editor.post(
            "/v1/records",
            json={"scope": project.json()["id"], "type": "todo", "body": {"text": "Order GPUs"}},
            headers={**editor_headers, "Idempotency-Key": str(UUID(int=1892))},
        )
        assert note.status_code == 201 and note.json()["title"] == "Order GPUs"
        record_path = "/v1/records/" + note.json()["id"]
        found = await owner.post(
            "/v1/records/query",
            json={
                "scope": group["scope_id"],
                "descendants": True,
                "where": [{"path": ["done"], "op": "eq", "value": False}],
            },
            headers=owner_headers,
        )
        assert [r["id"] for r in found.json()["items"]] == [note.json()["id"]]
        stale = await owner.patch(
            record_path,
            json={"body": {"text": "Order 2 GPUs"}, "version": 2},
            headers=owner_headers,
        )
        assert stale.status_code == 409 and stale.json()["error"]["details"]["current_version"] == 1
        granted = await owner.post(
            "/v1/tokens",
            json={
                "name": "Project task writer",
                "expires_at": (SystemClock().now() + timedelta(minutes=10)).isoformat(),
                "grants": [
                    {
                        "scope_pattern": project.json()["id"],
                        "ops": ["records.write:todo", "scopes.write"],
                    }
                ],
            },
            headers=owner_headers,
        )
        assert granted.status_code == 201
        token_headers = {"Authorization": "Bearer " + granted.json()["token"]}
        written_by_token = await owner.patch(
            record_path,
            json={"body": {"text": "Order 2 GPUs"}, "version": 1},
            headers=token_headers,
        )
        assert written_by_token.status_code == 200
        assert written_by_token.json()["trust"] == "untrusted"
        assert written_by_token.json()["provenance"] == {
            "kind": "agent",
            "ref": f"token:{granted.json()['id']}",
        }
        reference = await owner.post(
            "/v1/refs",
            json={"scope": project.json()["id"], "kind": "url", "target": "https://example.test/"},
            headers={**token_headers, "Idempotency-Key": str(UUID(int=1894))},
        )
        assert reference.status_code == 201
        (event,) = await PostgresEventLog(db, SystemClock()).list(
            TenantContext(OWNER, (UUID(group["id"]),)),
            scope_id=project.json()["id"],
            types={"ref.created"},
        )
        assert event.actor.via == "pat"
        assert (event.trust, event.provenance) == (
            "untrusted",
            written_by_token.json()["provenance"],
        )
        peer_edit = await owner.patch(
            project_path, json={"title": "Survey outline"}, headers=owner_headers
        )
        assert peer_edit.status_code == 200
        project_history = await editor.get(f"/v1/records/{project_record['id']}/history")
        assert project_history.status_code == 200
        latest, original = project_history.json()
        assert (latest["trust"], original["trust"]) == ("untrusted", "trusted")
        assert (await stranger.get(record_path)).status_code == 404
        bad = await editor.post(
            "/v1/records",
            json={"scope": project.json()["id"], "type": "todo", "body": {"text": 3}},
            headers=editor_headers,
        )
        assert bad.status_code == 422
        children = await owner.get("/v1/scopes", params={"parent": group["scope_id"]})
        assert [scope["id"] for scope in children.json()["items"]] == [project.json()["id"]]
        left = await editor.delete(f"{root}/members/{EDITOR}", headers=editor_headers)
        assert left.status_code == 200
        assert (await editor.get(root)).status_code == 404
        assert (await editor.get("/v1/groups")).json() == {"items": []}
        assert (await editor.get(project_path)).status_code == 404
        assert (
            await stranger.post("/v1/groups", json={"name": "Own"}, headers=stranger_headers)
        ).status_code == 201
