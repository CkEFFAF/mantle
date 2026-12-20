"""Private research imports through the browser gateway with two local synthetic tenants."""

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
from test_learning_http import PASSWORD
from test_learning_research_store import (
    BODY,
    DOC,
    ENTRY,
    FINDING,
    ME,
    NOW,
    OTHER,
    PROJECT,
    SPACE,
    TEXT,
    citing_chapter,
    uid,
)
from test_learning_research_store import research_db as research_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_content_protocol import Book
from mantle.substrate.learning_protocol import Space


@pytest.mark.integration
async def test_private_research_imports_require_owner_csrf_and_current_snapshot(
    migrated_database: DatabaseUrls,
    research_db: Database,
    tmp_path: Path,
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
    transport = ASGITransport(app=app, client=("192.0.2.169", 12345))
    auth = PostgresAuthStore(research_db)
    web = PostgresLearningStore(research_db)
    await web.save_space(ME, Space(SPACE, "科研课", "research"), NOW)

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

    base = "/v1/learning/research"
    materials = f"{base}/materials?project_id={PROJECT}"
    origins = f"{base}/origins?space_id={SPACE}"
    chapters = f"{base}/chapters?project_id={PROJECT}&kind=doc&key={DOC.key}"
    sources = f"{base}/sources"
    doc = {
        "project_id": PROJECT,
        "space_id": str(SPACE),
        "kind": "doc",
        "key": str(DOC.key),
        "revision": DOC.revision,
        "snapshot_version_id": str(DOC.snapshot_version_id),
    }
    finding = {
        **doc,
        "kind": "finding",
        "key": str(FINDING.key),
        "revision": FINDING.revision,
        "snapshot_version_id": None,
    }
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as stranger,
        asyncio.timeout(30),
    ):
        while await app.state.databases.get() is None:
            await asyncio.sleep(0.01)
        assert (await owner.get(materials)).status_code == 401
        assert (await owner.get(origins)).status_code == 401
        assert (await owner.get(chapters)).status_code == 401
        assert (await owner.post(sources, json=doc)).status_code == 401
        mine = await login(owner, OWNER)
        theirs = await login(stranger, STRANGER)
        assert (await owner.post(sources, json=doc)).status_code == 403
        assert (await stranger.get(materials)).status_code == 404
        assert (await stranger.get(origins)).status_code == 404
        assert (await stranger.get(chapters)).status_code == 404
        assert (await owner.get(chapters.replace("kind=doc", "kind=paper"))).status_code == 422
        assert (await owner.get(chapters.replace(str(DOC.key), "bad"))).status_code == 422
        assert (await owner.get(chapters.replace(PROJECT, OTHER))).status_code == 404
        assert (await owner.get(chapters)).json() == []
        assert (await stranger.post(sources, json=doc, headers=theirs)).status_code == 404
        assert (await owner.get(f"{base}/materials")).status_code == 422
        assert (await owner.get(f"{base}/origins?space_id=bad")).status_code == 422
        available = await owner.get(materials)
        assert available.status_code == 200 and available.headers["Cache-Control"] == "no-store"
        assert [item["key"] for item in available.json()] == [str(DOC.key), str(FINDING.key)]
        assert available.json()[0]["snapshot_version_id"] == doc["snapshot_version_id"]
        assert available.json()[0]["onboarding"] and not available.json()[1]["onboarding"]
        assert all("text" not in item and "body" not in item for item in available.json())
        assert BODY not in available.text and TEXT.splitlines()[0] not in available.text
        for payload, status in (
            ({**doc, "kind": "paper"}, 422),
            ({**doc, "revision": 0}, 422),
            ({**doc, "key": "bad"}, 422),
            ({**doc, "text": "caller-supplied-private-text"}, 422),
            ({**doc, "snapshot_version_id": None}, 422),
            ({**finding, "snapshot_version_id": doc["snapshot_version_id"]}, 422),
            ({**doc, "snapshot_version_id": str(uid(7))}, 409),
            ({**finding, "revision": 1}, 409),
            ({**finding, "project_id": OTHER}, 404),
            ({**finding, "key": str(uid(6))}, 404),
        ):
            refused = await owner.post(sources, json=payload, headers=mine)
            assert refused.status_code == status
            assert "caller-supplied-private-text" not in refused.text
        assert (await owner.get(origins)).json() == []
        assert await web.sources(ME) == []
        imported = await owner.post(sources, json=doc, headers=mine)
        assert imported.status_code == 201 and imported.headers["Cache-Control"] == "no-store"
        source = imported.json()
        assert source["kind"] == "research" and source["space_id"] == str(SPACE)
        assert source.get("text") is None and TEXT.splitlines()[0] not in imported.text
        assert source["added_nodes"] == source["added_links"] == 0
        assert (await owner.post(sources, json=doc, headers=mine)).status_code == 409
        source_path = f"/v1/learning/sources/{source['id']}"
        assert (await stranger.get(source_path)).status_code == 404
        assert (await owner.get(source_path)).json()["text"] == TEXT
        linked = await owner.get(origins)
        assert linked.status_code == 200 and linked.headers["Cache-Control"] == "no-store"
        (first,) = linked.json()
        assert first["source_id"] == source["id"] and first["key"] == str(DOC.key)
        assert (
            first["current_revision"] == first["revision"] == DOC.revision and not first["updated"]
        )
        assert TEXT.splitlines()[0] not in linked.text
        content = PostgresContentStore(research_db)
        book = await content.save_book(ME, Book(uid(80), SPACE, "入门书"), NOW)
        chapter = await citing_chapter(content, book, UUID(source["id"]), 81)
        refs = await owner.get(chapters)
        assert refs.status_code == 200 and refs.headers["Cache-Control"] == "no-store"
        assert refs.json() == [
            {
                "book_id": str(book.id),
                "book_title": book.title,
                "chapter_id": str(chapter.id),
                "chapter_idx": chapter.idx,
                "chapter_title": chapter.title,
                "source_id": source["id"],
                "revision": DOC.revision,
            }
        ]
        assert "私有引用" not in refs.text and "私有正文" not in refs.text
        assert (await stranger.get(chapters)).status_code == 404
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "UPDATE public.library_items SET current_version_id=%s WHERE owner_id=%s AND id=%s",
                (uid(7), OWNER, ENTRY),
            )
        assert (await owner.get(origins)).json()[0]["updated"] is True
        assert (await owner.get(chapters)).json() == refs.json()
        assert (await owner.post(sources, json=doc, headers=mine)).status_code == 409
        assert (await owner.delete(source_path, headers=mine)).status_code == 200
        assert (await owner.get(origins)).json() == []
        assert (await owner.get(chapters)).json() == []
        added = await owner.post(sources, json=finding, headers=mine)
        assert added.status_code == 201 and added.json()["title"] == FINDING.title
        assert added.json().get("text") is None and BODY not in added.text
        assert await web.nodes(ME) == [] and await web.links(ME) == []
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "UPDATE public.scopes SET status='archived' WHERE owner_id=%s AND id=%s",
                (OWNER, PROJECT),
            )
        assert (await owner.get(materials)).status_code == 404
        assert (await owner.get(chapters)).status_code == 404
        assert (await owner.post(sources, json=finding, headers=mine)).status_code == 404
        (unavailable,) = (await owner.get(origins)).json()
        assert unavailable["current_revision"] is None and unavailable["key"] == str(FINDING.key)
        assert (await stranger.get(origins)).status_code == 404
