"""Exercise the browser-only editing boundary using local synthetic tenants."""

import asyncio
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db
from test_learning_http import PASSWORD
from test_learning_marks_store import ME, seed_changes
from test_learning_marks_store import marks_db as marks_db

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


@pytest.mark.integration
async def test_reader_changes_require_owner_csrf_and_reviewed_revision(
    migrated_database: DatabaseUrls, marks_db: Database, tmp_path: Path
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
    content = PostgresContentStore(marks_db)
    section = await seed_changes(PostgresLearningStore(marks_db), content)
    transport = ASGITransport(app=app, client=("192.0.2.111", 12345))
    auth = PostgresAuthStore(marks_db)

    async def login(client: AsyncClient, owner: UUID) -> dict[str, str]:
        user = await auth.user_by_id(owner)
        assert user is not None
        digest = await app.state.password_hasher.hash_new(
            PASSWORD, username=user.username, email=user.email
        )
        await auth.update_user(owner, {"password_hash": digest})
        result = await client.post(
            "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
        )
        assert result.status_code == 200
        return {CSRF_HEADER: result.json()["csrf_token"]}

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=origin) as me,
        AsyncClient(transport=transport, base_url=origin) as other,
        AsyncClient(transport=transport, base_url=origin) as guest,
        asyncio.timeout(30),
    ):
        while await app.state.databases.get() is None:
            await asyncio.sleep(0.01)
        mine = await login(me, OWNER)
        theirs = await login(other, STRANGER)
        base = "/v1/learning"
        changes = f"{base}/chapters/{section.chapter_id}/changes"
        edits = f"{base}/sections/{section.id}/edits"
        additions = f"{base}/sections/{section.id}/additions"
        for path in (changes, edits, additions):
            assert (await guest.get(path)).status_code == 401
            assert (await other.get(path)).status_code == 404
            assert (await me.get(path)).headers["cache-control"] == "no-store"

        proposal = {
            "block_idx": 0,
            "edited": "以页为单位",
            "instruction": "short",
            "expected_revision": 1,
        }
        addition = {"after_block_idx": 0, "text": "个人记录", "expected_revision": 1}
        assert (
            await me.post(edits, json={**proposal, "source": "user"}, headers=mine)
        ).status_code == 422
        assert (
            await me.post(edits, json={**proposal, "block_idx": True}, headers=mine)
        ).status_code == 422
        assert (
            await me.post(edits, json={**proposal, "edited": "文" * 121}, headers=mine)
        ).status_code == 422
        suggested = await me.post(edits, json=proposal, headers=mine)
        draft = await me.post(additions, json=addition, headers=mine)
        assert suggested.status_code == draft.status_code == 201
        change = suggested.json()
        extra = draft.json()
        assert change["section_revision"] == extra["section_revision"] == 1
        assert change["source"] == "user" and change["state"] == "pending"
        assert change["instruction"] == "short" and change["original"] == section.blocks[0]
        assert extra["state"] == "draft" and extra["note_id"] is None
        assert await content.get_section(ME, section.id) == section
        assert (await me.get(changes)).json() == {
            "sections": [
                {
                    "section_id": str(section.id),
                    "section_revision": 1,
                    "edits": [change],
                    "additions": [extra],
                }
            ]
        }
        decide = f"{base}/edits/{change['id']}/decide"
        file = f"{additions}/{extra['id']}/file"
        delete = f"{base}/additions/{extra['id']}"
        keep = {"action": "keep", "expected_revision": 1}
        body = {"state": "body", "expected_revision": 1}
        for path, payload in (
            (edits, proposal),
            (additions, addition),
            (decide, keep),
            (file, body),
        ):
            assert (await guest.post(path, json=payload)).status_code == 401
            assert (await me.post(path, json=payload)).status_code == 403
            assert (await other.post(path, json=payload, headers=theirs)).status_code == 404
            missing = {k: v for k, v in payload.items() if k != "expected_revision"}
            assert (await me.post(path, json=missing, headers=mine)).status_code == 422
            stale = await me.post(path, json={**payload, "expected_revision": 2}, headers=mine)
            assert stale.status_code == 409
            assert "个人记录" not in stale.text and "以页为单位" not in stale.text
        assert (await guest.delete(delete)).status_code == 401
        assert (await me.delete(delete)).status_code == 403
        assert (await other.delete(delete, headers=theirs)).status_code == 404
        accepted = await me.post(decide, json=keep, headers=mine)
        assert accepted.status_code == 200 and accepted.json()["section_revision"] == 2
        assert (await me.post(decide, json=keep, headers=mine)).status_code == 409
        assert (await content.get_section(ME, section.id)).blocks[0]["text"] == proposal["edited"]
        # The stale addition can still become a private note, never a paragraph.
        assert (
            await me.post(file, json={**body, "expected_revision": 2}, headers=mine)
        ).status_code == 409
        save = {"state": "note", "expected_revision": 2}
        filed = await me.post(file, json=save, headers=mine)
        assert filed.status_code == 200 and filed.json()["state"] == "note"
        note = await content.get_note(ME, UUID(filed.json()["note_id"]))
        assert not note.public and note.body == extra["text"]
        assert (await me.post(file, json=save, headers=mine)).status_code == 409
        assert (await me.delete(delete, headers=mine)).status_code == 409
        restored = await me.post(
            decide, json={"action": "revert", "expected_revision": 2}, headers=mine
        )
        assert restored.status_code == 200 and restored.json()["section_revision"] == 3
        assert (await content.get_section(ME, section.id)).blocks == section.blocks
        fresh = await me.post(additions, json={**addition, "expected_revision": 3}, headers=mine)
        assert fresh.status_code == 201
        path = f"{base}/additions/{fresh.json()['id']}"
        assert (await me.delete(path, headers=mine)).status_code == 204
        assert (await me.delete(path, headers=mine)).status_code == 404
