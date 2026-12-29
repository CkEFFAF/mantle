"""Exercise the actual records service, tenant SQL and SDK through the in-process ASGI app."""

from dataclasses import replace
from unittest.mock import AsyncMock
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID

import mantle_sdk as sdk
import pytest
from test_group_store import group_db as group_db
from test_research_lookup_http import _token
from test_research_store import ME, NOW, SCOPE, THEM, uid
from test_research_store import archive_db as archive_db

from mantle.gateway.routes import research_records, research_sync
from mantle.research.archive import Archive
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_protocol import Idea, InvalidResearch, Variant
from tests.unit.test_research_routes import api as api

pytestmark = pytest.mark.integration

IDEA = uid(531)
PARENT = uid(532)
OUTSIDE = uid(533)
OTHER = SCOPE + "-other"


@pytest.fixture
async def gateway(api, archive_db, monkeypatch):
    store = PostgresResearchStore(archive_db)
    for module in (research_records, research_sync):
        monkeypatch.setattr(module, "identity_database", AsyncMock(return_value=archive_db))
    async with archive_db.tenant_transaction(ME) as conn:
        for scope in (SCOPE, OTHER):
            await conn.execute(
                """INSERT INTO public.scopes(id,owner_kind,owner_id,kind,status)
                   VALUES ($1,'user',$2,'project','active')""",
                scope,
                ME.user_id,
            )
    await store.save_idea(ME, Idea(IDEA, SCOPE, "sample", "Sample"), NOW)
    await store.save_idea(ME, Idea(uid(534), OTHER, "other", "Other"), NOW)
    await store.save_variant(
        ME, Variant(PARENT, IDEA, "v1", "Base", config={"lr": 0.1, "layers": 3}), NOW
    )
    await store.save_variant(ME, Variant(OUTSIDE, uid(534), "v2", "Outside"), NOW)
    api.browser(ME)
    return api


async def test_records_sdk_http_postgres_inheritance_and_versions(gateway):
    wire = []
    client = gateway.client

    async def send(method, path, status, body=None, params=None):
        response = await client.request(method, path, json=body, params=params)
        assert response.status_code == status, response.text
        wire.append((response.request, body, status, response.json()))
        return response.json()

    spec = {"params": ["lr"]}
    query = {"scope": SCOPE}
    assert await send("GET", "record-template", 200, params=query) == {"spec": {}, "version": None}
    await send("PUT", "record-template", 200, {"spec": spec}, query)
    result = await send(
        "POST",
        "variants/derive",
        201,
        {
            "idea_id": str(IDEA),
            "parent_id": str(PARENT),
            "slug": "v2",
            "title": "Child",
            "change_summary": "",
            "overrides": {"lr": 0.03},
            "rationale": "Check convergence",
        },
    )
    child = str(UUID(result["id"]))
    variant = f"variants/{child}"
    notes = await send("PUT", variant + "/notes", 200, {"analysis": "Stable", "version": 1})
    assert notes == {
        "notes": {"rationale": "Check convergence", "analysis": "Stable"},
        "version": 2,
    }
    conflict = await client.put(variant + "/notes", json={"analysis": "Stale", "version": 1})
    assert conflict.status_code == 409 and "Stale" not in conflict.text
    await send("GET", variant + "/config", 200)
    await send("GET", f"ideas/{IDEA}/record", 200, params={"variant_id": child})

    def transport(method, path, body):
        request, expected, status, data = wire.pop(0)
        target = urlsplit(path)
        assert method == request.method and request.url.path == target.path
        assert dict(request.url.params) == dict(parse_qsl(target.query))
        assert body == expected
        return status, data

    sdk_client = sdk.connect(scope=SCOPE, transport=transport)
    assert sdk_client.record_template()["version"] is None
    assert sdk_client.record_set_template(spec)["version"] == 1
    derived = sdk_client.record_derive(
        str(IDEA),
        str(PARENT),
        "v2",
        "Child",
        overrides={"lr": 0.03},
        notes={"rationale": "Check convergence"},
    )
    assert derived["id"] == child
    assert sdk_client.record_notes(child, {"analysis": "Stable"}, version=1) == notes
    assert sdk_client.variant_config(child) == {
        "config": {"lr": 0.03, "layers": 3},
        "set_in": {"lr": "v2", "layers": "v1"},
    }
    record = sdk_client.record(str(IDEA), variant_id=child)
    assert record["spec"]["params"] == ["lr"]
    assert [v["slug"] for v in record["lineage"]] == ["v1", "v2"]
    assert not wire


async def test_a_variant_made_on_another_ideas_is_compared_with_it(gateway, archive_db):
    client, new = gateway.client, iter(uid(n) for n in range(560, 580))
    spec = {"metrics": [{"key": "val/mR"}], "primary": "val/mR", "figures": [{"kind": "curve"}]}
    put = await client.put("record-template", params={"scope": SCOPE}, json={"spec": spec})
    assert put.status_code == 200, put.text
    archive = Archive(PostgresResearchStore(archive_db), lambda: next(new), lambda: NOW)
    rooms = await archive.create_idea(ME, SCOPE, "rooms", "Rooms")
    swap = await archive.derive(
        ME, rooms.id, "swap", "Swap", change_summary="在 sample/v1 上只加 room_swap=0.5"
    )
    assert swap.parent_id == PARENT and dict(swap.config) == {}
    record = await client.get(f"ideas/{rooms.id}/record")
    assert record.status_code == 200, record.text
    # Compared with, and not one of this idea's variants.
    assert [v["slug"] for v in record.json()["lineage"]] == ["swap"]
    rows = record.json()["table"]["spec"]["rows"]
    assert [r["label"] for r in rows] == ["rooms/swap", "sample/v1"]
    with pytest.raises(InvalidResearch, match="parent_id"):
        await archive.update_variant(ME, replace(swap, parent_id=OUTSIDE), swap.version)


async def test_expectations_are_stored_and_told_to_their_owner_only(gateway):
    client, story = gateway.client, f"variants/{PARENT}/story"
    spec = {"metrics": [{"key": "val/tail", "tier": "target", "min": 40}]}
    put = await client.put("record-template", params={"scope": SCOPE}, json={"spec": spec})
    assert put.status_code == 200
    want = {"val/mR": {"dir": "up", "role": "main", "why": "几何"}, "val/R": "hold"}
    body = {"expect": want, "decision": {"do": "retest", "why": "单种子"}}
    saved = await client.put(f"variants/{PARENT}/notes", json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["notes"] == body
    told = await client.get(story)
    assert told.status_code == 200, told.text
    rows = {r["key"]: r for r in told.json()["expect"]}
    assert set(rows) == {"val/mR", "val/R", "val/tail"}
    assert rows["val/tail"]["min"] == 40 and rows["val/tail"]["project"] is True
    assert {r["state"] for r in rows.values()} == {"waiting"} and told.json()["late"] is False
    for bad in ({"dir": "sideways"}, {"dir": "up", "more": 1}, {"role": "main"}, {"min": "x"}):
        refused = await client.put(f"variants/{PARENT}/notes", json={"expect": {"a": bad}})
        assert refused.status_code == 422
    gateway.browser(THEM)
    assert (await client.get(story)).status_code == 404
    assert (await client.get(f"variants/{uid(599)}/story")).status_code == 404


async def test_explicit_record_references_cannot_fall_back_or_cross_tenants(gateway, caplog):
    client = gateway.client
    record = f"ideas/{IDEA}/record"
    for owner, variant_id in ((ME, OUTSIDE), (THEM, PARENT)):
        gateway.browser(owner)
        reply = await client.get(record, params={"variant_id": str(variant_id)})
        assert reply.status_code == 404
        assert str(variant_id) not in reply.text
        reject = await client.post(
            "variants/derive",
            json={
                "idea_id": str(IDEA),
                "parent_id": str(variant_id),
                "slug": "invalid",
                "title": "rejected",
                "rationale": "private-record-marker",
            },
        )
        assert reject.status_code == 404
        assert "private-record-marker" not in reject.text + caplog.text
    assert (await client.get("record-template", params={"scope": SCOPE})).status_code == 404
    assert (
        await client.put("record-template", params={"scope": SCOPE}, json={"spec": {}})
    ).status_code == 404
    gateway.browser(ME)
    assert (
        await client.get("record-template", params={"scope": SCOPE + "-missing"})
    ).status_code == 404
    _token(gateway, "experiments.read")
    assert (
        await client.put(f"variants/{PARENT}/notes", json={"analysis": "blocked"})
    ).status_code == 403
    _token(gateway, "experiments.write")
    discussion = await client.post(
        f"ideas/{IDEA}/discuss",
        json={
            "bot_id": str(uid(536)),
            "conversation_id": str(uid(537)),
            "question": "private-record-marker",
        },
    )
    # RecentPrincipal requires a browser session even with experiments.write.
    assert discussion.status_code == 401
    assert "private-record-marker" not in discussion.text + caplog.text


async def test_unmerged_record_targets_share_a_guarded_version(gateway):
    client = gateway.client
    query = {"scope": SCOPE}
    template = {"spec": {"params": ["lr"]}, "create_only": True}
    notes = {"analysis": "initial", "create_only": True}
    for path, params in (("record-template", query), (f"ideas/{IDEA}/record-template", {})):
        assert (await client.put(path, params=params, json=template)).status_code == 200
        assert (await client.put(path, params=params, json=template)).status_code == 409
        assert (
            await client.put(path, params=params, json={**template, "version": 1})
        ).status_code == 422
    idea = await client.get(f"ideas/{IDEA}/record-template", params=query)
    assert idea.status_code == 200
    assert idea.json()["spec"] == template["spec"]
    target = f"variants/{PARENT}/record-template"
    note_path = f"variants/{PARENT}/notes"
    empty = {"scope_id": SCOPE, "subject_id": str(PARENT), "spec": {}, "version": None, "notes": {}}
    assert (await client.get(target, params=query)).json() == empty
    assert (await client.put(note_path, json=notes)).status_code == 200
    assert (await client.put(note_path, json={**notes, "analysis": "late"})).status_code == 409
    assert (await client.put(target, json=template)).status_code == 409
    assert (
        await client.put(target, json={"version": 1, "spec": template["spec"]})
    ).status_code == 200
    assert (await client.put(note_path, json={"version": 1, "analysis": "late"})).status_code == 409
    _token(gateway, "experiments.read")
    assert (await client.get(target, params=query)).json() == {
        **empty,
        "spec": template["spec"],
        "version": 2,
        "notes": {"analysis": "initial"},
    }
    assert (await client.get(target, params={"scope": OTHER})).status_code == 404
    assert (
        await client.get(f"variants/{OUTSIDE}/record-template", params=query)
    ).status_code == 404
    gateway.browser(THEM)
    assert (await client.get(target, params=query)).status_code == 404
