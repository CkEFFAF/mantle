"""Shared in-memory/PostgreSQL tests and a real gateway with a synthetic model."""

import asyncio
import json
from datetime import timedelta
from uuid import UUID

import pytest
from httpx2 import AsyncClient
from pycrdt import Doc, Text, XmlElement, XmlFragment, XmlText
from test_group_store import group_db as group_db
from test_library import ROOT, put
from test_library import libraries as libraries
from test_library import library_db as library_db
from test_realtime_socket import USERS, _gateway, _login_users
from test_realtime_socket import users as users

from mantle.auth.sessions import CSRF_HEADER
from mantle.files.comment_targets import (
    CellSelection,
    DocumentTarget,
    LibraryTarget,
    PdfSelection,
    TextSelection,
    YSelection,
)
from mantle.files.comments import Comments
from mantle.files.documents import Documents
from mantle.files.relative import visible
from mantle.gateway.model_router import RouterCaller
from mantle.runtime.model import ModelPiece, ModelReply
from mantle.substrate.library_protocol import Conflict, Invalid, Missing


def target(item):
    return LibraryTarget(library_item=item.id, version=item.current_version_id)


async def download(lib, item):
    _, blob = await lib.content(item.id)
    return b"".join([chunk async for chunk in await lib.stream(blob, 0, blob.size)])


async def apply(service, row, action, **kwargs):
    commit = await service.prepare_change(row.id, row.version, action, **kwargs)
    return await commit(None)


async def test_thread_ownership_versioned_write_and_deletion(libraries):
    lib, other, clock = libraries
    service, foreign = Comments(lib), Comments(other)
    text = "🚲河边 雨量 mm"
    raw = b"\xef\xbb\xbf" + text.encode()
    item = await put(lib, "rain.txt", raw)
    t = target(item)
    anchor = TextSelection(kind="text", start=4, quote="雨量")
    root = await service.create(t, "建议改写", anchor)
    reply = await service.create(t, "补全", None, thread_root=root.id, replacement="降水量")
    assert reply.anchor == root.anchor and reply.trust == "untrusted"
    with pytest.raises(Missing):
        await foreign.list(t, None, 20)
    with pytest.raises(Missing):
        await foreign.create(t, "other", anchor)
    with pytest.raises(Missing):
        await apply(foreign, reply, "accept", revision=str(t.version), start=4)
    event = service._event(root, "created", await service.sources.load(t, text=False))
    async with other.store.transaction(other.ctx) as tx:
        assert not await tx.comments(root.target_key, None, 10)
        assert await tx.pending_device_acceptance(root.id) is None
        await tx.finish_comment_bot(root.id, False)
        with pytest.raises(Conflict):
            await tx.reserve_device_acceptance(reply)
        with pytest.raises(Missing):
            await tx.comment(root.id)
    for operation in ("insert", "delete"):
        with pytest.raises(Conflict):
            async with other.store.transaction(other.ctx, write=True) as tx:
                if operation == "insert":
                    await tx.save_comment(root, event)
                else:
                    await tx.delete_comment(root, event)
    assert (await service.list(t, root.id, 10))[1][0].row == reply
    unrelated = await put(lib, "other.txt", raw)
    with pytest.raises(Missing):
        await service.create(target(unrelated), "different", None, thread_root=root.id)
    with pytest.raises(Missing):
        await service.create(t, "nested", None, thread_root=reply.id)
    with pytest.raises(Invalid):
        await service.create(t, "spoof", None)
    with pytest.raises(Conflict):
        await service.create(t, "bad", anchor.model_copy(update={"start": 1}))
    edited = await apply(service, root, "edit", body="修改")
    with pytest.raises(Conflict):
        await apply(service, root, "resolve")
    with pytest.raises(Conflict):
        await apply(service, reply, "accept", revision=str(t.version), start=5)
    first = await service.prepare_change(reply.id, 1, "accept", revision=str(t.version), start=4)
    second = await service.prepare_change(reply.id, 1, "accept", revision=str(t.version), start=4)
    results = await asyncio.gather(first(None), second(None), return_exceptions=True)
    assert sum(isinstance(row, Conflict) for row in results) == 1
    assert (await service.read(reply.id))[0].status == "accepted"
    assert (await download(lib, item)) == b"\xef\xbb\xbf" + "🚲河边 降水量 mm".encode()
    assert len(await lib.versions(item.id)) == 2
    closed = await apply(service, edited, "resolve")
    with pytest.raises(Conflict):
        await service.create(t, "too late", None, thread_root=root.id)
    await apply(service, closed, "delete")
    assert not (await service.list(t, None, 10))[1]
    root = await service.create(t, "keep", anchor)
    await lib.change(item.id, 2, action="delete")
    with pytest.raises(Missing):
        await service.read(root.id)
    clock.advance(timedelta(days=31))
    await lib.maintain(purge=True)
    with pytest.raises(Missing):
        await service.read(root.id)


async def test_relocation_fuzzy_is_display_only_and_no_overwrite(libraries):
    lib, _, _ = libraries
    service = Comments(lib)
    item = await put(lib, "notes.txt", b"pre bridgework post")
    row = await service.create(
        target(item),
        "fix",
        TextSelection(kind="text", start=4, quote="bridgework"),
        replacement="text",
    )
    plan = await service.prepare_change(
        row.id, 1, "accept", revision=str(item.current_version_id), start=4
    )
    moved = await put(lib, item.name, b"line\npre bridgework post", item=item.id, expected=1)
    with pytest.raises(Conflict):
        await plan(None)
    found = (await service.list(target(moved), None, 10))[1][0]
    assert found.can_accept and found.location.start == 9
    assert not (await service.list(target(item), None, 10))[1][0].can_accept
    fuzzy = await put(lib, item.name, b"pre bridgxwork post", item=item.id, expected=2)
    found = (await service.list(target(fuzzy), None, 10))[1][0]
    assert found.location.distance == 1 and not found.can_accept
    with pytest.raises(Conflict):
        await apply(service, row, "accept", revision=str(fuzzy.current_version_id), start=4)
    gone = await put(lib, item.name, b"deleted", item=item.id, expected=3)
    found = (await service.list(target(gone), None, 10))[1][0]
    assert (
        not found.location
        and found.row.status == "orphaned"
        and found.row.anchor["quote"] == "bridgework"
    )
    assert (await apply(service, row, "reject")).status == "rejected"


@pytest.mark.parametrize("rich", [True, False])
async def test_atomic_yjs_accept_and_server_snapshot(libraries, rich):
    lib, _, _ = libraries
    service = Comments(lib)
    docs = Documents(lib)
    item, _ = await docs.publish(
        await docs.create(ROOT, "Observation", "richtext" if rich else "markdown")
    )
    body = "🚲河边 雨量 mm"
    if rich:
        txt = XmlText(body)
        doc = Doc({"body": XmlFragment([XmlElement("paragraph", {}, [txt])])}, client_id=14)
        txt.format(0, len(body.encode()), {"strong": {}})
    else:
        doc = Doc({"body": Text(body)}, client_id=14)
    await docs.update(item.id, doc.get_update())
    t = DocumentTarget(document_id=item.id)
    anchor = YSelection(
        kind="yjs",
        start=4,
        quote="雨量",
        seq=1,
        start_rel="AA4HAA==" if rich else "AA4FAA==",
        end_rel="AA4IQQ==" if rich else "AA4GQQ==",
    )
    with pytest.raises(Conflict):
        await service.create(
            t, "bad relative position", anchor.model_copy(update={"start_rel": "AAECAA=="})
        )
    row = await service.create(t, "replace", anchor, replacement="降水🧪")
    with pytest.raises(Conflict):
        await apply(service, row, "accept", revision="0", start=4)
    with pytest.raises(Invalid):
        await service.create(t, "wrong", TextSelection(kind="text", start=4, quote="雨量"))
    with pytest.raises(Conflict):
        await service.create(
            target(item), "wrong", TextSelection(kind="text", start=4, quote="雨量")
        )
    accepted = await apply(service, row, "accept", revision="1", start=4)
    assert accepted.status == "accepted" and accepted.version == 2
    recovered = (await docs.get(item.id))[1]
    assert recovered.seq == recovered.snapshot_seq == 2
    assert visible(recovered) == "🚲河边 降水🧪 mm"
    raw = await download(lib, item)
    if rich:
        nodes = json.loads(raw)["body"]["content"][0]["content"]
        assert all(n["marks"] == [{"type": "strong"}] for n in nodes)
        assert "".join(n["text"] for n in nodes) == visible(recovered)
    else:
        assert raw.decode() == visible(recovered)
    with pytest.raises(Conflict):
        await apply(service, row, "accept", revision="1", start=4)
    assert len(await lib.versions(item.id)) == 2


async def test_binary_locations_bind_to_the_selected_version(libraries):
    lib, _, _ = libraries
    service = Comments(lib)
    for name, anchor in [
        ("one.pdf", PdfSelection(kind="pdf", page=2, x=0.1, y=0.1, width=0.25, height=0.6)),
        (
            "two.xlsx",
            CellSelection(kind="cells", sheet="数据", row=1, column=2, end_row=3, end_column=4),
        ),
    ]:
        header = b"%PDF-1.7" if name.endswith(".pdf") else b"PK\x03\x04"
        item = await put(lib, name, header + b"binary")
        t = target(item)
        row = await service.create(t, "check", anchor)
        assert (await service.list(t, None, 10))[1][0].row == row
        with pytest.raises(Invalid):
            await service.create(t, "no", anchor, replacement="text")
        new = await put(lib, name, header + b"next", item=item.id, expected=1)
        assert (await service.list(target(new), None, 10))[1][0].row.status == "orphaned"
        assert (await service.list(t, None, 10))[1][0].row.status == "open"


@pytest.mark.integration
async def test_comments_http_replay_authorization_bot_and_explicit_acceptance(
    migrated_database, users, tmp_path, monkeypatch
):
    from mantle.core.tenancy import TenantContext
    from mantle.files.service import Library
    from mantle.substrate.library import PostgresLibraryStore

    calls = []

    async def model(self, ctx, call):
        calls.append(call)
        yield ModelPiece(
            "done",
            reply=ModelReply(
                json.dumps({"body": "Units", "replacement": "rainfall"}), (), "scripted"
            ),
        )

    monkeypatch.setattr(RouterCaller, "stream", model)
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as server,
    ):
        base, app = server
        path = "/v1/comments"
        owner_id = next(iter(USERS))
        owner, other = await _login_users(migrated_database, server, http)
        h = {"Cookie": owner.cookie, CSRF_HEADER: owner.csrf}
        stranger = {"Cookie": other.cookie, CSRF_HEADER: other.csrf}
        state = app.state
        database = await state.databases.get()
        service = Library(
            PostgresLibraryStore(database, state.library_clock),
            state.library_objects,
            state.library_staging,
            TenantContext(owner_id),
            state.library_clock,
            state.library_ids,
            state.library_quota,
        )
        upload = await service.begin(f"user:{owner_id}", "readme.txt", len(b"pre rain post"))
        await service.part(upload.id, 1, b"pre rain post")
        file = await service.publish(upload.id, await service.prepare(upload.id))
        query = {"target": f"library:{file.id}", "version": str(file.current_version_id)}
        body = {
            "target": {"library_item": str(file.id), "version": str(file.current_version_id)},
            "anchor": {"kind": "text", "start": 4, "quote": "rain"},
            "body": "Use scientific terminology",
        }
        assert (await http.get(base + path, params=query)).status_code == 401
        assert (await http.get(base + path, params=query, headers=stranger)).status_code == 404
        assert (await http.get(base + path, params={"target": "bad"}, headers=h)).status_code == 422
        assert (await http.post(base + path, json=body)).status_code == 401
        assert (
            await http.post(base + path, json=body, headers={"Cookie": owner.cookie})
        ).status_code == 403
        assert (await http.post(base + path, json=body, headers=stranger)).status_code == 404
        for extra in (
            {"author_kind": "bot"},
            {"status": "accepted"},
            {"body": "  "},
            {"target": {}},
            {"anchor": {"kind": "pdf", "x": 2}},
        ):
            assert (
                await http.post(base + path, json={**body, **extra}, headers=h)
            ).status_code == 422
        bot = await owner.post(
            "/v1/bots",
            {"template": "general", "name": "Editor", "slug": "editor"},
            key=UUID(int=101),
        )
        assert (
            await http.post(base + path, json={**body, "bot_id": str(UUID(int=404))}, headers=h)
        ).status_code == 404
        ask = {**body, "bot_id": bot["id"]}
        root = await owner.post(path, ask, key=UUID(int=102))
        assert await owner.post(path, ask, key=UUID(int=102)) == root
        assert set(root) == {"id", "version", "status"}
        async with asyncio.timeout(15):
            while True:
                listing = await http.get(base + path, params=query, headers=h)
                assert listing.status_code == 200
                payload = listing.json()
                if len(payload["items"]) == 2:
                    break
                await asyncio.sleep(0.08)
        comment, suggestion = payload["items"]
        assert comment["bot_status"] == "replied"
        assert (await http.get(base + path, params={**query, "limit": 1}, headers=h)).json()[
            "items"
        ][0]["bot_status"] == "replied"
        assert suggestion["thread_root"] == comment["id"] == root["id"]
        assert suggestion["kind"] == "suggestion" and suggestion["author_id"] == bot["id"]
        assert suggestion["replacement"] == "rainfall" and suggestion["trust"] == "untrusted"
        assert suggestion["can_accept"] and suggestion["start"] == 4
        assert len(calls) == 1 and not calls[0].tools
        prompt = calls[0].messages[-1]
        assert (
            prompt.trust == "untrusted"
            and json.loads(prompt.content)["untrusted"]["prefix"] == "pre "
        )
        assert await download(service, file) == b"pre rain post"
        accept = {"version": 1, "revision": payload["revision"], "start": 4}
        key = path + "/" + root["id"]
        child = path + "/" + suggestion["id"]
        for verb, link, content in [
            ("POST", key + "/resolve", {"version": 1}),
            ("POST", child + "/reject", {"version": 1}),
            ("POST", child + "/accept", accept),
            ("PATCH", key, {"version": 1, "body": "edit"}),
            ("DELETE", key + "?version=1", None),
        ]:
            assert (await http.request(verb, base + link, json=content)).status_code == 401
            assert (
                await http.request(verb, base + link, json=content, headers=stranger)
            ).status_code == 404
            assert (
                await http.request(
                    verb, base + link, json=content, headers={"Cookie": owner.cookie}
                )
            ).status_code == 403
        assert (
            await http.patch(base + child, json={"version": 1, "body": "forge"}, headers=h)
        ).status_code == 404
        approved = await owner.post(child + "/accept", accept, key=UUID(int=104))
        assert approved["status"] == "accepted"
        assert approved == await owner.post(child + "/accept", accept, key=UUID(int=104))
        assert (
            len(await service.versions(file.id)) == 2
            and await download(service, file) == b"pre rainfall post"
        )
        assert (
            await http.post(base + child + "/reject", json={"version": 1}, headers=h)
        ).status_code == 409
        revised = await http.patch(base + key, headers=h, json={"version": 1, "body": "ok"})
        assert revised.status_code == 200 and revised.json()["version"] == 2
        assert (await owner.post(key + "/resolve", {"version": 2}))["status"] == "resolved"
        deletion = {**h, "Idempotency-Key": str(UUID(int=106))}
        deleted = await http.delete(base + key + "?version=3", headers=deletion)
        assert deleted.status_code == 204
        replay = await http.delete(base + key + "?version=3", headers=deletion)
        assert replay.status_code == 204 and replay.headers["Idempotent-Replayed"] == "true"
        assert await owner.post(child + "/accept", accept, key=UUID(int=104)) == approved
        mismatch = await http.delete(base + key + "?version=4", headers=deletion)
        assert mismatch.status_code == 422
        assert (await http.get(base + path, params=query, headers=h)).json()["items"] == []
        no = await owner.post(path, {**body, "replacement": "snow"}, key=UUID(int=105))
        assert (await owner.post(path + "/" + no["id"] + "/reject", {"version": 1}))[
            "status"
        ] == "rejected"

        # Change the revision while the model is in flight.
        entered = asyncio.Event()
        release = asyncio.Event()

        async def slow_model(self, ctx, call):
            entered.set()
            await release.wait()
            async for piece in model(self, ctx, call):
                yield piece

        monkeypatch.setattr(RouterCaller, "stream", slow_model)
        stale = await owner.post(
            path,
            {
                **ask,
                "target": {
                    **body["target"],
                    "version": str((await service.get(file.id)).current_version_id),
                },
            },
            key=UUID(int=107),
        )
        try:
            await asyncio.wait_for(entered.wait(), 10)
            await put(service, file.name, b"changed again", item=file.id, expected=2)
        finally:
            release.set()
        async with asyncio.timeout(10):
            while True:
                current = (
                    await http.get(base + path, params={"target": query["target"]}, headers=h)
                ).json()["items"]
                if (
                    next(entry for entry in current if entry["id"] == stale["id"])["bot_status"]
                    == "cancelled"
                ):
                    break
                await asyncio.sleep(0.1)
        assert not any(entry["thread_root"] == stale["id"] for entry in current)


async def test_formats_cannot_be_swapped(libraries):
    lib, _, _ = libraries
    service = Comments(lib)
    text = TextSelection(kind="text", quote="foo", start=0)
    pdf = PdfSelection(kind="pdf", page=1, x=0, y=0, width=1, height=1)
    cells = CellSelection(kind="cells", sheet="s", row=1, column=1, end_row=1, end_column=1)
    for name, content, invalid in [
        ("plain.txt", b"foo", [pdf, cells]),
        ("bogus.pdf", b"foo", [pdf, cells, text]),
        ("binary.pdf", b"%PDF-1.7 foo", [text, cells]),
        ("renamed.txt", b"%PDF-1.7 foo", [text, pdf]),
        ("stats.csv", b"foo,bar", [text, pdf]),
    ]:
        item = await put(lib, name, content)
        for selection in invalid:
            with pytest.raises(Invalid):
                await service.create(target(item), "bad", selection)
    item = await put(lib, "notes.txt", b"foo")
    row = await service.create(target(item), "change", text, replacement="bar")
    moved = await put(lib, item.name, b"%PDF-1.7 foo", item=item.id, expected=1)
    with pytest.raises(Conflict):
        await apply(service, row, "accept", revision=str(moved.current_version_id), start=9)


async def test_yjs_identity_survives_boundary_edits_and_never_retargets_a_copy(libraries):
    lib, _, _ = libraries
    service = Comments(lib)
    docs = Documents(lib)
    item, _ = await docs.publish(await docs.create(ROOT, "Twin", "markdown"))
    # Same quote and identical surrounding 32-character windows.
    block = "a" * 32 + "rain" + "b" * 32
    text = Text(block * 2)
    doc = Doc({"body": text}, client_id=14)
    await docs.update(item.id, doc.get_update())
    t = DocumentTarget(document_id=item.id)
    anchor = YSelection(
        kind="yjs", seq=1, start=32, quote="rain", start_rel="AA4gAA==", end_rel="AA4jQQ=="
    )
    row = await service.create(t, "fix", anchor, replacement="snow")
    text.insert(36, "!")
    text.insert(32, "🚲")
    await docs.update(item.id, doc.get_update())
    found = (await service.list(t, None, 10))[1][0]
    assert found.can_accept and found.location.start == 33
    text.insert(38, "!")
    await docs.update(item.id, doc.get_update())
    changed = (await service.list(t, None, 10))[1][0]
    assert changed.location.start == 33 and changed.location.end == 38
    assert changed.row.status == "open" and not changed.can_accept
    with pytest.raises(Conflict):
        await apply(service, row, "accept", revision="3", start=33)
    del text[36:41]
    await docs.update(item.id, doc.get_update())
    found = (await service.list(t, None, 10))[1][0]
    assert not found.can_accept and found.row.status == "orphaned"
    with pytest.raises(Conflict):
        await apply(service, row, "accept", revision="4", start=str(text).index("rain"))
    assert visible((await docs.get(item.id))[1]) == str(text)
