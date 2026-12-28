"""Library storage contract, real tenant isolation, range requests and replay."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from time import perf_counter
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
from mantle.core.ids import UUID7Source
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.files.objects import LocalBlobs, Staging
from mantle.files.service import Library
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import (
    ConversationDraft,
    MessageDraft,
    validate_content,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_fakes import FakeLibraryStore
from mantle.substrate.library_protocol import (
    PART_SIZE,
    Conflict,
    Duplicate,
    Invalid,
    Missing,
    QuotaExceeded,
)
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.worker import library_worker

ROOT = f"user:{OWNER}"
OTHER = f"user:{STRANGER}"


@pytest.fixture
async def library_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.upload_sessions WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.messages WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.conversations WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.library_items WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.blobs WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.idempotency_keys WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[]) AND kind IN ('document.compact', 'document.snapshot', 'office.convert_pdf')",
                "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[]) AND kind LIKE 'library.%%'",
            ):
                conn.execute(sql, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def libraries(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Library, Library, FakeClock]:
    clock = FakeClock(SystemClock().now())
    store = (
        PostgresLibraryStore(request.getfixturevalue("library_db"), clock)
        if request.param == "postgres"
        else FakeLibraryStore()
    )
    ids = UUID7Source(clock)

    def make(user: UUID) -> Library:
        return Library(
            store,
            LocalBlobs(tmp_path),
            Staging(tmp_path),
            TenantContext(user),
            clock,
            ids,
            50_000_000,
        )

    return make(OWNER), make(STRANGER), clock


async def put(lib: Library, name: str, data: bytes, **kwargs: object):
    upload = await lib.begin(
        f"user:{lib.user}", name, len(data), sha=sha256(data).hexdigest(), **kwargs
    )
    if data:
        await lib.part(upload.id, 1, data)
    digest = await lib.prepare(upload.id)
    return await lib.publish(upload.id, digest)


async def test_catalog_visibility_pagination_and_storage(libraries):
    lib, other, clock = libraries
    spaces = FakeWorkspaceStore()
    with pytest.raises(Invalid):
        await lib.overview(spaces, None, "all", None, 0)
    with pytest.raises(Missing):
        await lib.overview(spaces, lib.ids(), "all", None, 5)
    folder = await lib.create(ROOT, "Papers")
    first = await put(lib, "a.txt", b"same", parent=folder.id)
    second = await put(lib, "b.txt", b"same")
    await put(other, "private.txt", b"hidden")
    if isinstance(lib.store, FakeLibraryStore):
        lib.store.data[OWNER].attachments[ROOT, first.id] = {lib.ids()}
    else:
        db = lib.store.db
        chats = PostgresConversationStore(db, PostgresEventLog(db, clock))
        content, text = validate_content([{"type": "attachment", "library_item_id": str(first.id)}])
        for ctx, scope in [(lib.ctx, ROOT), (other.ctx, OTHER)]:
            chat = await chats.create(
                ctx, ConversationDraft(lib.ids(), "direct", scope), clock.now()
            )
            for _ in range(2):
                draft = MessageDraft(lib.ids(), chat.id, "user", ctx.user_id, "user", content, text)
                await chats.post(ctx, draft, clock.now())
    page = await lib.overview(spaces, None, "up", None, 1)
    assert (page.files, page.attachments, page.size, page.stored, page.quota) == (
        2,
        1,
        8,
        4,
        lib.quota,
    )
    assert page.next_cursor == page.items[0].id == second.id  # newest first
    rest = await lib.overview(spaces, None, "all", page.next_cursor, 1)
    assert rest.items[0].id == first.id and not rest.next_cursor and rest.files == 2
    assert rest.items[0].path == "Papers / a.txt"
    assert rest.items[0].conversation_count == 1
    assert rest.items[0].cached and rest.items[0].devices == []
    linked = await lib.overview(spaces, None, "chat", None, 10)
    assert linked.items == rest.items
    for search, found in (("PAPERS / A", [first.id]), ("b.t", [second.id]), ("%", [])):
        hits = await lib.overview(spaces, None, "all", None, 10, search)
        assert [item.id for item in hits.items] == found and hits.files == 2
    assert not (await other.overview(spaces, None, "chat", None, 10)).items
    await lib.change(folder.id, 1, action="delete")
    gone = await lib.overview(spaces, None, "chat", None, 10)
    assert not gone.items and gone.files == 1 and not gone.attachments
    lib.via = "pat"
    with pytest.raises(Invalid):
        await lib.overview(spaces, None, "all", None, 10)


async def test_versions_duplicates_trash_and_gc(libraries):
    lib, other, clock = libraries
    folder = await lib.create(ROOT, "Research")
    sub = await lib.create(ROOT, "Notes", parent=folder.id)
    with pytest.raises(Invalid):
        await lib.change(folder.id, 1, move=True, parent=sub.id)
    with pytest.raises(Duplicate):
        await lib.create(ROOT, "Research")
    first = await put(lib, "case.txt", b"first", parent=sub.id)
    second = await put(lib, "case.txt", b"second", item=first.id, expected=1)
    with pytest.raises(Conflict):
        await lib.revert(first.id, first.current_version_id, 1)
    third = await lib.revert(first.id, first.current_version_id, second.version)
    revisions = await lib.versions(first.id)
    assert revisions[0].author["restored_from"] == str(first.current_version_id)
    assert "restored_from" not in revisions[1].author
    assert [r.id for r in revisions] == [
        third.current_version_id,
        second.current_version_id,
        first.current_version_id,
    ]
    _, blob = await lib.content(first.id)
    assert blob.refcount == 2 and blob.media_type == "text/plain"
    await lib.derive(first.id, third.current_version_id, preview=False)
    await lib.derive(first.id, third.current_version_id, preview=True)
    assert await lib.list_items(ROOT, sub.id, search="FIRST") == [third]
    _, cached = await lib.content(first.id)
    assert cached.preview == "first"
    await lib.change(folder.id, 1, action="delete")
    assert await lib.list_items(ROOT) == []
    with pytest.raises(Missing):
        await lib.content(first.id)
    with pytest.raises(Missing):
        await lib.change(sub.id, 2, action="restore")
    assert len(await lib.list_items(ROOT, trash=True)) == 1
    replacement = await lib.create(ROOT, "Research")
    with pytest.raises(Duplicate):
        await lib.change(folder.id, 2, action="restore")
    await lib.change(replacement.id, 1, name="Other")
    await lib.change(folder.id, 2, action="restore")
    assert (await lib.get(first.id)).version == 5
    await lib.change(folder.id, 3, action="delete")
    clock.advance(timedelta(days=29))
    cleaned = await lib.maintain(purge=True)
    assert cleaned == (0, 0)
    clock.advance(timedelta(days=1))
    cleaned = await lib.maintain(purge=True)
    assert cleaned == (3, 0)
    cleaned = await lib.maintain(purge=False)
    assert cleaned == (0, 0)
    clock.advance(timedelta(days=1))
    cleaned = await lib.maintain(purge=False)
    assert cleaned == (0, 2)
    assert await lib.list_items(ROOT, trash=True) == []


async def test_upload_resume_hash_quota_and_concurrent_dedup(libraries):
    lib, _, clock = libraries
    data = b"x" * PART_SIZE
    expected = sha256(data + b"xx").hexdigest()
    upload = await lib.begin(ROOT, "part.txt", PART_SIZE + 2, sha=expected)
    await lib.part(upload.id, 2, b"xx")
    with pytest.raises(Conflict):
        await lib.part(upload.id, 2, b"zz")
    with pytest.raises(Invalid):
        await lib.part(upload.id, 1, b"x")
    with pytest.raises(Conflict):
        await lib.prepare(upload.id)
    assert (await lib.status(upload.id)).received == {"2": sha256(b"xx").hexdigest()}
    await lib.part(upload.id, 1, data)
    await lib.part(upload.id, 1, data)
    digest = await lib.prepare(upload.id)
    item = await lib.publish(upload.id, digest)
    again = await lib.publish(upload.id, digest)
    assert again == item
    failed = await lib.begin(ROOT, "bad", 1, sha=expected)
    await lib.part(failed.id, 1, b"z")
    with pytest.raises(Invalid):
        await lib.prepare(failed.id)
    await lib.cancel(failed.id)
    with pytest.raises(Missing):
        await lib.status(failed.id)
    a, b = await asyncio.gather(put(lib, "one", b"same"), put(lib, "two", b"same"))
    _, blob = await lib.content(a.id)
    assert blob.refcount == 2
    assert (await lib.content(b.id))[1] == blob
    lib.quota = PART_SIZE + 6
    with pytest.raises(QuotaExceeded):
        await lib.begin(ROOT, "over", 1)
    zero = await put(lib, "empty", b"")
    assert (await lib.content(zero.id))[1].size == 0
    clock.advance(timedelta(days=2))
    with pytest.raises(Missing):
        await lib.status(upload.id)


async def test_all_operations_stay_in_owner_namespace(libraries):
    lib, other, clock = libraries
    file = await put(lib, "private", b"payload")
    _, blob = await lib.content(file.id)
    upload = await lib.begin(ROOT, "other", 9)
    folder = await lib.create(ROOT, "folder")
    with pytest.raises(Missing):
        await other.list_items(ROOT)
    assert await other.list_items(OTHER) == []
    with pytest.raises(Missing):
        await other.get(file.id)
    with pytest.raises(Missing):
        await other.create(OTHER, "new", parent=folder.id)
    with pytest.raises(Missing):
        await other.change(file.id, 1, name="bad")
    with pytest.raises(Missing):
        await other.versions(file.id)
    with pytest.raises(Missing):
        await other.content(file.id)
    with pytest.raises(Missing):
        await other.stream(blob, 0, 7)
    with pytest.raises(Missing):
        await other.part(upload.id, 1, b"bad")
    with pytest.raises(Missing):
        await other.publish(upload.id, blob.sha256)
    another = await put(other, "public", b"payload")
    with pytest.raises(Missing):
        await other.revert(another.id, file.current_version_id, 1)
    _, second = await other.content(another.id)
    assert second.storage_key != blob.storage_key
    assert second.refcount == 1
    await other.derive(another.id, another.current_version_id, preview=True)
    assert (await lib.content(file.id))[1].preview is None
    async with other.store.transaction(other.ctx) as tx:
        assert await tx.usage(clock.now()) == (7, 0)
        assert await tx.versions(file.id, None, 1) == []
        with pytest.raises(Missing):
            await tx.version(file.id, file.current_version_id)
    await other.change(another.id, 1, action="delete")
    clock.advance(timedelta(days=31))
    cleaned = await other.maintain(purge=True)
    assert cleaned == (1, 0)
    clock.advance(timedelta(days=1))
    cleaned = await other.maintain(purge=False)
    assert cleaned == (0, 1)
    _, same = await lib.content(file.id)
    data = await lib.stream(same, 0, 7)
    assert b"".join([part async for part in data]) == b"payload"


async def _storage_settings(owner: AsyncClient, other: AsyncClient, urls: DatabaseUrls) -> None:
    path, device, now = "/v1/library/storage", UUID(int=8900), SystemClock().now()
    before = await owner.get(path)
    assert before.status_code == 200 and "no-store" in before.headers["cache-control"]
    start = before.json()
    assert (start["supported"], start["copies"], start["hosts"]) == (True, 2, [])
    assert start["cached_bytes"] == start["bytes"] > 0 and start["waiting_files"] == 0
    with psycopg.connect(psycopg_url(urls.admin)) as conn:
        conn.execute(
            """INSERT INTO public.devices (id,owner_kind,owner_id,name,labels,projects,inventory,
                 inventory_hash,excluded,public_key,cert_serial,cert_expires_at,enrolled_at,
                 last_inventory_at,protocol_version,client_version)
               VALUES (%s,'user',%s,'Lab','{}','{}','{}',%s,'{}',%s,'c8900',%s,%s,%s,4,'0.3.5')""",
            (device, OWNER, b"h" * 32, device.bytes * 2, now + timedelta(days=9), now, now),
        )
    try:
        host = {"device_id": str(device), "folder": "/data/library", "max_bytes": 1 << 30}
        body = {"copies": 1, "cache_bytes": 1 << 30, "hosts": [host]}
        assert (await other.put(path, json=body)).status_code == 404
        for bad in (
            {**body, "copies": 4},
            {**body, "cache_bytes": 1},
            {**body, "hosts": [{**host, "folder": "relative"}]},
            {**body, "hosts": [{**host, "max_bytes": 5}]},
            {**body, "hosts": [{**host, "role": "spare"}]},
            {**body, "hosts": [{**host, "role": "main"}, {**host, "role": "main"}]},
        ):
            assert (await owner.put(path, json=bad)).status_code == 422
        saved = await owner.put(path, json=body)
        assert saved.status_code == 200, saved.text
        now_kept = saved.json()
        assert now_kept["hosts"] == [
            {
                **host, "role": "backup", "used_bytes": 0, "files": 0, "online": False,
                "error": None,
            }
        ]  # fmt: skip
        # Without a word about its duty a device keeps the one it has.
        for role, sent in (
            ("main", {"role": "main"}),
            ("main", {}),
            ("backup", {"role": "backup"}),
        ):
            again = await owner.put(path, json={**body, "hosts": [{**host, **sent}]})
            assert again.json()["hosts"][0]["role"] == role
        assert now_kept["waiting_files"] == now_kept["files"] > 0
        assert (await owner.get(path)).json()["copies"] == 1
        assert (await other.get(path)).json()["hosts"] == []
        # Devices add to what the library may hold; the server's own share is only a cache.
        assert (await owner.get("/v1/library/overview")).json()["quota"] == 1 << 30
        cleared = await owner.put(path, json={**body, "hosts": []})
        assert cleared.json()["hosts"] == [] and cleared.json()["waiting_files"] == 0
    finally:
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            conn.execute("DELETE FROM public.devices WHERE id=%s", (device,))
            conn.execute("DELETE FROM public.library_storage WHERE owner_id=%s", (OWNER,))


@pytest.mark.integration
async def test_gateway_library(
    library_db: Database, migrated_database: DatabaseUrls, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, SystemClock())
    origin = "https://library.example.test"
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=4,
            features=frozenset({"m1", "m2", "m3", "m4"}),
            storage_path=tmp_path / "storage",
            library_quota_bytes=96,
            secrets_dir=secrets,
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.244", 12345))
    auth = PostgresAuthStore(library_db)

    async def login(client: AsyncClient, uid: UUID) -> dict[str, str]:
        account = await auth.user_by_id(uid)
        assert account is not None
        password = "synthetic library test"
        digest = await app.state.password_hasher.hash_new(
            password, username=account.username, email=account.email
        )
        await auth.update_user(uid, {"password_hash": digest})
        result = await client.post(
            "/v1/auth/login", json={"login": account.username, "password": password}
        )
        assert result.status_code == 200
        return {CSRF_HEADER: result.json()["csrf_token"]}

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url=origin) as owner,
        AsyncClient(transport=transport, base_url=origin) as other,
    ):
        async with asyncio.timeout(10):
            while await app.state.databases.get() is None:
                await asyncio.sleep(0.01)

        api = "/v1/library"
        overview = api + "/overview"
        assert (await owner.get(overview)).status_code == 401
        uploads = "/v1/uploads"
        uid = str(UUID7Source()())
        auth_body = {"scope_id": ROOT, "name": "Reports"}
        for method, path in (
            ("GET", api + "?scope_id=" + ROOT),
            ("POST", api),
            ("GET", api + "/" + uid),
            ("PATCH", api + "/" + uid),
            ("DELETE", api + "/" + uid + "?version=1"),
            ("POST", api + "/" + uid + "/restore"),
            ("GET", api + "/" + uid + "/content"),
            ("GET", api + "/" + uid + "/copies"),
            ("GET", api + "/" + uid + "/versions"),
            ("POST", api + "/" + uid + "/versions/" + uid + "/restore"),
            ("POST", uploads),
            ("GET", uploads + "/" + uid),
            ("DELETE", uploads + "/" + uid),
            ("PUT", uploads + "/" + uid + "/parts/1"),
            ("POST", uploads + "/" + uid + "/complete"),
            ("GET", api + "/storage"),
            ("PUT", api + "/storage"),
        ):
            refused = await owner.request(method, path)
            assert refused.status_code == 401, (path, refused.text)
        headers = await login(owner, OWNER)
        strangers = await login(other, STRANGER)
        csrf = await owner.post(api, json=auth_body)
        assert csrf.status_code == 403
        owner.headers.update(headers)
        other.headers.update(strangers)
        created = await owner.post(api, json=auth_body)
        assert created.status_code == 201, created.text
        parent = created.json()["id"]
        duplicate = await owner.post(api, json=auth_body)
        assert duplicate.status_code == 409
        bad = await owner.post(api, json={**auth_body, "name": "../secret"})
        assert bad.status_code == 422
        target = await owner.patch(api + "/" + parent, json={"name": "Reviewed", "version": 1})
        assert target.json()["version"] == 2
        link = await owner.post(
            api, json={**auth_body, "kind": "link", "url": "javascript:alert(1)"}
        )
        assert link.status_code == 422
        bad_scope = await other.get(api, params={"scope_id": ROOT})
        assert bad_scope.status_code == 404
        content = b"<svg><text>sample</text></svg>"
        digest = sha256(content).hexdigest()
        body = {
            "scope_id": ROOT,
            "name": "report.txt",
            "size": len(content),
            "expected_sha256": digest,
            "parent_id": parent,
        }
        key = {"Idempotency-Key": str(UUID7Source()())}
        start = await owner.post(uploads, json=body, headers=key)
        assert start.status_code == 201, start.text
        repeated = await owner.post(uploads, json=body, headers=key)
        assert repeated.json() == start.json()
        path = uploads + "/" + start.json()["id"]
        over = await owner.post(uploads, json={**body, "name": "huge", "size": 94})
        assert over.status_code == 413 and over.json()["error"]["code"] == "quota_exceeded"
        for method, suffix in (
            ("GET", ""),
            ("DELETE", ""),
            ("PUT", "/parts/1"),
            ("POST", "/complete"),
        ):
            denied = await other.request(method, path + suffix)
            assert denied.status_code == 404, denied.text
        missing = await owner.post(path + "/complete")
        assert missing.status_code == 409
        part = path + "/parts/1"
        oversized = await owner.put(part, content=content + b"!")
        assert oversized.status_code == 413
        corrupt = await owner.put(part, content=content, headers={"X-Part-SHA256": "0" * 64})
        assert corrupt.status_code == 422
        for _ in range(2):
            stored = await owner.put(part, content=content, headers={"X-Part-SHA256": digest})
            assert stored.json()["sha256"] == digest
        status = await owner.get(path)
        assert status.json()["received"] == {"1": digest}
        confirm = {"Idempotency-Key": str(UUID7Source()())}
        result = await owner.post(path + "/complete", headers=confirm)
        assert result.status_code == 200, result.text
        replay = await owner.post(path + "/complete", headers=confirm)
        assert replay.json() == result.json()
        file = api + "/" + result.json()["id"]
        rev = result.json()["current_version_id"]
        listing = await owner.get(overview)
        assert listing.status_code == 200
        assert "no-store" in listing.headers["cache-control"]
        assert listing.json()["files"] == 1
        assert listing.json()["items"][0]["path"] == "Reviewed / report.txt"
        assert listing.json()["items"][0]["version_id"] == rev
        assert (await other.get(overview)).json()["items"] == []
        assert (await owner.get(overview, params={"source": "forged"})).status_code == 422
        spaces = (await owner.get("/v1/workspaces")).json()
        params = {"workspace_id": spaces[0]["id"]}
        filtered = (await owner.get(overview, params=params)).json()
        assert filtered["items"] == [] and filtered["stored"] is None and filtered["quota"] is None
        assert (await other.get(overview, params=params)).status_code == 404
        for method, suffix in (
            ("GET", ""),
            ("GET", "/versions"),
            ("GET", "/content"),
            ("GET", "/copies"),
            ("PATCH", ""),
            ("DELETE", "?version=1"),
            ("POST", "/restore"),
            ("POST", "/versions/" + rev + "/restore"),
        ):
            denied = await other.request(method, file + suffix, json={"version": 1})
            assert denied.status_code == 404, denied.text
        by_hash = await other.get(api + "/" + digest + "/content")
        assert by_hash.status_code == 404
        get = await owner.get(file + "/content")
        assert get.content == content
        assert get.headers["content-type"] == "image/svg+xml"
        assert get.headers["x-content-type-options"] == "nosniff"
        assert get.headers["content-disposition"].startswith("attachment")
        # The name decides what may be shown in place; everything else still downloads.
        plain = await owner.get(file + "/content", params={"inline": True})
        assert plain.headers["content-disposition"].startswith("attachment")
        named = await owner.post(
            uploads, json={"scope_id": ROOT, "name": "图.svg", "size": len(content)}
        )
        slot = uploads + "/" + named.json()["id"]
        assert (await owner.put(slot + "/parts/1", content=content)).is_success
        picture = api + "/" + (await owner.post(slot + "/complete", json={})).json()["id"]
        shown = await owner.get(picture + "/content", params={"inline": True})
        assert shown.headers["content-disposition"].startswith("inline; filename*")
        assert shown.headers["content-type"] == "image/svg+xml"
        assert "sandbox" in shown.headers["content-security-policy"]
        assert (await owner.get(picture + "/copies")).json() == []
        assert (await owner.delete(picture + "?version=1")).status_code == 204
        partial = await owner.get(file + "/content", headers={"Range": "bytes=2-4"})
        assert partial.status_code == 206 and partial.content == content[2:5]
        assert partial.headers["content-range"] == f"bytes 2-4/{len(content)}"
        bad_range = await owner.get(file + "/content", headers={"Range": "bytes=90-"})
        assert bad_range.status_code == 416
        assert bad_range.headers["content-range"] == f"bytes */{len(content)}"
        restored = await owner.post(file + "/versions/" + rev + "/restore", json={"version": 1})
        assert restored.json()["version"] == 2
        versions = await owner.get(file + "/versions", params={"limit": 1})
        assert versions.json()["next_cursor"] == restored.json()["current_version_id"]
        stale = await owner.delete(file + "?version=1")
        assert stale.status_code == 409
        deleted = await owner.delete(file + "?version=2")
        assert deleted.status_code == 204
        unavailable = await owner.get(file + "/content")
        assert unavailable.status_code == 404
        recovered = await owner.post(file + "/restore", json={"version": 3, "parent_id": None})
        assert recovered.json()["version"] == 4 and recovered.json()["parent_id"] is None
        page = await owner.get(api, params={"scope_id": ROOT})
        assert {i["name"] for i in page.json()["items"]} == {"Reviewed", "report.txt"}
        pending = await owner.post(uploads, json={**body, "name": "cancel"})
        cancelled = await owner.delete(uploads + "/" + pending.json()["id"])
        assert cancelled.status_code == 204

        project = await owner.post(
            "/v1/scopes",
            json={"parent": spaces[0]["scope_id"], "kind": "project", "slug": "papers"},
        )
        assert project.status_code == 201
        scope = project.json()["id"]
        created = await owner.post(
            uploads, json={"scope_id": scope, "name": "owned.txt", "size": 4}
        )
        assert created.status_code == 201
        upload = uploads + "/" + created.json()["id"]
        assert (await owner.put(upload + "/parts/1", content=b"data")).is_success
        assert (await owner.post(upload + "/complete", json={})).is_success
        scoped = (await owner.get(overview, params=params)).json()
        assert [r["path"] for r in scoped["items"]] == ["owned.txt"]
        assert scoped["size"] == 4 and scoped["items"][0]["scope_id"] == scope
        assert (await owner.get(overview, params={"workspace_id": spaces[1]["id"]})).json()[
            "files"
        ] == 0
        assert (await other.get(overview)).json()["files"] == 0

        await _storage_settings(owner, other, migrated_database)

        verified = await owner.post("/v1/auth/step-up", json={"password": "synthetic library test"})
        assert verified.status_code == 204
        issued = await owner.post(
            "/v1/tokens",
            headers={CSRF_HEADER: verified.headers[CSRF_HEADER]},
            json={
                "name": "Scoped library",
                "expires_at": (SystemClock().now() + timedelta(minutes=10)).isoformat(),
                "grants": [{"scope_pattern": ROOT, "ops": ["library.read"]}],
            },
        )
        assert issued.status_code == 201
        bearer = {"Authorization": "Bearer " + issued.json()["token"]}
        assert (await owner.get(api, params={"scope_id": ROOT}, headers=bearer)).status_code == 200
        assert (await owner.get(overview, headers=bearer)).status_code == 401

        # Live documents have two grants of their own, for the scope they lie in.
        docs = "/v1/documents"
        note = {"scope_id": ROOT, "name": "Draft", "format": "markdown", "text": "one"}
        assert (await other.post(docs, json=note)).status_code == 404
        owner.headers[CSRF_HEADER] = verified.headers[CSRF_HEADER]
        made = await owner.post(docs, json=note)
        assert made.status_code == 201, made.text
        doc = f"{docs}/{made.json()['id']}"

        async def token(scope: str, *ops: str) -> AsyncClient:
            reply = await owner.post(
                "/v1/tokens",
                headers={CSRF_HEADER: verified.headers[CSRF_HEADER]},
                json={
                    "name": "Documents " + "-".join(ops) + scope[-8:],
                    "expires_at": (SystemClock().now() + timedelta(minutes=10)).isoformat(),
                    "grants": [{"scope_pattern": scope, "ops": list(ops)}],
                },
            )
            assert reply.status_code == 201, reply.text
            head = {"Authorization": "Bearer " + reply.json()["token"]}
            return AsyncClient(transport=transport, base_url=origin, headers=head)

        async with (
            await token(ROOT, "documents.read") as reader,
            await token(ROOT, "documents.read", "documents.write") as writer,
            await token(ROOT, "library.read", "library.write") as saved,
            await token(scope, "documents.read", "documents.write") as elsewhere,
        ):
            listed = await reader.get(docs, params={"scope_id": ROOT})
            assert [d["name"] for d in listed.json()["items"]] == ["Draft.md"]
            seen = await reader.get(doc + "/text")
            assert seen.json()["text"] == "one"
            change = {"seq": seen.json()["seq"], "text": "two"}
            for refused in (reader, saved, elsewhere):
                assert (await refused.post(docs, json=note)).status_code == 403
                assert (await refused.put(doc + "/text", json=change)).status_code == 403
                assert (await refused.post(doc + "/snapshot")).status_code == 403
            for refused in (saved, elsewhere):
                assert (await refused.get(docs, params={"scope_id": ROOT})).status_code == 403
                assert (await refused.get(doc)).status_code == 403
                assert (await refused.get(doc + "/text")).status_code == 403
            written = await writer.put(doc + "/text", json=change)
            assert written.status_code == 200, written.text
            assert (await reader.get(doc + "/text")).json()["text"] == "two"
            # Nothing is overwritten that the writer has not read.
            assert (await writer.put(doc + "/text", json=change)).status_code == 409
        assert (await other.get(doc + "/text")).status_code == 404
        assert (await other.put(doc + "/text", json=change)).status_code == 404


@pytest.mark.integration
async def test_worker_extracts_previews_and_purges_only_after_deadlines(
    library_db: Database, tmp_path: Path
) -> None:
    clock = FakeClock(SystemClock().now())
    config = Settings(storage_path=tmp_path)
    lib = Library(
        PostgresLibraryStore(library_db, clock),
        LocalBlobs(tmp_path),
        Staging(tmp_path),
        TenantContext(OWNER),
        clock,
        UUID7Source(clock),
        config.library_quota_bytes,
    )
    worker = library_worker(library_db, config, clock)

    async def drain() -> None:
        for _ in range(12):
            if not await worker.run_once():
                return
        pytest.fail("Library job queue failed to drain")

    item = await put(lib, "reading.md", b"indexed material")
    await drain()
    _, blob = await lib.content(item.id)
    assert blob.preview == "indexed material" and blob.extracted
    assert await lib.list_items(ROOT, search="material") == [item]
    await lib.change(item.id, 1, action="delete")
    clock.advance(timedelta(days=32))
    await drain()
    async with lib.store.transaction(lib.ctx) as tx:
        assert await tx.blob(blob.sha256) is not None
        with pytest.raises(Missing):
            await tx.item(item.id)
    clock.advance(timedelta(days=2))
    await drain()
    async with lib.store.transaction(lib.ctx) as tx:
        assert await tx.blob(blob.sha256) is None
    assert not (tmp_path / blob.storage_key).exists()


@pytest.mark.integration
async def test_library_listing_budget(library_db: Database, tmp_path: Path) -> None:
    clock = SystemClock()
    ids = UUID7Source(clock)
    lib = Library(
        PostgresLibraryStore(library_db, clock),
        LocalBlobs(tmp_path),
        Staging(tmp_path),
        TenantContext(OWNER),
        clock,
        ids,
        1024,
    )
    await lib.list_items(ROOT)
    async with library_db.tenant_transaction(lib.ctx) as conn:
        await conn.execute(
            """
            INSERT INTO public.library_items
            (owner_kind,owner_id,id,scope_id,name,kind,tags,trust,provenance,version,created_at,updated_at)
            SELECT 'user',$1,entry,$2,entry::text,'folder','{}','untrusted','{}',1,$3,$3
            FROM unnest($4::uuid[]) AS entry
        """,
            OWNER,
            ROOT,
            clock.now(),
            [ids() for _ in range(1000)],
        )
    start = perf_counter()
    rows = await lib.list_items(ROOT, limit=1000)
    elapsed = (perf_counter() - start) * 1000
    budget = json.loads(
        (Path(__file__).resolve().parents[2] / "bench/budgets.json").read_text("utf8")
    )["library"]
    assert len(rows) == 1000 and elapsed < budget["list_1000_ms"]
    print(f"1000 library items in {elapsed:.1f}ms")
