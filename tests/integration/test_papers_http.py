"""Papers through the browser gateway with two local tenants (m33)."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db
from test_learning_http import PASSWORD
from test_papers_store import ME, NOW, parsed

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.papers import PostgresPaperStore
from mantle.substrate.scopes import PostgresScopeStore


@pytest.fixture
def clean(migrated_database: DatabaseUrls, group_db: Database) -> Iterator[None]:
    yield
    owners = ([OWNER, STRANGER],)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for sql in (
            "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.runs WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.tasks WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.paper_settings WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.papers WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) AND kind = 'agent'",
            "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) AND kind = 'project'",
            "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) AND kind = 'domain'",
        ):
            conn.execute(sql, owners)


@pytest.mark.integration
async def test_papers_over_http(
    migrated_database: DatabaseUrls,
    group_db: Database,
    clean: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    origin = "https://mantle.example.test"
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, SystemClock())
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
    transport = ASGITransport(app=app, client=("192.0.2.170", 12345))
    auth = PostgresAuthStore(group_db)
    log = PostgresEventLog(group_db, SystemClock())
    store = PostgresPaperStore(group_db, log)
    bot_id = uuid4()

    async def login(client: AsyncClient, user_id: UUID) -> dict[str, str]:
        user = await auth.user_by_id(user_id)
        assert user is not None
        digest = await app.state.password_hasher.hash_new(
            PASSWORD, username=user.username, email=user.email
        )
        await auth.update_user(user.id, {"password_hash": digest})
        result = await client.post(
            "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
        )
        assert result.status_code == 200
        return {CSRF_HEADER: result.json()["csrf_token"]}

    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as stranger,
        asyncio.timeout(60),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        db.action_keys = app.state.secrets.data_key  # Otherwise given only with m4 or m5.
        link = {"link": "https://arxiv.org/abs/2004.03967"}
        formula = "/v1/papers/formula-key"
        assert (await owner.get(formula)).status_code == 401
        assert (await owner.put(formula, json={"key": None})).status_code == 401
        assert (await owner.post("/v1/papers/services/formulas/test")).status_code == 401
        assert (await owner.get("/v1/papers")).status_code == 401
        assert (await owner.post("/v1/papers", json=link)).status_code == 401
        mine, theirs = await login(owner, OWNER), await login(stranger, STRANGER)
        assert (await owner.post("/v1/papers", json=link)).status_code == 403
        for bad in ({}, {"link": "nope"}, {"entry_id": str(uuid4())}, {**link, "x": 1}):
            assert (await owner.post("/v1/papers", json=bad, headers=mine)).status_code == 422
        key = "synthetic-formula-key-0001"
        assert (await owner.put(formula, json={"key": key})).status_code == 403
        for wrong in ({}, {"key": "short"}, {"key": key + " x"}, {"key": key, "x": 1}):
            reply = await owner.put(formula, json=wrong, headers=mine)
            assert reply.status_code == 422 and key not in reply.text
        saved = await owner.put(formula, json={"key": f" {key} "}, headers=mine)
        assert saved.json() == {"configured": True}
        assert (await owner.get(formula)).json() == {"configured": True}
        assert (await stranger.get(formula)).json() == {"configured": False}
        assert (await stranger.put(formula, json={"key": None}, headers=theirs)).status_code == 200
        assert (await owner.get(formula)).json() == {"configured": True}
        assert (await owner.put(formula, json={"key": None}, headers=mine)).json() == {
            "configured": False
        }
        check = "/v1/papers/services/formulas/test"
        assert (await owner.post(check)).status_code == 403
        assert (await owner.post(check, headers=mine)).json() == {"status": "unset"}
        assert (await owner.post(check.replace("formulas", "x"), headers=mine)).status_code == 422
        await owner.put(formula, json={"key": key}, headers=mine)
        tried: list[str | None] = []

        async def formulas(used: str | None, recognize: object) -> str:
            tried.append(used)
            return "invalid"

        async def arxiv() -> str:
            return "ok"

        monkeypatch.setattr("mantle.gateway.routes.papers.check_formulas", formulas)
        monkeypatch.setattr("mantle.gateway.routes.papers.check_arxiv", arxiv)
        answer = await owner.post(check, headers=mine)
        assert answer.json() == {"status": "invalid"} and key not in answer.text
        await stranger.post(check, headers=theirs)
        assert tried == [key, None]
        reached = await owner.post("/v1/papers/services/arxiv/test", headers=mine)
        assert reached.json() == {"status": "ok"}
        await owner.put(formula, json={"key": None}, headers=mine)
        made = await owner.post("/v1/papers", json=link, headers=mine)
        assert made.status_code == 201 and made.json()["paper"]["parse_status"] == "pending"
        again = await owner.post("/v1/papers", json=link, headers=mine)
        assert again.status_code == 200 and not again.json()["created"]
        paper = UUID(made.json()["paper"]["id"])
        base = f"/v1/papers/{paper}"
        picture = uuid4()
        ready = parsed("Attention helps a lot.", "More", media=picture)
        await store.finish(ME, paper, ready, NOW, attempts=())

        for path in ("", "/blocks", "/marks", f"/media/{picture}"):
            assert (await stranger.get(base + path)).status_code == 404
        assert (await stranger.get("/v1/papers")).json() == []
        detail = await owner.get(base)
        assert detail.headers["cache-control"] == "no-store"
        assert detail.json()["headings"][0]["text"] == "Introduction"
        page = (await owner.get(f"{base}/blocks?limit=2")).json()
        assert len(page["items"]) == 2 and page["next"] == 2
        shown = await owner.get(f"{base}/media/{picture}")
        assert shown.status_code == 200 and "no-cache" in shown.headers["cache-control"]
        tag = {"if-none-match": shown.headers["etag"]}
        assert (await owner.get(f"{base}/media/{picture}", headers=tag)).status_code == 304
        assert (await stranger.get(f"{base}/media/{picture}", headers=tag)).status_code == 404

        note = {"anchor": "s-1-p1", "kind": "comment", "start": 0, "end": 9, "quote": "Attention"}
        assert (await owner.post(f"{base}/marks", json=note, headers=mine)).status_code == 422
        note["body"] = "why?"
        wrong = {**note, "quote": "Invention"}
        assert (await owner.post(f"{base}/marks", json=wrong, headers=mine)).status_code == 422
        assert (await stranger.post(f"{base}/marks", json=note, headers=theirs)).status_code == 404
        mark = (await owner.post(f"{base}/marks", json=note, headers=mine)).json()
        url = f"{base}/marks/{mark['id']}"
        edit = {"version": mark["version"], "body": "because"}
        assert (await stranger.patch(url, json=edit, headers=theirs)).status_code == 404
        assert (await owner.patch(url, json=edit, headers=mine)).json()["body"] == "because"
        stale = await owner.patch(url, json=edit, headers=mine)
        assert stale.status_code == 409 and stale.json()["error"]["details"]["current_version"] == 2
        replied = await owner.post(f"{url}/replies", json={"body": "ok"}, headers=mine)
        assert replied.status_code == 201 and len(replied.json()["replies"]) == 1
        notes = (await owner.get("/v1/papers/notes")).json()
        assert (
            notes[0]["section_no"] == "1" and (await stranger.get("/v1/papers/notes")).json() == []
        )
        assert (await owner.get("/v1/papers/search?q=attention")).json()[0]["anchor"] == "s-1-p1"

        state = {"last_anchor": "s-1-p1", "progress": 0.5}
        assert (
            await owner.put(f"{base}/reading-state", json=state, headers=mine)
        ).status_code == 204
        row = (await owner.get("/v1/papers")).json()[0]
        assert row["progress"] == 0.5 and row["comments"] == 1
        version = row["version"]
        done = {"version": version, "reading_status": "read"}
        assert (await owner.patch(base, json=done, headers=mine)).json()["reading_status"] == "read"
        assert (await owner.patch(base, json=done, headers=mine)).status_code == 409

        question = {"bot_id": str(bot_id), "anchor": "s-1-p1", "question": "什么意思？"}
        assert (await owner.post(f"{base}/ask", json=question, headers=mine)).status_code == 404
        hub = f"user:{OWNER}/domain:research/project:hub"
        await PostgresScopeStore(group_db, log).roots(ME, NOW)
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for scope, kind, parent in (
                (f"user:{OWNER}/domain:research", "domain", f"user:{OWNER}"),
                (hub, "project", f"user:{OWNER}/domain:research"),
            ):
                conn.execute(
                    "INSERT INTO public.scopes (id, kind, owner_kind, owner_id, parent_id, title)"
                    " VALUES (%s, %s, 'user', %s, %s, '') ON CONFLICT DO NOTHING",
                    (scope, kind, OWNER, parent),
                )
        await PostgresBotStore(group_db, log).create(
            ME,
            BotDraft(bot_id, "reviewer", "审稿", "#000000", sample_template(), projects=(hub,)),
            NOW,
        )
        asked = await owner.post(f"{base}/ask", json=question, headers=mine)
        assert asked.status_code == 200 and asked.json()["bot_id"] == str(bot_id)
        assert (
            await stranger.post(f"{base}/ask", json=question, headers=theirs)
        ).status_code == 404
        given = {"bot_id": str(bot_id), "task": "keys"}
        begun = await owner.post(f"{base}/delegate", json=given, headers=mine)
        assert begun.status_code == 202 and begun.json()["assist"]["keys"]["status"] == "running"
        assert (await owner.post(f"{base}/delegate", json=given, headers=mine)).status_code == 409
        assert (
            await stranger.post(f"{base}/delegate", json=given, headers=theirs)
        ).status_code == 404

        assert (await stranger.delete(url, headers=theirs)).status_code == 404
        assert (await owner.delete(url, headers=mine)).status_code == 204
        assert (await owner.post(f"{base}/reparse", headers=mine)).status_code == 202
        assert (await owner.post(f"{base}/reparse", headers=mine)).status_code == 409
        assert (await stranger.delete(base, headers=theirs)).status_code == 404
        assert (await owner.delete(base, headers=mine)).status_code == 204
        assert (await owner.get(base)).status_code == 404
