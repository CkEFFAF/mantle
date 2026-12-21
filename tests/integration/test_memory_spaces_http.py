"""Shared memory routes with browser sessions and PostgreSQL (W-07)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from test_group_store import EDITOR, OWNER, STRANGER, USERS, VIEWER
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
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.memory_protocol import EMBED_MEMORY

_ORIGIN = "https://mantle.example.test"
_API = "/v1/memory"
_SPACES = _API + "/spaces"
_TEAM = UUID(int=1877)
_RULES = f"{_SPACES}/{_TEAM}/rules"
_PROPOSALS = f"{_SPACES}/{_TEAM}/proposals"
_PASSWORD = "synthetic cherry sky and sandy fields"


@dataclass(frozen=True, slots=True)
class _Browser:
    client: AsyncClient
    csrf: dict[str, str]


@dataclass(frozen=True, slots=True)
class _SpaceHttp:
    anonymous: AsyncClient
    owner: _Browser
    editor: _Browser
    viewer: _Browser
    stranger: _Browser
    clock: FakeClock


@pytest.fixture
async def space_http(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path
) -> AsyncIterator[_SpaceHttp]:
    clock = FakeClock(SystemClock().now())
    groups = PostgresGroupStore(group_db, PostgresEventLog(group_db, clock))
    await groups.create(TenantContext(OWNER), _TEAM, "Vision lab", clock.now())
    owner_ctx = TenantContext(OWNER, (_TEAM,), (_TEAM,))
    await groups.set_member(owner_ctx, _TEAM, USERS[EDITOR], "editor", clock.now())
    await groups.set_member(owner_ctx, _TEAM, USERS[VIEWER], "viewer", clock.now())
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, clock)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m3"}),
            public_url=_ORIGIN,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.memory_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.123", 12345))
    try:
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(app.router.lifespan_context(app))
            async with asyncio.timeout(10):
                while (database := await app.state.databases.get()) is None:
                    await asyncio.sleep(0.01)
            auth = PostgresAuthStore(database)

            async def open_client() -> AsyncClient:
                return await stack.enter_async_context(
                    AsyncClient(base_url=_ORIGIN, transport=transport)
                )

            async def login(user_id: UUID) -> _Browser:
                client = await open_client()
                user = await auth.user_by_id(user_id)
                assert user is not None
                digest = await app.state.password_hasher.hash_new(
                    _PASSWORD, username=user.username, email=user.email
                )
                await auth.update_user(user.id, {"password_hash": digest})
                reply = await client.post(
                    "/v1/auth/login", json={"login": user.username, "password": _PASSWORD}
                )
                assert reply.status_code == 200
                return _Browser(client, {CSRF_HEADER: reply.json()["csrf_token"]})

            editor = await login(EDITOR)
            personal_root = await editor.client.get("/v1/scopes")
            assert personal_root.status_code == 200
            yield _SpaceHttp(
                await open_client(),
                await login(OWNER),
                editor,
                await login(VIEWER),
                await login(STRANGER),
                clock,
            )
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                """DELETE FROM admin.jobs j WHERE j.kind=%s AND j.owner_id=%s
                AND EXISTS (SELECT FROM public.memory_items m WHERE m.owner_kind='user'
                    AND m.owner_id=j.owner_id AND m.id::text=j.payload->>'memory_id')""",
                (EMBED_MEMORY, EDITOR),
            )
            conn.execute("DELETE FROM public.memory_proposals WHERE owner_id = %s", (_TEAM,))
            conn.execute(
                "DELETE FROM public.memory_items WHERE owner_id = ANY(%s::uuid[])",
                ([_TEAM, *USERS],),
            )


def _error(reply: Response, status: int, code: str) -> None:
    assert reply.status_code == status, reply.text
    assert reply.json()["error"]["code"] == code


def _decision_path(proposal_id: str, action: str) -> str:
    return f"{_API}/proposals/{proposal_id}/{action}"


async def _personal_memory(
    author: _Browser, content: str, number: int, *, sensitivity: str = "normal"
) -> str:
    created = await author.client.post(
        _API,
        json={
            "scope": f"user:{EDITOR}",
            "content": content,
            "summary": "A personal summary",
            "sensitivity": sensitivity,
        },
        headers={**author.csrf, "Idempotency-Key": str(UUID(int=number))},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


@pytest.mark.integration
async def test_personal_statement_revision_cannot_be_shared_or_forgotten_stale(
    space_http: _SpaceHttp,
) -> None:
    editor, owner = space_http.editor, space_http.owner
    source = await _personal_memory(editor, "A draft for the lab.", 1905)
    url = f"{_API}/{source}"
    original = (await editor.client.get(url)).json()
    body = {"content": "Reviewed lab note.", "version": original["version"]}
    preview = await editor.client.post(
        url + "/share/preview", json={"group_id": str(_TEAM)}, headers=editor.csrf
    )
    assert preview.status_code == 200
    assert (await owner.client.patch(url, json=body, headers=owner.csrf)).status_code == 404
    edit = await editor.client.patch(url, json=body, headers=editor.csrf)
    assert edit.status_code == 200
    current = (await editor.client.get(url)).json()
    assert current["version"] == original["version"] + 1 and current["tier"] == "confirmed"
    assert current["content"] == body["content"]
    assert current["lineage"][0]["operation"] == "edit"
    assert current["lineage"][0]["before"]["content"] == original["content"]
    obsolete = {
        "group_id": str(_TEAM),
        "source_version": preview.json()["source_version"],
        "rules_version": preview.json()["rules_version"],
    }
    _error(
        await editor.client.post(url + "/share", json=obsolete, headers=editor.csrf),
        409,
        "state_conflict",
    )
    assert (await owner.client.get(_PROPOSALS)).json() == []
    forget = url + "/retract"
    stale = await editor.client.post(
        forget, params={"version": original["version"]}, headers=editor.csrf
    )
    assert stale.status_code == 409
    removed = await editor.client.post(
        forget, params={"version": current["version"]}, headers=editor.csrf
    )
    assert removed.status_code == 200 and removed.json()["status"] == "deleted"
    assert (await editor.client.get(url)).status_code == 404


@pytest.mark.integration
async def test_personal_settings_stay_private_in_a_shared_space(space_http: _SpaceHttp) -> None:
    editor, owner = space_http.editor, space_http.owner
    url = f"{_API}/settings"
    before = await editor.client.get(url)
    assert before.status_code == 200 and before.headers["Cache-Control"] == "private, no-store"
    initial = before.json()
    assert (await owner.client.get(url)).json() == initial
    change = {
        **initial,
        "automatic_extraction": False,
        "maintenance_hour": None,
        "decay_observations": True,
        "audit_retention_days": 365,
    }
    key = {"Idempotency-Key": str(UUID(int=1903))}
    denied = await editor.client.put(url, json=change, headers=key)
    assert denied.status_code == 403
    saved = await editor.client.put(url, json=change, headers={**editor.csrf, **key})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {**change, "version": initial["version"] + 1}
    stale = await editor.client.put(
        url, json=initial, headers={**editor.csrf, "Idempotency-Key": str(UUID(int=1904))}
    )
    _error(stale, 409, "version_conflict")
    assert (await editor.client.get(url)).json() == saved.json()
    assert (await owner.client.get(url)).json() == initial
    assert (await editor.client.get(f"{_API}/questions")).json() == []


@pytest.mark.integration
async def test_share_preview_and_versioned_confirmation(space_http: _SpaceHttp) -> None:
    owner, editor = space_http.owner, space_http.editor
    source = await _personal_memory(editor, "Lab notes. Contact synthetic@example.test.", 1902)
    share = f"{_API}/{source}/share"
    preview = share + "/preview"
    target = {"group_id": str(_TEAM)}
    _error(await editor.client.post(preview, json=target), 403, "forbidden")
    for other in (owner, space_http.stranger):
        result = await other.client.post(preview, json=target, headers=other.csrf)
        _error(result, 404, "not_found")
        assert "Lab notes" not in result.text
    shown = await editor.client.post(preview, json=target, headers=editor.csrf)
    assert shown.status_code == 200 and shown.headers["Cache-Control"] == "private, no-store"
    data = shown.json()
    assert set(data) == {"group_id", "text", "approval", "source_version", "rules_version"}
    assert data["group_id"] == str(_TEAM) and data["approval"] == "admin_approval"
    assert "Lab notes." in data["text"] and "synthetic@" not in shown.text
    assert (await owner.client.get(_PROPOSALS)).json() == []
    body = {**target, "source_version": data["source_version"]}
    _error(
        await editor.client.post(share, json=body, headers=editor.csrf), 422, "validation_failed"
    )
    changed = await owner.client.put(
        _RULES, json={"submit": "direct", "redact": False, "version": 0}, headers=owner.csrf
    )
    assert changed.status_code == 200
    body["rules_version"] = data["rules_version"]
    _error(await editor.client.post(share, json=body, headers=editor.csrf), 409, "state_conflict")
    assert (await owner.client.get(_PROPOSALS)).json() == []
    fresh = (await editor.client.post(preview, json=target, headers=editor.csrf)).json()
    assert fresh["approval"] == "direct"
    confirmed = await editor.client.post(
        share,
        json={**body, "redact": False, "rules_version": fresh["rules_version"]},
        headers=editor.csrf,
    )
    assert confirmed.status_code == 201 and confirmed.json()["state"] == "approved"
    assert confirmed.json()["text"] == fresh["text"] == data["text"]
    scope = {"scope": f"group:{_TEAM}"}
    visible = await space_http.viewer.client.get(_API, params=scope)
    assert visible.status_code == 200 and visible.json()["items"][0]["content"] == fresh["text"]
    assert source not in visible.text and "synthetic@" not in visible.text
    assert (await space_http.stranger.client.get(_API, params=scope)).status_code == 404


@pytest.mark.integration
async def test_share_visibility_and_browser_permissions(space_http: _SpaceHttp) -> None:
    anon = space_http.anonymous
    owner, editor, viewer, stranger = (
        space_http.owner,
        space_http.editor,
        space_http.viewer,
        space_http.stranger,
    )
    body = {"kind": "fact", "text": "Store the lab notebooks on the upper shelf."}
    source_id = await _personal_memory(
        editor, "Lab notebooks are on the shelf. Contact synthetic@example.test.", 1878
    )
    share = f"{_API}/{source_id}/share"
    share_body = {"group_id": str(_TEAM), "redact": False}
    absent = str(UUID(int=0))
    requests = (
        ("GET", _SPACES, None),
        ("GET", _RULES, None),
        ("PUT", _RULES, {"version": 0}),
        ("GET", _PROPOSALS, None),
        ("POST", _PROPOSALS, body),
        ("POST", share, share_body),
        ("POST", _decision_path(absent, "approve"), None),
    )
    for method, path, payload in requests:
        _error(await anon.request(method, path, json=payload), 401, "unauthenticated")

    assert (await stranger.client.get(_SPACES)).json() == []
    for path in (_RULES, _PROPOSALS):
        _error(await stranger.client.get(path), 404, "not_found")
    for method, path, payload in requests:
        if method != "GET":
            _error(
                await stranger.client.request(method, path, json=payload, headers=stranger.csrf),
                404,
                "not_found",
            )
    defaults = await owner.client.get(_RULES)
    assert defaults.status_code == 200 and defaults.json()["version"] == 0
    assert defaults.json()["submit"] == "admin_approval"
    assert defaults.headers["Cache-Control"] == "private, no-store"
    assert (await viewer.client.get(_RULES)).json() == defaults.json()
    listing = await viewer.client.get(_SPACES)
    assert listing.status_code == 200 and listing.headers["Cache-Control"] == "private, no-store"
    (space,) = listing.json()
    assert (space["group_id"], space["name"], space["role"]) == (str(_TEAM), "Vision lab", "viewer")
    assert (space["memory_count"], space["pending_count"]) == (0, 0)
    group_root = f"group:{_TEAM}"
    project = await editor.client.post(
        "/v1/scopes",
        json={"parent": group_root, "kind": "project", "slug": "lab-notes"},
        headers={**editor.csrf, "Idempotency-Key": str(UUID(int=1880))},
    )
    assert project.status_code == 201, project.text
    for browser, scope, expected, code in (
        (owner, group_root, 403, "forbidden"),
        (editor, project.json()["id"], 403, "forbidden"),
        (stranger, group_root, 404, "not_found"),
    ):
        _error(
            await browser.client.post(
                _API,
                json={"scope": scope, "kind": "fact", "content": "Unreviewed lab note"},
                headers={**browser.csrf, "Idempotency-Key": str(UUID(int=1881))},
            ),
            expected,
            code,
        )
    _error(
        await editor.client.put(_RULES, json={"version": 0}, headers=editor.csrf), 403, "forbidden"
    )
    _error(await viewer.client.post(_PROPOSALS, json=body, headers=viewer.csrf), 403, "forbidden")
    _error(await editor.client.post(share, json=share_body), 403, "forbidden")
    _error(
        await editor.client.post(share, json={"group_id": "unknown"}, headers=editor.csrf),
        422,
        "validation_failed",
    )
    _error(await owner.client.post(share, json=share_body, headers=owner.csrf), 404, "not_found")
    _error(
        await editor.client.post(share, json={"group_id": absent}, headers=editor.csrf),
        404,
        "not_found",
    )
    sensitive = await _personal_memory(
        editor, "A restricted lab note.", 1879, sensitivity="sensitive"
    )
    _error(
        await editor.client.post(f"{_API}/{sensitive}/share", json=share_body, headers=editor.csrf),
        403,
        "forbidden",
    )

    submitted = await editor.client.post(share, json=share_body, headers=editor.csrf)
    assert submitted.status_code == 201, submitted.text
    pending = submitted.json()
    assert pending["source_memory_id"] == source_id and pending["state"] == "pending"
    assert "synthetic@example.test" not in pending["text"]
    assert "Lab notebooks are on the shelf." in pending["text"]
    assert (await editor.client.get(_PROPOSALS)).json() == [pending]
    result = await owner.client.get(_PROPOSALS, params={"state": "pending"})
    assert result.status_code == 200 and result.headers["Cache-Control"] == "private, no-store"
    assert result.json() == [{**pending, "source_memory_id": None}] and source_id not in result.text
    assert (await viewer.client.get(_PROPOSALS)).json() == []
    assert (await owner.client.get(_SPACES)).json()[0]["pending_count"] == 1

    approve = _decision_path(pending["id"], "approve")
    _error(await stranger.client.post(approve, headers=stranger.csrf), 404, "not_found")
    _error(await editor.client.post(approve, headers=editor.csrf), 403, "forbidden")
    _error(await owner.client.post(approve), 403, "forbidden")
    _error(
        await owner.client.post(approve, json={"reason": "x" * 201}, headers=owner.csrf),
        422,
        "validation_failed",
    )
    decided = await owner.client.post(approve, json={"reason": "Confirmed"}, headers=owner.csrf)
    assert decided.status_code == 200, decided.text
    approved = decided.json()
    assert approved["state"] == "approved" and approved["reason"] == "Confirmed"
    assert approved["source_memory_id"] is None and source_id not in decided.text
    assert approved["decided_by"] == str(OWNER)
    result_path = f"{_API}/{approved['result_memory_id']}"
    result = await viewer.client.get(result_path)
    assert result.status_code == 200, result.text
    item = result.json()
    assert (item["owner_kind"], item["owner_id"], item["scope_id"], item["trust"]) == (
        "group",
        str(_TEAM),
        f"group:{_TEAM}",
        "internal",
    )
    assert item["content"] == pending["text"] and source_id not in result.text
    assert "A personal summary" not in result.text
    for browser, expected, code in (
        (owner, 403, "forbidden"),
        (editor, 403, "forbidden"),
        (stranger, 404, "not_found"),
    ):
        _error(
            await browser.client.patch(
                result_path,
                json={"content": "An unreviewed replacement", "version": item["version"]},
                headers=browser.csrf,
            ),
            expected,
            code,
        )
    intact = await viewer.client.get(result_path)
    assert intact.json() == item
    _error(await owner.client.post(approve, headers=owner.csrf), 409, "state_conflict")
    assert (await owner.client.get(_PROPOSALS, params={"state": "pending"})).json() == []
    counts = (await viewer.client.get(_SPACES)).json()[0]
    assert (counts["memory_count"], counts["pending_count"]) == (1, 0)
    retracted = await owner.client.delete(result_path, headers=owner.csrf)
    assert retracted.status_code == 200 and retracted.json()["status"] == "deleted"
    tombstone = await owner.client.get(result_path, params={"include_deleted": True})
    assert tombstone.status_code == 200, tombstone.text
    (forgotten, published) = tombstone.json()["lineage"]
    assert (forgotten["operation"], published["operation"]) == ("forget", "approve")
    undo = f"{_API}/lineage/{forgotten['id']}/undo"
    for browser in (owner, editor, stranger):
        _error(await browser.client.post(undo, headers=browser.csrf), 404, "not_found")
    _error(await viewer.client.get(result_path), 404, "not_found")


@pytest.mark.integration
async def test_manual_proposals_follow_current_rules(space_http: _SpaceHttp) -> None:
    owner, editor = space_http.owner, space_http.editor
    issued = await owner.client.post(
        "/v1/auth/step-up", json={"password": _PASSWORD}, headers=owner.csrf
    )
    assert issued.status_code == 204
    admin = {CSRF_HEADER: issued.headers[CSRF_HEADER]}
    token_response = await owner.client.post(
        "/v1/tokens",
        json={
            "name": "Memory reader",
            "expires_at": (space_http.clock.now() + timedelta(minutes=10)).isoformat(),
            "grants": [
                {"scope_pattern": f"group:{_TEAM}", "ops": ["memory.recall", "memory.write"]}
            ],
        },
        headers=admin,
    )
    assert token_response.status_code == 201, token_response.text
    token = {"Authorization": "Bearer " + token_response.json()["token"]}
    _error(
        await space_http.anonymous.post(
            _API,
            json={"scope": f"group:{_TEAM}", "kind": "fact", "content": "An unreviewed draft"},
            headers={**token, "Idempotency-Key": str(UUID(int=1882))},
        ),
        403,
        "forbidden",
    )
    _error(await space_http.anonymous.get(_SPACES, headers=token), 401, "unauthenticated")
    _error(
        await space_http.anonymous.post(
            _PROPOSALS, json={"kind": "fact", "text": "An API token draft"}, headers=token
        ),
        401,
        "unauthenticated",
    )

    _error(await owner.client.put(_RULES, json={"version": 0}), 403, "forbidden")
    _error(
        await owner.client.put(_RULES, json={"version": "0"}, headers=admin),
        422,
        "validation_failed",
    )
    configured = await owner.client.put(
        _RULES, json={"submit": "self_confirm", "version": 0}, headers=admin
    )
    assert configured.status_code == 200 and configured.json()["version"] == 1
    stale = await owner.client.put(_RULES, json={"version": 0}, headers=admin)
    _error(stale, 409, "version_conflict")
    assert stale.json()["error"]["details"]["current_version"] == 1

    proposal = {"kind": "fact", "text": "Use the larger notebook for the shared log."}
    _error(await editor.client.post(_PROPOSALS, json=proposal), 403, "forbidden")
    for invalid in (
        {**proposal, "kind": "knowledge"},
        {**proposal, "text": "x" * 501},
        {**proposal, "text": " "},
        {**proposal, "bot_id": str(UUID(int=1)), "private-key-marker": "private-value-marker"},
    ):
        invalid_reply = await editor.client.post(_PROPOSALS, json=invalid, headers=editor.csrf)
        _error(invalid_reply, 422, "validation_failed")
        assert "private-key-marker" not in invalid_reply.text
        assert "private-value-marker" not in invalid_reply.text
    _error(
        await editor.client.get(_PROPOSALS, params={"state": "unknown"}), 422, "validation_failed"
    )

    async def propose(kind: str = "fact") -> dict:
        reply = await editor.client.post(
            _PROPOSALS, json={**proposal, "kind": kind}, headers=editor.csrf
        )
        assert reply.status_code == 201, reply.text
        return reply.json()

    own = await propose()
    assert (own["state"], own["approval"], own["bot_id"]) == ("pending", "self_confirm", None)
    own_approve = _decision_path(own["id"], "approve")
    _error(await owner.client.post(own_approve, headers=admin), 403, "forbidden")
    confirmed = await editor.client.post(own_approve, headers=editor.csrf)
    assert confirmed.status_code == 200 and confirmed.json()["state"] == "approved"
    to_withdraw = await propose()
    withdraw = _decision_path(to_withdraw["id"], "withdraw")
    _error(await owner.client.post(withdraw, headers=admin), 403, "forbidden")
    withdrawn = await editor.client.post(withdraw, headers=editor.csrf)
    assert withdrawn.status_code == 200 and withdrawn.json()["state"] == "withdrawn"
    to_expire = await propose()
    space_http.clock.advance(timedelta(days=31))
    expired = await editor.client.get(_PROPOSALS, params={"state": "expired"})
    assert expired.status_code == 200 and [row["id"] for row in expired.json()] == [to_expire["id"]]
    _error(
        await editor.client.post(_decision_path(to_expire["id"], "approve"), headers=editor.csrf),
        409,
        "state_conflict",
    )

    configured = await owner.client.put(
        _RULES, json={"submit": "direct", "version": 1}, headers=admin
    )
    assert configured.status_code == 200 and configured.json()["version"] == 2
    direct = await propose()
    assert direct["approval"] == "direct" and direct["state"] == "approved"
    assert direct["result_memory_id"] is not None
    needs_owner = await propose("decision")
    assert needs_owner["approval"] == "admin_approval" and needs_owner["state"] == "pending"
    reject = _decision_path(needs_owner["id"], "reject")
    _error(await editor.client.post(reject, headers=editor.csrf), 403, "forbidden")
    rejected = await owner.client.post(reject, json={"reason": "Duplicate"}, headers=admin)
    assert rejected.status_code == 200 and rejected.json()["state"] == "rejected"
    assert rejected.json()["result_memory_id"] is None
