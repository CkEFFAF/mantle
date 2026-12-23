import pytest

from mantle.fabric import connector_catalog as catalog


def _tool(name: str, description: str = "", **schema: object) -> dict[str, object]:
    return {"name": name, "description": description, "inputSchema": {"type": "object", **schema}}


def test_discovery_sorts_and_canonicalizes_schema_keys() -> None:
    left = _tool("listFiles", "明细\n\t📄" * 100, properties={"page": {"type": "integer"}})
    right = _tool("admin.tools.list", properties={"page": {"type": "integer"}})
    right["inputSchema"] = {"properties": {"page": {"type": "integer"}}, "type": "object"}

    snapshot = catalog.discover_tools([left, right])

    assert snapshot == catalog.discover_tools([right, left])
    assert [tool.name for tool in snapshot] == ["admin.tools.list", "listFiles"]
    assert snapshot[0].input_schema_hash == snapshot[1].input_schema_hash
    assert snapshot[1].description.startswith("明细 📄明细 📄")
    assert len(snapshot[1].description) == 200
    assert set(snapshot[0].model_dump()) == {"name", "description", "input_schema_hash"}


def test_discovery_accepts_optional_description_local_references_and_draft_07() -> None:
    raw = {
        "name": "get_weather",
        "inputSchema": {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "type": "object",
            "definitions": {"city": {"type": "string"}},
            "properties": {"city": {"$ref": "#/definitions/city"}},
        },
        "annotations": {"readOnlyHint": True},
    }

    (tool,) = catalog.discover_tools([raw])

    assert tool.description == ""
    assert len(tool.input_schema_hash) == 64


def test_discovery_checks_schema_syntax_without_resolving_references() -> None:
    raw = _tool("read", properties={"value": {"$ref": "https://example.invalid/schema.json"}})

    (tool,) = catalog.discover_tools([raw])

    assert tool.name == "read"


@pytest.mark.parametrize(
    "bad_catalog",
    [
        {"tools": []},
        [None],
        [{"name": "missing_schema"}],
        [_tool("invalid name")],
        [_tool("name\n")],
        [_tool("a" * 129)],
        [_tool("duplicate"), _tool("duplicate")],
        [_tool("invalid_description") | {"description": None}],
        [_tool("invalid_description", "\ud800")],
        [_tool("invalid_schema", type="array")],
        [_tool("invalid_schema", properties=[])],
        [_tool("invalid_schema", default=float("nan"))],
        [_tool("invalid_schema", default={1: "integer key"})],
        [_tool("invalid_schema", default=("tuple",))],
        [_tool("invalid_schema", **{"$schema": "https://example.invalid/schema.json"})],
    ],
)
def test_discovery_rejects_malformed_catalogs(bad_catalog: object) -> None:
    with pytest.raises(catalog.InvalidCatalog):
        catalog.discover_tools(bad_catalog)


def test_schema_validation_error_omits_remote_values() -> None:
    raw = _tool("invalid_schema", properties={"field": {"type": "remote-private-text"}})

    with pytest.raises(catalog.InvalidCatalog, match="^Invalid connector tool schema$"):
        catalog.discover_tools([raw])


def test_discovery_enforces_tool_count_schema_size_and_depth() -> None:
    nested: object = None
    for _ in range(catalog.MAX_SCHEMA_DEPTH + 1):
        nested = [nested]

    with pytest.raises(catalog.InvalidCatalog, match="tool list"):
        catalog.discover_tools([_tool(f"tool{i}") for i in range(catalog.MAX_TOOLS + 1)])
    with pytest.raises(catalog.InvalidCatalog, match="schema exceeds its limits"):
        catalog.discover_tools([_tool("oversized", default="中" * 30_000)])
    with pytest.raises(catalog.InvalidCatalog, match="schema exceeds its limits"):
        catalog.discover_tools([_tool("deep", default=nested)])


def test_discovery_enforces_total_input_and_persisted_snapshot_size() -> None:
    oversized_schema = {"default": "a" * (catalog.MAX_SCHEMA_BYTES - 100)}
    many_large_tools = [
        _tool(f"tool{i}", **oversized_schema)
        for i in range(catalog.MAX_DISCOVERY_BYTES // catalog.MAX_SCHEMA_BYTES + 1)
    ]
    with pytest.raises(catalog.InvalidCatalog, match="tool list exceeds its limits"):
        catalog.discover_tools(many_large_tools)

    large_snapshot = [_tool(f"tool{i}", "中" * 200) for i in range(catalog.MAX_TOOLS)]
    with pytest.raises(catalog.InvalidCatalog, match="snapshot exceeds its limits"):
        catalog.discover_tools(large_snapshot)


def test_initial_catalog_leaves_all_tools_disabled_without_a_mapping() -> None:
    tools = catalog.discover_tools([_tool("getWeather"), _tool("sendEmail")])
    refreshed = catalog.refresh_catalog((), tools, {})

    assert refreshed.added == ("getWeather", "sendEmail")
    assert refreshed.removed == refreshed.changed == ()
    assert tuple(refreshed.policies) == refreshed.added
    assert all(
        not policy.enabled and policy.action_class is None for policy in refreshed.policies.values()
    )


def test_refresh_preserves_only_policies_with_the_same_name_and_schema() -> None:
    previous = catalog.discover_tools(
        [_tool("keep"), _tool("rename"), _tool("replace"), _tool("gone")]
    )
    discovered = catalog.discover_tools(
        [_tool("new_name"), _tool("keep", "updated label"), _tool("replace", required=["name"])]
    )
    policy = catalog.ToolPolicy(enabled=True, action_class="read", decision="ask")
    policies = {tool.name: policy for tool in previous}
    policies["new_name"] = policy  # A stale persisted entry must not preapprove a new tool.

    refreshed = catalog.refresh_catalog(previous, discovered, policies)

    assert refreshed.tools == discovered
    assert refreshed.added == ("new_name",)
    assert refreshed.removed == ("gone", "rename")
    assert refreshed.changed == ("replace",)
    assert refreshed.policies == {
        "keep": policy,
        "new_name": catalog.ToolPolicy(),
        "replace": catalog.ToolPolicy(),
    }
    assert all(current.enabled for current in policies.values())

    restored = catalog.discover_tools([_tool("gone"), _tool("keep")])
    reappeared = catalog.refresh_catalog(refreshed.tools, restored, refreshed.policies)
    assert reappeared.added == ("gone",)
    assert reappeared.policies["gone"] == catalog.ToolPolicy()


@pytest.mark.parametrize(
    ("name", "description", "expected_action", "expected_decision"),
    [
        ("getWeather", "", "read", None),
        ("calendar", "Create event", "record.write", None),
        ("write_file", "", "files.write", None),
        ("payInvoice", "", "spend", None),
        ("purge_old", "", "delete", None),
        ("sendEmail", "", "external.send", None),
        ("doSomething", "", "external.send", "ask"),
        ("send_or_read", "", "external.send", "ask"),
    ],
)
def test_policy_suggestions_are_disabled(
    name: str, description: str, expected_action: str, expected_decision: str | None
) -> None:
    (tool,) = catalog.discover_tools([_tool(name, description)])

    suggestion = catalog.suggest_tool_policy(tool)

    assert not suggestion.enabled
    assert suggestion.action_class == expected_action
    assert suggestion.decision == expected_decision


def test_review_validates_mapping_and_rejects_stale_or_unknown_tools() -> None:
    tools = catalog.discover_tools([_tool("doSomething")])
    reviewed = tools[0]
    latest = catalog.discover_tools([_tool("doSomething", additionalProperties=False)])

    policy = catalog.confirm_tool_policy(
        tools,
        reviewed.name,
        reviewed.input_schema_hash,
        enabled=True,
        action_class="external.send",
        decision="ask",
    )

    assert policy == catalog.ToolPolicy(enabled=True, action_class="external.send", decision="ask")
    with pytest.raises(catalog.InvalidToolReview, match="out of date"):
        catalog.confirm_tool_policy(
            latest, reviewed.name, reviewed.input_schema_hash, enabled=True, action_class="read"
        )
    with pytest.raises(catalog.InvalidToolReview, match="out of date"):
        catalog.confirm_tool_policy(
            tools, "unknown", reviewed.input_schema_hash, enabled=True, action_class="read"
        )
    with pytest.raises(catalog.InvalidToolReview, match="^Invalid connector tool policy$"):
        catalog.confirm_tool_policy(
            tools, reviewed.name, reviewed.input_schema_hash, enabled=True, action_class=None
        )
    with pytest.raises(catalog.InvalidToolReview, match="^Invalid connector tool policy$"):
        catalog.confirm_tool_policy(
            tools, reviewed.name, reviewed.input_schema_hash, enabled=True, action_class="unknown"
        )
    with pytest.raises(catalog.InvalidToolReview, match="^Invalid connector tool policy$"):
        catalog.confirm_tool_policy(
            tools,
            reviewed.name,
            reviewed.input_schema_hash,
            enabled=True,
            action_class="read",
            decision="unknown",
        )
