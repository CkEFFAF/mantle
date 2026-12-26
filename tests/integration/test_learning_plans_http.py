"""Asking for, reading and applying a learning plan through the browser gateway (0020)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db
from test_learning_http import PASSWORD

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.learning_duties import LearningDuties
from mantle.learning.duties import PLAN
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_content_protocol import Book
from mantle.substrate.learning_protocol import Space

ME = TenantContext(OWNER)
NOW = SystemClock().now()
BASE = "/v1/learning/plans"


@dataclass
class Web:
    app: FastAPI
    db: Database
    owner: AsyncClient
    stranger: AsyncClient
    mine: dict[str, str]
    theirs: dict[str, str]
    space: UUID
    bot: UUID
    writer: UUID


@pytest.fixture
async def web(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path
) -> AsyncIterator[Web]:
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
    # These tests claim plans explicitly or step the workshop worker with a fake clock.
    # A second worker in the HTTP lifespan would race them for the same queued duties.
    app.state.run_bots = False
    space, bot, writer = uuid4(), uuid4(), uuid4()
    await PostgresLearningStore(group_db).save_space(ME, Space(space, "数据库", "work"), NOW)
    bots = PostgresBotStore(group_db, PostgresEventLog(group_db, FakeClock(NOW)))
    for key, slug in ((bot, "planner"), (writer, "plan-writer")):
        await bots.create(ME, BotDraft(key, slug, slug, "#4f46e5", sample_template()), NOW)
    auth = PostgresAuthStore(group_db)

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

    transport = ASGITransport(app=app, client=("192.0.2.171", 12345))
    try:
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(app.router.lifespan_context(app))
            owner = await stack.enter_async_context(
                AsyncClient(base_url=origin, transport=transport)
            )
            stranger = await stack.enter_async_context(
                AsyncClient(base_url=origin, transport=transport)
            )
            async with asyncio.timeout(30):
                while await app.state.databases.get() is None:
                    await asyncio.sleep(0.01)
            assert (await owner.get(f"{BASE}?space_id={space}")).status_code == 401
            assert (await owner.post(BASE, json={})).status_code == 401
            mine, theirs = await login(owner, OWNER), await login(stranger, STRANGER)
            yield Web(app, group_db, owner, stranger, mine, theirs, space, bot, writer)
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for query in (
                "DELETE FROM admin.jobs WHERE owner_id=%s",
                "DELETE FROM public.tasks WHERE owner_id=%s",
                "DELETE FROM public.memory_items WHERE owner_id=%s",
                "DELETE FROM public.learn_spaces WHERE owner_id=%s",
                "DELETE FROM public.learn_sources WHERE owner_id=%s",
                "DELETE FROM public.learn_links WHERE owner_id=%s",
                "DELETE FROM public.learn_nodes WHERE owner_id=%s",
                "DELETE FROM public.bots WHERE owner_id=%s",
            ):
                conn.execute(query, (OWNER,))


def _body(web: Web, /, **extra: object) -> dict[str, object]:
    return {
        "space_id": str(web.space),
        "bot_id": str(web.bot),
        "topic": "WAL 为什么快",
        "goal": "work",
        "depth": "quick",
        **extra,
    }


def _plan(space: UUID) -> JsonObject:
    return {
        "space_id": str(space),
        "title": "WAL 为什么快",
        "summary": "",
        "sources": [],
        "nodes": [
            {"label": name, "sense": "", "gist": "", "aliases": []} for name in ("WAL", "检查点")
        ],
        "links": [],
        "chapters": [
            {
                "title": title,
                "trunk": trunk,
                "parts": [{"kind": "part", "heading": "组成", "labels": ["检查点"]}],
                "missing": [],
                "sources": [],
            }
            for title, trunk in (("先写日志", "WAL"), ("检查点", "检查点"))
        ],
    }


async def _finish(web: Web, key: str) -> None:
    duties, now, lease = PostgresDutyStore(web.db), SystemClock().now(), uuid4()
    await duties.claim(ME, UUID(key), lease, now)
    await duties.finish(ME, UUID(key), lease, "done", _plan(web.space), now)


@pytest.mark.integration
async def test_a_plan_is_asked_for_read_and_applied_once(web: Web) -> None:
    owner, stranger, mine, theirs = web.owner, web.stranger, web.mine, web.theirs
    assert (await owner.post(BASE, json=_body(web))).status_code == 403
    for bad in ({"topic": " "}, {"depth": "endless"}, {"web": True}, {"instruction": "x" * 501}):
        assert (await owner.post(BASE, json=_body(web, **bad), headers=mine)).status_code == 422
    for missing in ({"space_id": str(uuid4())}, {"bot_id": str(uuid4())}):
        reply = await owner.post(BASE, json=_body(web, **missing), headers=mine)
        assert reply.status_code == 404
    assert (await stranger.post(BASE, json=_body(web), headers=theirs)).status_code == 404
    assert (await owner.get(f"{BASE}?space_id={web.space}")).json() is None

    asked = await owner.post(BASE, json=_body(web), headers=mine)
    assert asked.status_code == 201
    plan = asked.json()
    assert (plan["status"], plan["web"], plan["plan"]) == ("queued", False, None)
    duties = PostgresDutyStore(web.db)
    assert (await duties.assignments(ME))[PLAN] == web.bot
    path = f"{BASE}/{plan['id']}"
    assert (await owner.get(f"{BASE}?space_id={web.space}")).json()["id"] == plan["id"]
    assert (await stranger.get(f"{BASE}?space_id={web.space}")).json() is None
    assert (await stranger.get(path)).status_code == 404
    assert (await owner.post(f"{path}/apply", json={}, headers=mine)).status_code == 409

    await _finish(web, plan["id"])
    read = await owner.get(path)
    assert read.headers["Cache-Control"] == "no-store"
    assert read.json()["plan"]["title"] == "WAL 为什么快" and read.json()["decision"] is None
    assert (await owner.post(f"{path}/apply", json={})).status_code == 403
    assert (await stranger.post(f"{path}/apply", json={}, headers=theirs)).status_code == 404
    everything = {"drop_chapters": [0, 1]}
    assert (await owner.post(f"{path}/apply", json=everything, headers=mine)).status_code == 422

    use = {"drop_chapters": [1], "writer": str(web.writer)}
    replies = await asyncio.gather(
        *(owner.post(f"{path}/apply", json=use, headers=mine) for _ in range(2))
    )
    # Whoever loses the race adds nothing and starts no second writer.
    assert 200 in {r.status_code for r in replies} <= {200, 409}
    again = await owner.post(f"{path}/apply", json=use, headers=mine)
    assert again.status_code == 200
    detail = cast(dict[str, Any], again.json())
    assert detail["book"]["id"] == plan["id"] and detail["book"]["depth"] == "quick"
    assert [(c["title"], c["status"]) for c in detail["chapters"]] == [("先写日志", "queued")]
    async with web.db.tenant_transaction(ME) as conn:
        count = "SELECT count(*) FROM public.tasks WHERE owner_id=$1 AND duty='learning.write'"
        assert await conn.fetchval(count, OWNER) == 1
    assert (await owner.get(path)).json()["decision"] == "adopt"

    # The chapter is written with a page the writer found; it joins the space's materials.
    chapter: JsonObject = {"chapter_id": detail["chapters"][0]["id"]}
    learning = LearningDuties(web.db, SystemClock(), uuid4)
    made = await learning.prepare(ME, "learning.write", chapter, {})
    asked_at = SystemClock().now()
    assert made["web"] is True
    cite: JsonObject = {"kind": "source", "source_id": "w1", "quote": "before the page"}
    sentence: JsonObject = {"sid": "s_ab", "text": "先写日志。", "cite": cite}
    section: JsonObject = {
        **chapter,
        "idx": made["idx"],
        "title": "先写日志",
        "blocks": [
            {"t": "p", "s": [sentence]},
            {"t": "step", "text": "先写哪一个"},
            {"t": "list", "items": ["先写日志", "再写数据页"]},
            {"t": "step", "text": "那么断电后怎么办"},
            {"t": "note", "text": "靠日志重做。"},
            {"t": "sum", "text": "日志先落盘。"},
        ],
        "found": [
            {
                "key": "w1",
                "title": "WAL",
                "url": "https://example.org/wal",
                "excerpt": "The log is written before the page.",
            }
        ],
    }
    await learning.library.keep_source(ME, web.space, "别章的", "x", url="https://example.org/o")
    saved = await learning.write(
        ME, "learning.write", chapter, made, section, "Claude", asked_at=asked_at
    )
    stored = await learning.library.content.get_section(ME, UUID(str(saved["draft_id"])))
    used = cast(Any, stored.blocks)[0]["s"][0]["cite"]["source_id"]
    listed = (await owner.get(f"/v1/learning/sources?space={web.space}")).json()
    assert {s["id"]: s["url"] for s in listed}[used] == "https://example.org/wal"


@pytest.mark.integration
async def test_a_plan_goes_back_with_words_and_an_old_client_is_named(web: Web) -> None:
    owner, mine = web.owner, web.mine
    first = (await owner.post(BASE, json=_body(web), headers=mine)).json()["id"]
    again = _body(web, instruction="第二章太浅", previous_id=first)
    assert (await owner.post(BASE, json=again, headers=mine)).status_code == 409
    await _finish(web, first)
    second = await owner.post(BASE, json=again, headers=mine)
    assert second.status_code == 201 and second.json()["instruction"] == "第二章太浅"
    assert (await owner.get(f"{BASE}/{first}")).json()["decision"] == "modify"
    assert (await owner.post(f"{BASE}/{first}/apply", json={}, headers=mine)).status_code == 409
    task = await PostgresDutyStore(web.db).get(ME, UUID(second.json()["id"]))
    assert cast(Any, task.input)["previous"]["title"] == "WAL 为什么快"

    device = uuid4()
    bots = PostgresBotStore(web.db, PostgresEventLog(web.db, FakeClock(NOW)))
    runtime: JsonObject = {
        "kind": "acp",
        "device_id": str(device),
        "agent": "claude",
        "cwd": "/w",
    }
    await bots.update(ME, web.bot, BotChanges(runtime=runtime), None, NOW)

    class Links:
        features = frozenset({"duty.v1"})

        def online(self, *_: object) -> frozenset[str]:
            return self.features

    links = web.app.state.device_links = Links()
    old = await owner.post(BASE, json=_body(web), headers=mine)
    assert old.status_code == 409
    assert old.json()["error"]["details"]["reason"] == "client_outdated"
    links.features = frozenset({"duty.v1", "duty.web.v1"})
    new = await owner.post(BASE, json=_body(web), headers=mine)
    assert new.status_code == 201 and new.json()["web"] is True


@pytest.mark.integration
async def test_plans_not_settled_are_listed_until_they_are_put_away(web: Web) -> None:
    owner, mine, listed = web.owner, web.mine, f"{BASE}/open"

    async def left() -> list[tuple[str, str]]:
        return [(p["id"], p["status"]) for p in (await owner.get(listed)).json()]

    first = (await owner.post(BASE, json=_body(web), headers=mine)).json()["id"]
    await _finish(web, first)
    second = (await owner.post(BASE, json=_body(web), headers=mine)).json()["id"]
    assert await left() == [(second, "queued"), (first, "done")]
    line = (await owner.get(listed)).json()[0]
    assert line["topic"] == "WAL 为什么快" and line["created_at"] and "plan" not in line
    web.owner.cookies, kept = type(web.owner.cookies)(), web.owner.cookies
    assert (await owner.get(listed)).status_code == 401
    web.owner.cookies = kept
    assert (await web.stranger.get(listed)).json() == []

    path = f"{BASE}/{second}"
    assert (await owner.delete(path)).status_code == 403
    assert (await web.stranger.delete(path, headers=web.theirs)).status_code == 404
    assert (await owner.delete(f"{BASE}/{uuid4()}", headers=mine)).status_code == 404
    for _ in range(2):
        assert (await owner.delete(path, headers=mine)).status_code == 204
    assert (await owner.get(path)).json()["status"] == "cancelled"
    assert await left() == [(first, "done")]
    assert (await owner.delete(f"{BASE}/{first}", headers=mine)).status_code == 204
    assert (await owner.get(f"{BASE}/{first}")).json()["decision"] == "reject"
    assert (await owner.post(f"{BASE}/{first}/apply", json={}, headers=mine)).status_code == 409
    assert await left() == []

    # One that failed is shown until it is tried again.
    failed = (await owner.post(BASE, json=_body(web), headers=mine)).json()["id"]
    duties, now, lease = PostgresDutyStore(web.db), SystemClock().now(), uuid4()
    await duties.claim(ME, UUID(failed), lease, now)
    await duties.finish(ME, UUID(failed), lease, "failed", None, now)
    assert await left() == [(failed, "failed")]
    retry = (await owner.post(BASE, json=_body(web), headers=mine)).json()["id"]
    assert await left() == [(retry, "queued")]


@pytest.mark.integration
async def test_a_space_opened_for_a_plan_goes_with_it_and_one_in_use_stays(web: Web) -> None:
    owner, mine, theirs = web.owner, web.mine, web.theirs
    made = await owner.post(
        "/v1/learning/spaces", json={"title": "WAL 为什么快", "kind": "hobby"}, headers=mine
    )
    own = made.json()["id"]

    async def titles() -> set[str]:
        return {s["title"] for s in (await owner.get("/v1/learning/spaces")).json()}

    async def ask(space: str) -> str:
        body = _body(web, space_id=space, topic="WAL 为什么快")
        asked = await owner.post(BASE, json=body, headers=mine)
        assert asked.status_code == 201, asked.text
        return str(asked.json()["id"])

    first, elsewhere = await ask(own), await ask(str(web.space))
    blocked = await owner.post(
        BASE, json=_body(web, space_id=None, bot_id=str(web.writer)), headers=mine
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["details"]["reason"] == "plan_in_progress"
    assert (await owner.get(f"{BASE}/{first}")).json()["status"] == "queued"
    created = await owner.post(BASE, json=_body(web, space_id=None, topic="索引"), headers=mine)
    assert created.status_code == 201
    assert await titles() == {"数据库", "WAL 为什么快", "索引"}
    for key in (elsewhere, first, created.json()["id"]):
        dropped = await owner.delete(f"{BASE}/{key}", headers=mine)
        assert dropped.status_code == 204
        repeated = await owner.delete(f"{BASE}/{key}", headers=mine)
        assert repeated.status_code == 204
    # The matching title belongs to a user-created space.
    assert await titles() == {"数据库", "WAL 为什么快"}
    removed = await owner.delete(f"/v1/learning/spaces/{own}", headers=mine)
    assert removed.status_code == 204
    assert await titles() == {"数据库"}

    # A plan has nowhere to go once its space is deleted.
    plan = await ask(str(web.space))
    assert [p["id"] for p in (await owner.get(f"{BASE}/open")).json()] == [plan]
    path = f"/v1/learning/spaces/{web.space}"
    await PostgresContentStore(web.db).save_book(ME, Book(uuid4(), web.space, "书"), NOW)
    book = (await owner.get("/v1/learning/shelf")).json()[0]
    refused = await owner.delete(path, headers=mine)
    assert refused.status_code == 409
    assert refused.json()["error"]["details"] == {"reason": "books"}
    put_away = await owner.patch(
        f"/v1/learning/books/{book['id']}",
        json={"version": book["version"], "archived": True},
        headers=mine,
    )
    assert put_away.status_code == 200
    assert (await owner.delete(path)).status_code == 403
    assert (await web.stranger.delete(path, headers=theirs)).status_code == 404
    assert (await owner.delete(path, headers=mine)).status_code == 204
    assert await titles() == set()
    assert (await owner.get(f"{BASE}/open")).json() == []
    assert (await owner.get("/v1/learning/shelf")).json() == []
