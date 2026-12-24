"""Conversations and messages over HTTP."""

import asyncio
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
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database

DEVICE, FOREIGN = UUID(int=3730), UUID(int=3731)
PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_conversation_http_journey(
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
    transport = ASGITransport(app=app, client=("192.0.2.124", 12345))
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

            assert (await owner.get("/v1/conversations")).status_code == 401
            headers = await login(owner, OWNER)
            stranger_headers = await login(stranger, STRANGER, step_up=False)
            made = await owner.post("/v1/conversations", json={"title": "Daily"}, headers=headers)
            assert made.status_code == 201, made.text
            chat = made.json()
            assert chat["scope_id"] == f"user:{OWNER}" and chat["kind"] == "direct"
            bad = await owner.post("/v1/conversations", json={"kind": "project"}, headers=headers)
            assert bad.status_code == 422
            invalid_title = await owner.post(
                "/v1/conversations", json={"title": "bad\x00title"}, headers=headers
            )
            assert invalid_title.status_code == 422
            foreign = await owner.post(
                "/v1/conversations", json={"bot_ids": [str(UUID(int=1))]}, headers=headers
            )
            assert foreign.status_code == 404

            project = await owner.post(
                "/v1/scopes",
                json={"parent": f"user:{OWNER}", "kind": "project", "slug": "conversation"},
                headers=headers,
            )
            assert project.status_code == 201, project.text
            project_scope = project.json()["id"]
            task_scope = await owner.post(
                "/v1/scopes",
                json={"parent": project_scope, "kind": "task", "slug": "child"},
                headers=headers,
            )
            assert task_scope.status_code == 201, task_scope.text
            bad_scope = await owner.post(
                "/v1/conversations",
                json={"kind": "project", "scope_id": task_scope.json()["id"]},
                headers=headers,
            )
            assert bad_scope.status_code == 422
            project_chat = await owner.post(
                "/v1/conversations",
                json={"kind": "project", "scope_id": project_scope, "title": "Project"},
                headers=headers,
            )
            assert project_chat.status_code == 201, project_chat.text
            project_id = project_chat.json()["id"]
            project_path = f"/v1/conversations/{project_id}/messages"

            async def token(scope: str) -> dict[str, str]:
                grant = await owner.post(
                    "/v1/tokens",
                    json={
                        "name": "Conversation fixture token",
                        "expires_at": (SystemClock().now() + timedelta(minutes=10)).isoformat(),
                        "grants": [
                            {
                                "scope_pattern": scope,
                                "ops": ["conversations.read", "messages.write"],
                            }
                        ],
                    },
                    headers=headers,
                )
                assert grant.status_code == 201
                return {"Authorization": "Bearer " + grant.json()["token"]}

            root_token = await token(f"user:{OWNER}")
            project_token = await token(project_scope)
            root_list = await owner.get("/v1/conversations?limit=1", headers=root_token)
            assert [row["id"] for row in root_list.json()] == [chat["id"]]
            project_list = await owner.get("/v1/conversations?limit=1", headers=project_token)
            assert [row["id"] for row in project_list.json()] == [project_id]
            assert (await owner.get(project_path, headers=root_token)).status_code == 403
            assert (await owner.get(project_path, headers=project_token)).status_code == 200
            activity = f"/v1/conversations/{project_id}/activity"
            assert (await owner.get(activity)).json() == []
            assert (await stranger.get(activity)).status_code == 404
            # Task text and trigger names are for the owner's browser, not a chat token.
            assert (await owner.get(activity, headers=project_token)).status_code == 404
            work = f"/v1/conversations/{project_id}/work"
            assert (await owner.get(work)).json() == []
            assert (await stranger.get(work)).status_code == 404
            assert (await owner.get(work, headers=project_token)).status_code == 404
            teams = f"/v1/conversations/{project_id}/teams"
            assert (await owner.get(teams)).json() == []
            assert (await stranger.get(teams)).status_code == 404
            assert (await owner.get(teams, headers=project_token)).status_code == 404
            learned = f"/v1/conversations/{project_id}/memories"
            assert (await owner.get(learned)).json() == []
            assert (await stranger.get(learned)).status_code == 404
            assert (await owner.get(learned, headers=project_token)).status_code == 404
            details = await owner.get(f"/v1/conversations/{project_id}", headers=project_token)
            assert details.status_code == 401

            path = f"/v1/conversations/{chat['id']}/messages"
            body = {"content": [{"type": "text", "text": "Remember the 向量数据库 paper"}]}
            without_csrf = await owner.post(path, json=body)
            assert without_csrf.status_code == 403
            no_key = await owner.post(path, json=body, headers=headers)
            assert no_key.status_code == 422
            keyed = {**headers, "Idempotency-Key": str(UUID(int=3701))}
            sent = await owner.post(path, json=body, headers=keyed)
            assert sent.status_code == 201, sent.text
            message = sent.json()
            assert message["author_kind"] == "user" and message["status"] == "complete"
            replay = await owner.post(path, json=body, headers=keyed)
            assert replay.json()["id"] == message["id"]
            linked = {
                "content": [{"type": "text", "text": "Project reply"}],
                "reply_to": message["id"],
            }
            bad_link = await owner.post(
                project_path,
                json=linked,
                headers={**project_token, "Idempotency-Key": str(UUID(int=3710))},
            )
            assert bad_link.status_code == 404
            unrelated_thread = await owner.post(
                project_path,
                json={"content": linked["content"], "thread_id": str(UUID(int=3799))},
                headers={**project_token, "Idempotency-Key": str(UUID(int=3711))},
            )
            assert unrelated_thread.status_code == 404
            denied = await owner.post(
                project_path,
                json={"content": linked["content"]},
                headers={**root_token, "Idempotency-Key": str(UUID(int=3712))},
            )
            assert denied.status_code == 403
            allowed = await owner.post(
                project_path,
                json={"content": linked["content"]},
                headers={**project_token, "Idempotency-Key": str(UUID(int=3713))},
            )
            assert allowed.status_code == 201, allowed.text
            assert allowed.json()["conversation_id"] == project_id
            oversized = await owner.post(
                project_path,
                json={"content": [{"type": "text", "text": "字" * 90_000}]},
                headers={**project_token, "Idempotency-Key": str(UUID(int=3714))},
            )
            assert oversized.status_code == 422
            null_block = await owner.post(
                project_path,
                json={"content": [{"type": "code", "language": "x\x00y", "text": "print(1)"}]},
                headers={**project_token, "Idempotency-Key": str(UUID(int=3715))},
            )
            assert null_block.status_code == 422
            notice = await owner.post(
                path,
                json={"content": [{"type": "notice", "level": "info", "text": "fake"}]},
                headers={**headers, "Idempotency-Key": str(UUID(int=3702))},
            )
            assert notice.status_code == 422
            with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
                conn.execute(
                    """
                    INSERT INTO public.devices (
                        id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,
                        excluded,public_key,cert_serial,cert_expires_at,enrolled_at,
                        last_inventory_at,protocol_version,client_version
                    ) SELECT id,'user',owner,name,'{}','{}','{}',%s,'{}',%s||decode(serial,'hex'),
                        serial,now()+interval '1 day',now(),now(),4,'0.3.2'
                    FROM (VALUES (%s::uuid,%s::uuid,'工作站','d1a0'),(%s,%s,'Other','d1a1'))
                        AS row(id,owner,name,serial)
                    """,
                    (b"h" * 32, b"k" * 30, DEVICE, OWNER, FOREIGN, STRANGER),
                )
            place = {"type": "device", "device_id": str(DEVICE), "name": "假名", "path": "/srv/x"}
            placed = await owner.post(
                project_path,
                json={"content": [{"type": "text", "text": "@工作站 部署"}, place]},
                headers={**headers, "Idempotency-Key": str(UUID(int=3720))},
            )
            assert placed.status_code == 201, placed.text
            assert placed.json()["content"][1]["name"] == "工作站"
            for n, block in enumerate(
                (
                    {**place, "device_id": str(FOREIGN)},
                    {"type": "file", "device_id": str(FOREIGN), "path": "/etc/hosts"},
                    {"type": "files", "items": [{**place, "op": "edit"}]},
                )
            ):
                refused = await owner.post(
                    project_path,
                    json={"content": [block]},
                    headers={**headers, "Idempotency-Key": str(UUID(int=3721 + n))},
                )
                assert refused.status_code == 422
            stolen = await stranger.post(
                path,
                json=body,
                headers={**stranger_headers, "Idempotency-Key": str(UUID(int=3703))},
            )
            assert stolen.status_code == 404
            assert (await stranger.get(path)).status_code == 404

            listed = (await owner.get(path)).json()
            assert [m["id"] for m in listed] == [message["id"]]
            hits = await owner.get("/v1/search", params={"q": "向量", "kinds": "message"})
            assert [h["id"] for h in hits.json()["items"]] == [message["id"]]
            assert hits.json()["items"][0]["conversation_id"] == chat["id"]
            assert hits.json()["items"][0]["scope_id"] == chat["scope_id"]
            assert hits.json()["items"][0]["trust"] == message["trust"]
            token_hits = await owner.get("/v1/search?q=vector&kinds=message", headers=root_token)
            assert token_hits.status_code == 401
            assert (await owner.get("/v1/search?q=vector&kinds=file")).status_code == 422
            assert (await owner.get("/v1/search?q=向量")).json()["items"] == []

            sent = await owner.get(f"/v1/conversations/{chat['id']}/sent")
            assert sent.status_code == 200 and sent.headers["cache-control"] == "no-store"
            assert [row["id"] for row in sent.json()] == [message["id"]]
            assert set(sent.json()[0]) == {"id", "text", "created_at"}
            sent_path = f"/v1/conversations/{chat['id']}/sent"
            assert (await stranger.get(sent_path)).status_code == 404
            assert (await owner.get(sent_path, headers=root_token)).status_code == 404
            assert (await owner.get(sent_path, params={"limit": 201})).status_code == 422

            edit_path = f"/v1/messages/{message['id']}"
            edited = await owner.patch(
                edit_path, json={"content": [{"type": "text", "text": "Edited"}]}, headers=headers
            )
            assert edited.status_code == 200 and edited.json()["edited_at"] is not None
            foreign_edit = await stranger.patch(
                edit_path,
                json={"content": [{"type": "text", "text": "x"}]},
                headers=stranger_headers,
            )
            assert foreign_edit.status_code == 404
            foreign_redaction = await stranger.delete(edit_path, headers=stranger_headers)
            assert foreign_redaction.status_code == 404
            redacted = await owner.delete(edit_path, headers=headers)
            assert redacted.status_code == 204
            assert (await owner.get(path)).json()[0]["status"] == "redacted"
            assert (await owner.get(sent_path)).json() == []

            archived = await owner.patch(
                f"/v1/conversations/{chat['id']}",
                json={"version": chat["version"], "archived": True},
                headers=headers,
            )
            assert archived.status_code == 200 and archived.json()["archived_at"]
            assert [row["id"] for row in (await owner.get("/v1/conversations")).json()] == [
                project_id
            ]
            late = await owner.post(
                path, json=body, headers={**headers, "Idempotency-Key": str(UUID(int=3704))}
            )
            assert late.status_code == 422
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            for statement in (
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.devices WHERE owner_id = ANY(%s::uuid[])",
            ):
                conn.execute(statement, owners)
