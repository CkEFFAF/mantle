"""Bind a personal task to a shared project over the browser API."""

import asyncio
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient, Response
from pydantic import JsonValue, SecretStr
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
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.scopes_protocol import ScopeChanges
from mantle.substrate.tasks import PostgresTaskStore

_ORIGIN = "https://mantle.example.test"
_PASSWORD = "synthetic cherry sky and sandy fields"
_TASKS = "/v1/tasks"
_TEAM = UUID(int=3380)
_FOREIGN = UUID(int=3381)


def _error(response: Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


@pytest.mark.integration
async def test_shared_project_task_binding(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path
) -> None:
    clock = FakeClock(SystemClock().now())
    now = clock.now()
    events = PostgresEventLog(group_db, clock)
    groups = PostgresGroupStore(group_db, events)
    scopes = PostgresScopeStore(group_db, events)
    bots = PostgresBotStore(group_db, events)
    tasks = PostgresTaskStore(group_db, events)
    await groups.create(TenantContext(OWNER), _TEAM, "Vision lab", now)
    await groups.create(TenantContext(STRANGER), _FOREIGN, "Other lab", now)
    own_group = TenantContext(OWNER, (_TEAM,), (_TEAM,))
    foreign_group = TenantContext(STRANGER, (_FOREIGN,), (_FOREIGN,))
    await groups.set_member(own_group, _TEAM, USERS[EDITOR], "editor", now)
    root = f"group:{_TEAM}"
    project = (await scopes.create(own_group, root, "project", "survey", None, now)).id
    unassigned = (await scopes.create(own_group, root, "project", "archive", None, now)).id
    archived = (await scopes.create(own_group, root, "project", "old-study", None, now)).id
    foreign = (
        await scopes.create(foreign_group, f"group:{_FOREIGN}", "project", "survey", None, now)
    ).id
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, clock)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2"}),
            public_url=_ORIGIN,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.run_bots = False
    transport = ASGITransport(app=app, client=("192.0.2.126", 12345))
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(base_url=_ORIGIN, transport=transport) as editor,
            AsyncClient(base_url=_ORIGIN, transport=transport) as outsider,
            AsyncClient(base_url=_ORIGIN, transport=transport) as anonymous,
            asyncio.timeout(30),
        ):
            auth = PostgresAuthStore(group_db)

            async def login(client: AsyncClient, user_id: UUID) -> dict[str, str]:
                user = await auth.user_by_id(user_id)
                assert user is not None
                digest = await app.state.password_hasher.hash_new(
                    _PASSWORD, username=user.username, email=user.email
                )
                await auth.update_user(user_id, {"password_hash": digest})
                reply = await client.post(
                    "/v1/auth/login", json={"login": user.username, "password": _PASSWORD}
                )
                assert reply.status_code == 200
                return {CSRF_HEADER: reply.json()["csrf_token"]}

            async def make_bot(
                client: AsyncClient, headers: dict[str, str], projects: list[str]
            ) -> str:
                reply = await client.post(
                    "/v1/bots",
                    json={
                        "template": "general",
                        "name": "Survey bot",
                        "slug": "survey-bot",
                        "projects": projects,
                    },
                    headers=headers,
                )
                assert reply.status_code == 201, reply.text
                return reply.json()["id"]

            headers = await login(editor, EDITOR)
            outside_headers = await login(outsider, STRANGER)
            bot_id = await make_bot(editor, headers, [project, archived])
            foreign_bot = await make_bot(outsider, outside_headers, [foreign])
            await scopes.update(own_group, archived, ScopeChanges(status="archived"), now)
            body = {"bot_id": bot_id, "title": "Survey notes", "shared_project_id": project}

            async def reject(overrides: dict[str, JsonValue], status: int, code: str) -> None:
                _error(
                    await editor.post(_TASKS, json={**body, **overrides}, headers=headers),
                    status,
                    code,
                )

            _error(await anonymous.post(_TASKS, json=body), 401, "unauthenticated")
            _error(await editor.post(_TASKS, json=body), 403, "forbidden")
            _error(
                await outsider.post(
                    _TASKS, json={**body, "bot_id": foreign_bot}, headers=outside_headers
                ),
                404,
                "not_found",
            )
            for changes in (
                {"shared_project_id": foreign},
                {"shared_project_id": unassigned},
                {"shared_project_id": archived},
                {"shared_project_id": f"{root}/project:missing"},
                {"bot_id": foreign_bot},
            ):
                await reject(changes, 404, "not_found")
            for invalid in (root, f"user:{EDITOR}/project:survey", f"{project}/task:child"):
                await reject({"shared_project_id": invalid}, 422, "validation_failed")
            for conflicting in (
                {"scope_id": project},
                {"parent_id": str(UUID(int=3382))},
                {"device_job": {"op": "compute.job", "cwd": "/work", "steps": [["true"]]}},
                {"created_by": {"shared_project_id": foreign}},
                {"progress": {"shared_project_id": foreign}},
            ):
                await reject(conflicting, 422, "validation_failed")

            idempotent = {**headers, "Idempotency-Key": str(UUID(int=3383))}
            created = await editor.post(_TASKS, json=body, headers=idempotent)
            assert created.status_code == 201, created.text
            payload = created.json()
            assert payload["scope_id"] is None and payload["parent_id"] is None
            assert not payload["has_device_job"]
            assert "created_by" not in payload and "shared_project_id" not in payload
            task_id = UUID(payload["id"])
            path = f"{_TASKS}/{task_id}"
            retry = await editor.post(_TASKS, json=body, headers=idempotent)
            assert retry.json()["id"] == str(task_id) and retry.headers["Idempotent-Replayed"]
            read = await editor.get(path)
            assert read.status_code == 200 and read.json()["scope_id"] is None
            _error(await outsider.get(path), 404, "not_found")
            editor_ctx = TenantContext(EDITOR)
            saved = await tasks.get(editor_ctx, task_id)
            assert saved is not None and saved.scope_id is None
            assert saved.created_by == {
                "kind": "user",
                "id": str(EDITOR),
                "shared_project_id": project,
            }
            _error(
                await editor.patch(
                    path,
                    json={"version": saved.version, "shared_project_id": foreign},
                    headers=headers,
                ),
                422,
                "validation_failed",
            )
            prose = await editor.post(
                _TASKS,
                json={
                    "bot_id": bot_id,
                    "title": "Unbound notes",
                    "description": f"shared_project_id: {project}",
                },
                headers=headers,
            )
            assert prose.status_code == 201, prose.text
            ordinary = await tasks.get(editor_ctx, UUID(prose.json()["id"]))
            assert ordinary is not None and ordinary.created_by == {
                "kind": "user",
                "id": str(EDITOR),
            }

            stepped = await editor.post(
                "/v1/auth/step-up", json={"password": _PASSWORD}, headers=headers
            )
            assert stepped.status_code == 204
            headers = {CSRF_HEADER: stepped.headers[CSRF_HEADER]}
            issued = await editor.post(
                "/v1/tokens",
                json={
                    "name": "Task writer",
                    "expires_at": (now + timedelta(minutes=10)).isoformat(),
                    "grants": [{"scope_pattern": f"user:{EDITOR}", "ops": ["tasks.write"]}],
                },
                headers=headers,
            )
            assert issued.status_code == 201
            bearer = {"Authorization": "Bearer " + issued.json()["token"]}
            _error(await anonymous.post(_TASKS, json=body, headers=bearer), 401, "unauthenticated")

            original_bot = await bots.get(editor_ctx, UUID(bot_id))
            assert original_bot is not None
            paused = await bots.update(
                editor_ctx, original_bot.id, BotChanges(status="paused"), original_bot.version, now
            )
            await reject({}, 404, "not_found")
            local = await bots.update(
                editor_ctx,
                paused.id,
                BotChanges(status="active", runtime={"kind": "local_agent", "fallback": "wait"}),
                paused.version,
                now,
            )
            await reject({}, 404, "not_found")
            await bots.update(
                editor_ctx, local.id, BotChanges(runtime=original_bot.runtime), local.version, now
            )
            await groups.remove_member(own_group, _TEAM, EDITOR, now)
            await reject({}, 404, "not_found")
            assert (await editor.get(path)).status_code == 200
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([EDITOR, STRANGER],)
            for statement in (
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
            ):
                conn.execute(statement, owners)
