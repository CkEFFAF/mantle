"""Read-only research wire checks and CLI, with no network calls."""

import io
import json
from unittest.mock import Mock
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk.__main__ as entry
import mantle_sdk._cli as cli
import pytest

from mantle.gateway.routes import research_lookup
from mantle.substrate.research_lookup_fakes import InMemoryResearchLookup
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, SCOPE

IDEA = {
    "id": str(UUID(int=11)),
    "kind": "idea",
    "title": "Research",
    "summary": "Compare",
    "code": "lab",
    "status": "idea",
    "idea_id": None,
    "rel": None,
}
VARIANT = {**IDEA, "id": str(UUID(int=12)), "kind": "variant", "idea_id": IDEA["id"]}


@pytest.mark.parametrize(
    ("argv", "params", "items"),
    [
        (["ideas"], {}, [IDEA]),
        (["idea", IDEA["id"]], {"id": IDEA["id"]}, [IDEA, VARIANT]),
        (["variant", VARIANT["id"]], {"id": VARIANT["id"]}, [VARIANT]),
        (["search", "原型"], {"q": "原型"}, [IDEA]),
        (["search", "-"], {"q": "unlogged text"}, []),
        (["backlinks", IDEA["id"]], {"id": IDEA["id"]}, []),
        (
            ["backlinks", IDEA["id"], "--kind", "idea"],
            {"id": IDEA["id"], "kind": "idea"},
            [{**VARIANT, "rel": "source"}],
        ),
    ],
)
def test_lookup_cli_has_only_read_calls(argv, params, items, monkeypatch, capsys):
    project = f"user:{ME.user_id}/domain:research/project:lab"
    context = {"scope": project, "operation": "research." + argv[0]}
    send = Mock(return_value=(200, {**context, "items": items}))
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=scope, transport=send))
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("unlogged text\n"))
    assert entry.main(["--scope", project, "lookup", *argv]) == 0
    out, err = capsys.readouterr()
    assert not err
    assert json.loads(out) == (items[0] if argv[0] == "variant" else items)
    send.assert_called_once_with("POST", "/v1/research/lookup", {**context, **params})


def test_sdk_rejects_ambiguous_scope_missing_or_invalid_parameters():
    send = Mock()
    client = sdk.connect(scope=SCOPE, transport=send)
    for scope in (
        "",
        SCOPE + "/task:x",
        SCOPE + "/project:y",
        "global:any",
        SCOPE.replace("project:", "domain:daily/project:"),
    ):
        with pytest.raises(sdk.MantleError):
            client.research_ideas(scope=scope)
    for q in ("", None, 123, "x" * 201, "\0", "   ", "\ud800"):
        with pytest.raises(sdk.MantleError):
            client.research_search(q)
    for key in ("wrong", "../../../start", IDEA["id"].replace("-", ""), None):
        with pytest.raises(sdk.MantleError):
            client.research_idea(key)
        with pytest.raises(sdk.MantleError):
            client.research_variant(key)
    with pytest.raises(sdk.MantleError):
        client.research_backlinks(IDEA["id"], kind="external")
    send.assert_not_called()


def test_archive_response_is_bound_to_project_operation_and_requested_object():
    reply = {"scope": SCOPE, "operation": "research.idea", "items": [IDEA, VARIANT]}
    send = Mock()
    client = sdk.connect(scope=SCOPE, transport=send)
    for invalid in (
        {"scope": SCOPE + "-other"},
        {"operation": "research.search"},
        {"secret": "hidden"},
        {"items": []},
        {"items": [IDEA] * 31},
        {"items": [VARIANT]},
        {"items": [IDEA, {**VARIANT, "idea_id": str(UUID(int=100))}]},
        {"items": [{**IDEA, "id": VARIANT["id"]}]},
        {"items": [{**IDEA, "config": {"hidden": "hidden"}}]},
        {"items": [{**IDEA, "summary": "x" * 321}]},
    ):
        send.return_value = (200, {**reply, **invalid})
        with pytest.raises(sdk.MantleError):
            client.research_idea(IDEA["id"])


def test_cli_error_never_echoes_query_or_unexpected_content(monkeypatch, capsys):
    send = Mock(
        side_effect=[
            (404, {"error": {"message": "private-query"}}),
            (
                200,
                {
                    "scope": SCOPE,
                    "operation": "research.search",
                    "items": [{**IDEA, "body": "private-query"}],
                },
            ),
        ]
    )
    monkeypatch.setattr(cli, "connect", lambda scope: sdk.connect(scope=SCOPE, transport=send))
    for _ in range(2):
        assert entry.main(["lookup", "search", "private-query"]) == 1
        out, err = capsys.readouterr()
        assert not out and err and "private-query" not in err


async def test_http_argument_shapes_are_strict_and_do_not_echo_values_or_unknown_keys(api):
    store = InMemoryResearchLookup()
    store.active.add((ME.user_id, SCOPE))
    api.app.dependency_overrides[research_lookup.research_lookup] = lambda: store
    api.token("experiments.read")
    for operation, fields in (
        ("ideas", {"id": None}),
        ("ideas", {"q": "private-query"}),
        ("ideas", {"private-query": 123}),
        ("idea", {}),
        ("variant", {"id": "private-query"}),
        ("search", {"q": "private-query\0"}),
        ("search", {"q": " " * 4}),
        ("search", {"q": "x" * 201}),
        ("search", {"q": "private-query", "id": IDEA["id"]}),
        ("backlinks", {"id": IDEA["id"], "kind": "private-query"}),
        ("idea.create", {"title": "private-query"}),
    ):
        request = {"scope": SCOPE, "operation": "research." + operation, **fields}
        response = await api.client.post("lookup", json=request)
        assert response.status_code == 422
        assert "private-query" not in response.text
    assert (
        await api.client.post(
            "lookup", json={"scope": SCOPE, "operation": "research.search", "q": "x" * 200}
        )
    ).status_code == 200
