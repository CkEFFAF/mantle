"""Daily collections over HTTP: auth, CSRF, step-up for private values, cross-account (D-03)."""

import asyncio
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

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_daily_collections_http(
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

            assert (await owner.get("/v1/daily/collections")).status_code == 401
            plain = await login(owner, OWNER, step_up=False)
            theirs = await login(stranger, STRANGER, step_up=False)
            templates = (await owner.get("/v1/daily/collection-templates")).json()
            assert len(templates) == 12
            assert (
                await owner.post(
                    "/v1/daily/collections/from-template", json={"template_key": "ids"}
                )
            ).status_code == 403  # no CSRF header
            made = await owner.post(
                "/v1/daily/collections/from-template", json={"template_key": "ids"}, headers=plain
            )
            assert made.status_code == 201, made.text
            ids = made.json()
            assert ids["key"] == "ids" and ids["readers"]["mode"] == "none"
            rows_path = f"/v1/daily/collections/{ids['id']}/rows"
            bad = await owner.post(
                rows_path, json={"values": {"kind": "护照", "expires": "明年"}}, headers=plain
            )
            assert bad.status_code == 422
            row = await owner.post(
                rows_path,
                json={"values": {"kind": "护照", "number": "E12345678", "expires": "2027-02-14"}},
                headers=plain,
            )
            assert row.status_code == 201, row.text
            row_id = row.json()["id"]
            listed = await owner.get(rows_path)
            assert listed.status_code == 200 and "E12345678" not in listed.text
            assert listed.json()[0]["private"] == ["number"]
            # Another account sees nothing of it.
            assert (await stranger.get(f"/v1/daily/collections/{ids['id']}")).status_code == 404
            assert (await stranger.get(rows_path)).status_code == 404
            assert (
                await stranger.post(f"/v1/daily/rows/{row_id}/reveal", headers=theirs)
            ).status_code == 404
            assert (await stranger.get("/v1/daily/collections")).json() == []
            # Revealing needs a recent password check.
            refused = await owner.post(f"/v1/daily/rows/{row_id}/reveal", headers=plain)
            assert refused.status_code == 401 and "E12345678" not in refused.text
            assert refused.json()["error"]["code"] == "step_up_required"
            stepped = await login(owner, OWNER, step_up=True)
            opened = await owner.post(f"/v1/daily/rows/{row_id}/reveal", headers=stepped)
            assert opened.status_code == 200 and opened.json() == {
                "values": {"number": "E12345678"}
            }
            assert opened.headers["cache-control"] == "no-store"
            # Edit, history, fields, archive.
            edited = await owner.patch(
                f"/v1/daily/rows/{row_id}",
                json={"version": 1, "values": {"kind": "护照（换发）", "expires": "2036-02-14"}},
                headers=stepped,
            )
            assert edited.status_code == 200 and edited.json()["private"] == ["number"]
            stale = await owner.patch(
                f"/v1/daily/rows/{row_id}", json={"version": 1, "values": {}}, headers=stepped
            )
            assert stale.status_code == 409
            history = (await owner.get(f"/v1/daily/rows/{row_id}/history")).json()
            assert [h["version"] for h in history] == [2, 1] and "E12345678" not in str(history)
            fields = [f for f in ids["fields"] if f["key"] != "number"]
            refiled = await owner.put(
                f"/v1/daily/collections/{ids['id']}/fields",
                json={"version": ids["version"], "fields": fields},
                headers=stepped,
            )
            assert refiled.status_code == 200
            assert (await owner.get(rows_path)).json()[0]["private"] == []
            shared = await owner.patch(
                f"/v1/daily/collections/{ids['id']}",
                json={"version": refiled.json()["version"], "readers": {"mode": "all_bots"}},
                headers=stepped,
            )
            assert shared.status_code == 200 and shared.json()["readers"]["mode"] == "all_bots"
            assert (
                await stranger.delete(f"/v1/daily/rows/{row_id}", headers=theirs)
            ).status_code == 404
            assert (
                await owner.delete(f"/v1/daily/rows/{row_id}", headers=stepped)
            ).status_code == 204
            gone = await owner.delete(
                f"/v1/daily/collections/{ids['id']}?version={shared.json()['version']}",
                headers=stepped,
            )
            assert gone.status_code == 204
            assert (await owner.get("/v1/daily/collections")).json() == []
            # Documents: a task for the archivist in the daily group chat, built from confirmed,
            # non-private rows only.
            spaces = (await owner.post("/v1/workspaces/bootstrap", headers=stepped)).json()
            daily = next(w for w in spaces if w["key"] == "daily")
            bots = (await owner.get("/v1/bots")).json()
            archivist = next(
                b for b in bots if b["id"] in daily["bot_ids"] and b["name"] == "档案员"
            )
            profile = (
                await owner.post(
                    "/v1/daily/collections/from-template",
                    json={"template_key": "contacts"},
                    headers=stepped,
                )
            ).json()
            job = {
                "template": "节日问候清单",
                "collection_ids": [profile["id"]],
                "bot_id": archivist["id"],
                "conversation_id": daily["group_id"],
            }
            empty = await owner.post("/v1/daily/doc-jobs", json=job, headers=stepped)
            assert empty.status_code == 422
            await owner.post(
                f"/v1/daily/collections/{profile['id']}/rows",
                json={"values": {"name": "王老师", "relation": "导师", "phone": "13912345678"}},
                headers=stepped,
            )
            assert (
                await stranger.post("/v1/daily/doc-jobs", json=job, headers=theirs)
            ).status_code == 404
            wrong_bot = {**job, "bot_id": str(UUID(int=7))}
            assert (
                await owner.post("/v1/daily/doc-jobs", json=wrong_bot, headers=stepped)
            ).status_code == 404
            made_job = await owner.post("/v1/daily/doc-jobs", json=job, headers=stepped)
            assert made_job.status_code == 201, made_job.text
            assert made_job.json()["used_rows"] == 1
            task = (await owner.get(f"/v1/tasks/{made_job.json()['task_id']}")).json()
            assert task["title"] == "生成文档：节日问候清单"
            assert "王老师" in task["description"] and "13912345678" not in task["description"]
            assert (
                await stranger.get(f"/v1/tasks/{made_job.json()['task_id']}")
            ).status_code == 404
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            for sql in (
                "DELETE FROM public.daily_collections WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])"
                " AND kind IN ('agent', 'project', 'domain')",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
            ):
                conn.execute(sql, owners)
