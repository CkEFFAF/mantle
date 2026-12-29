"""The record, its evidence, and the discussion must refer to one project."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from mantle.gateway.routes import daily_tasks, research_records, research_sync
from mantle.research.records import Records
from mantle.substrate.research_lookup_fakes import InMemoryResearchLookup
from mantle.substrate.research_lookup_protocol import ResearchEntry
from mantle.substrate.research_records_fakes import InMemoryExpRecordStore
from mantle.substrate.research_records_protocol import InvalidExpRecord, check_spec
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE

SECOND = SCOPE + "-second"
MARKER = "sensitive-marker"


@pytest.fixture
async def records(api, monkeypatch):
    lab = api.lab
    first = await lab.variant(
        layers=4,
        model={"api_key": MARKER},
        switches=[{"Cookie": MARKER}],
        requestBody=MARKER,
        description="Authorization: Bearer " + MARKER,
    )
    second = await lab.archive.create_idea(ME, SECOND, "unrelated", "Other")
    outside = await lab.archive.derive(ME, second.id, "alt", "Other")
    lookup = InMemoryResearchLookup()
    lookup.active.add((ME.user_id, SCOPE))
    lookup.entries[ME.user_id, SCOPE] = [
        ResearchEntry("idea", first.idea_id, "cnn", "Compare", "active"),
        ResearchEntry("variant", first.id, "v1", "First", "active", idea_id=first.idea_id),
    ]
    svc = Records(
        InMemoryExpRecordStore(lab.archive.store, {SCOPE, SECOND}),
        lab.archive,
        MagicMock(),
        lab.clock.now,
        lookup=lookup,
        conversations=AsyncMock(),
        bots=AsyncMock(),
    )
    api.app.dependency_overrides[research_records.records] = lambda: svc
    monkeypatch.setattr(research_sync, "reconcile_runs", AsyncMock())
    api.browser()
    return svc, first, outside


async def test_record_routes_do_not_resolve_unrelated_variants_or_mutate(api, records):
    svc, first, outside = records
    path = f"ideas/{first.idea_id}/record"
    assert (await api.client.get(path, params={"variant_id": str(outside.id)})).status_code == 404
    for kind in ("table", "figure"):
        response = await api.client.post(
            path + "/freeze", json={"kind": kind, "variant_id": str(outside.id)}
        )
        assert response.status_code == 404
    svc.boards.freeze.assert_not_called()
    data = {
        "slug": "child",
        "title": "Child",
        "idea_id": str(first.idea_id),
        "parent_id": str(outside.id),
    }
    assert (await api.client.post("variants/derive", json=data)).status_code == 404
    data["parent_id"] = str(first.id)
    for values in (
        {"overrides": {"secret": MARKER}},
        {"config": {}, "overrides": {}},
        {"decided_from": [{"kind": "doc", "key": "unverified"}]},
    ):
        denied = await api.client.post("variants/derive", json=data | values)
        assert denied.status_code == 422
        assert MARKER not in denied.text
    assert [row.id for row in await svc.archive.store.variants(ME, first.idea_id)] == [first.id]


async def test_private_cache_and_redacted_nested_config(api, records):
    svc, first, _ = records
    for path in (f"ideas/{first.idea_id}/record", f"variants/{first.id}/config"):
        response = await api.client.get(path)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        assert MARKER not in response.text
    assert response.json()["config"]["layers"] == 4
    api.browser(OTHER)
    assert (await api.client.get(path)).status_code == 404
    for method in ("GET", "PUT"):
        kwargs = {"json": {"spec": {}}} if method == "PUT" else {}
        reply = await api.client.request(
            method, "record-template", params={"scope": SCOPE}, **kwargs
        )
        assert reply.status_code == 404


async def test_record_notes_accept_only_live_typed_project_sources(api, records):
    svc, first, outside = records
    path = f"variants/{first.id}/notes"
    invalid = {"kind": "variant", "id": str(outside.id)}
    assert (await api.client.put(path, json={"decided_from": [invalid]})).status_code == 404
    assert (
        await api.client.put(path, json={"version": 7, "analysis": "unseen"})
    ).status_code == 409
    assert await svc.store.get(ME, SCOPE, "variant", first.id) is None
    finding = api.lab.next_id()
    svc.lookup.entries[ME.user_id, SCOPE].append(
        ResearchEntry("finding", finding, "F-1", "", "open")
    )
    evidence = {"kind": "finding", "id": str(finding)}
    response = await api.client.put(path, json={"decided_from": [evidence]})
    assert response.status_code == 200 and response.json()["version"] == 1
    links = await svc.archive.store.links(ME, src_id=first.id)
    assert [(r.dst_id, r.rel) for r in links] == [(finding, "source")]
    assert (await api.client.put(path, json={"decided_from": [], "version": 1})).status_code == 200
    assert await svc.archive.store.links(ME, src_id=first.id) == []


async def test_project_token_uses_only_its_own_record_and_queue(api, records):
    svc, first, outside = records
    api.token("experiments.read", "experiments.write", scope=SCOPE)
    assert (await api.client.get(f"ideas/{first.idea_id}/record")).status_code == 200
    assert (await api.client.get(f"ideas/{outside.idea_id}/record")).status_code == 403
    assert (
        await api.client.put(f"variants/{outside.id}/notes", json={"analysis": "unauthorized"})
    ).status_code == 403
    assert await svc.store.get(ME, SECOND, "variant", outside.id) is None
    for variant, scope, status in ((outside, SECOND, 403), (first, SCOPE, 201)):
        result = await api.client.post(
            "queue/items",
            json={
                "scope": scope,
                "variant_id": str(variant.id),
                "command": "train",
                "workdir": "/repo",
                "gpus": 1,
            },
        )
        assert result.status_code == status


@pytest.mark.parametrize("steps", [[], [1, 2, 3, 4, 5], [1, 2, 2, 4], [1, 2, "3", 4]])
async def test_metric_steps_cannot_break_grading(api, records, steps):
    result = await api.client.put(
        "record-template",
        params={"scope": SCOPE},
        json={"spec": {"metrics": [{"key": "accuracy", "grades": {"steps": steps}}]}},
    )
    assert result.status_code == 422


async def test_attachment_requires_a_live_image_in_the_selected_project(api, records):
    svc, first, _ = records
    key = api.lab.next_id()
    svc.library = MagicMock()
    files = svc.library.transaction.return_value.__aenter__.return_value
    item = SimpleNamespace(
        id=key, kind="file", scope_id=SECOND, deleted_at=None, current_version_id=api.lab.next_id()
    )
    files.item = AsyncMock(return_value=item)
    files.version = AsyncMock(return_value=SimpleNamespace(media_type="text/plain"))
    path = f"ideas/{first.idea_id}/attachments"
    data = {"asset_id": str(key)}
    assert (await api.client.post(path, json=data)).status_code == 404
    item.scope_id = SCOPE
    assert (await api.client.post(path, json=data)).status_code == 404
    files.version.return_value.media_type = "image/png"
    assert (await api.client.post(path, json=data)).status_code == 201
    record = await svc.record(ME, first.idea_id)
    assert [row["id"] for row in record["attachments"]] == [str(key)]
    item.deleted_at = api.lab.clock.now()
    assert (await svc.record(ME, first.idea_id))["attachments"] == []


async def test_discussion_requires_a_recent_owner_and_active_project_members(
    api, records, monkeypatch
):
    svc, first, outside = records
    bot = api.lab.next_id()
    conversation = api.lab.next_id()
    path = f"ideas/{first.idea_id}/discuss"
    data = {"bot_id": str(bot), "conversation_id": str(conversation), "question": "What changed?"}
    handoff = AsyncMock(return_value=(api.lab.next_id(), api.lab.next_id()))
    monkeypatch.setattr(daily_tasks, "hand_to_bot", handoff)
    result = await api.client.post(path, json=data)
    assert result.status_code == 401 and result.json()["error"]["code"] == "step_up_required"
    api.token("experiments.write", "messages.write", "tasks.write")
    result = await api.client.post(path, json=data)
    assert result.status_code == 401 and result.json()["error"]["code"] == "step_up_required"
    api.browser(recent=True)
    chat = {"kind": "project", "bot_ids": [bot], "scope_id": SCOPE, "archived_at": None}
    member = {"projects": [SCOPE], "status": "active"}
    for changes in (
        {"scope_id": SECOND},
        {"kind": "direct"},
        {"bot_ids": []},
        {"archived_at": api.lab.clock.now()},
    ):
        svc.conversations.get.return_value = SimpleNamespace(**(chat | changes))
        assert (await api.client.post(path, json=data)).status_code == 404
    svc.conversations.get.return_value = SimpleNamespace(**chat)
    for changes in ({"projects": [SECOND]}, {"status": "paused"}):
        svc.bots.get.return_value = SimpleNamespace(**(member | changes))
        assert (await api.client.post(path, json=data)).status_code == 404
    svc.bots.get.return_value = SimpleNamespace(**member)
    assert (
        await api.client.post(path, json=data | {"variant_id": str(outside.id)})
    ).status_code == 404
    assert (
        await api.client.post(path, json=data | {"question": "Bearer " + MARKER})
    ).status_code == 422
    handoff.assert_not_awaited()
    await svc.set_notes(ME, first.id, {"hypothesis": "token=" + MARKER, "analysis": "Stable"})
    result = await api.client.post(path, json=data)
    assert result.status_code == 201, result.text
    handoff.assert_awaited_once()
    args = handoff.await_args.kwargs
    assert args["bot_id"] == bot and args["conversation_id"] == conversation
    assert MARKER not in str(args)
    assert "Stable" in args["brief"] and "layers" not in args["brief"]


async def test_one_ranking_for_every_project(api, records):
    path, score = "/v1/research/scoring", {"order": ["zero-shot", "obj"], "mean": 1.5}
    path = path.removeprefix("/v1/research/")
    assert (await api.client.get(path)).json() == {"score": None, "version": None}
    said = await api.client.put(path, json={"score": score})
    assert said.status_code == 200 and said.json() == {"score": score, "version": 1}
    assert (await api.client.put(path, json={"score": score})).status_code == 409
    assert (await api.client.put(path, json={"score": score, "version": 4})).status_code == 409
    gated = {**score, "gate": {"key": "x", "min": 1}}
    assert (await api.client.put(path, json={"score": gated, "version": 1})).status_code == 422
    api.token("experiments.read")
    assert (await api.client.get(path)).json()["score"] == score
    assert (await api.client.put(path, json={"score": score, "version": 1})).status_code == 403


async def test_levels_of_single_metrics(api, records):
    """One row of metrics, or one of them, can matter more or less inside its kind (0024 §3.3)."""
    ranks = {"order": ["SGcls"], "mean": 2, "levels": {"SGcls wo@K": "minor", "val/a@50": "key"}}
    assert (await api.client.put("scoring", json={"score": ranks})).json()["score"] == ranks
    for levels in (
        [],
        None,
        {"a": "high"},
        {"a": ["key"]},
        {"": "key"},
        {"a" * 161: "key"},
        {f"m{i}": "off" for i in range(201)},
        {f"{i:03}{'长' * 40}": "off" for i in range(100)},
    ):
        body = {"score": {**ranks, "levels": levels}, "version": 1}
        assert (await api.client.put("scoring", json=body)).status_code == 422, levels
    # A project with a ranking of its own keeps shares and levels too; a mere gate has neither.
    gate = {"key": "val/tail", "min": 40}
    check_spec({"score": {**ranks, "weights": [100], "gate": gate}})
    check_spec({"score": {"gate": gate}})
    for extra in ({"levels": {"a": "key"}}, {"weights": [100]}, {"mean": 2}):
        with pytest.raises(InvalidExpRecord):
            check_spec({"score": {"gate": gate, **extra}})


async def test_tables_of_metrics(api, records):
    rows = [{"key": "SGcls w@K", "label": "w R"}, {"key": "val/a@50"}]
    rows.append({"key": "SGcls w mean@K", "label": "w mR", "leaf": "mR", "ks": [50, 100]})
    table = {"name": "SGCls", "parts": [{"name": "SGCls", "over": "All", "rows": rows}]}
    ranks = {"order": ["SGcls"], "tables": [table]}
    assert (await api.client.put("scoring", json={"score": ranks})).json()["score"] == ranks
    part = table["parts"][0]
    for bad in (
        None,
        {},
        [table, table],
        [{"name": "x"}],
        [{**table, "name": ""}],
        [{**table, "name": "x" * 41}],
        [{**table, "parts": []}],
        [{**table, "parts": [part, part]}],
        [{**table, "parts": [{**part, "rows": []}]}],
        [{**table, "parts": [{**part, "rows": [{"label": "R"}]}]}],
        [{**table, "parts": [{**part, "rows": [{"key": "a", "more": 1}]}]}],
        [{**table, "name": str(i)} for i in range(13)],
        [{**table, "parts": [{**part, "over": ""}]}],
        [{**table, "parts": [{**part, "rows": [{"key": "a", "ks": [0]}]}]}],
        [{**table, "digits": 9}],
        [{**table, "digits": "1"}],
        [{**table, "parts": [{**part, "rows": [{"key": "a", "ks": "50"}]}]}],
        [{**table, "parts": [{**part, "rows": [{"key": "a", "leaf": 1}]}]}],
    ):
        body = {"score": {**ranks, "tables": bad}, "version": 1}
        assert (await api.client.put("scoring", json=body)).status_code == 422, bad
    none = {"score": {**ranks, "tables": []}, "version": 1}
    assert (await api.client.put("scoring", json=none)).status_code == 200
    # They are the owner's, not a project's: device clients refuse fields they do not know.
    with pytest.raises(InvalidExpRecord):
        check_spec({"score": ranks})


async def test_shares_and_metric_names(api, records):
    svc, _, _ = records
    shares = {"order": ["zero-shot", "obj"], "weights": [80, 20]}
    assert (await api.client.put("scoring", json={"score": shares})).json()["score"] == shares
    short = {**shares, "weights": [80, 10]}
    assert (await api.client.put("scoring", json={"score": short, "version": 1})).status_code == 422
    svc.store.logged = {ME.user_id: ["val/obj@1", "val/a"], OTHER.user_id: ["val/theirs"]}
    assert (await api.client.get("metric-names")).json() == ["val/a", "val/obj@1"]
    api.token("experiments.write")
    assert (await api.client.get("metric-names")).status_code == 403


async def test_a_token_writes_a_complete_analysis_once_the_run_is_over(api, records):
    svc, first, _ = records
    path = f"variants/{first.id}/notes"
    whole = (
        "【设计】门控\n【优点】没有，单种子\n【缺点】\n- 尾部低。来源（推测）：过拟合。依据：同轮对照。\n"
        "【梯度与模块】没有量\n【还不知道】种子\n【下一步】补种子"
    )
    api.token("experiments.read", "experiments.write", scope=SCOPE)
    refused = await api.client.put(path, json={"analysis": "mR@50 +0.34"})
    assert refused.status_code == 422 and "【缺点】" in refused.text
    store = svc.archive.store
    row = await store.get_variant(ME, first.id)
    await store.save_variant(
        ME, replace(row, status="running"), api.lab.clock.now(), expected=row.version
    )
    early = await api.client.put(path, json={"analysis": whole})
    assert early.status_code == 422 and "训练还没停" in early.text
    assert (await api.client.put(path, json={"hypothesis": "h"})).status_code == 200
    row = await store.get_variant(ME, first.id)
    await store.save_variant(
        ME, replace(row, status="done"), api.lab.clock.now(), expected=row.version
    )
    assert (await api.client.put(path, json={"analysis": whole})).status_code == 200
