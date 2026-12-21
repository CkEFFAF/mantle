"""Validate and reconcile external MCP tool catalogs for user review (m35 §4.3)."""

import json
import re
from collections.abc import Sequence
from hashlib import sha256

from jsonschema import Draft7Validator, Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import ValidationError

from mantle.core.permissions import ActionClass, Verdict
from mantle.substrate.connectors_protocol import (
    MAX_DESCRIPTION_CHARS,
    MAX_SNAPSHOT_BYTES,
    MAX_TOOLS,
    TOOL_NAME,
    CatalogRefresh,
    ConnectorTool,
    InvalidCatalog,
    ToolPolicy,
    refresh_catalog,
    tools_by_name,
)

__all__ = [
    "MAX_DESCRIPTION_CHARS",
    "MAX_DISCOVERY_BYTES",
    "MAX_SNAPSHOT_BYTES",
    "MAX_TOOLS",
    "CatalogRefresh",
    "ConnectorTool",
    "InvalidCatalog",
    "InvalidToolReview",
    "ToolPolicy",
    "confirm_tool_policy",
    "discover_tools",
    "refresh_catalog",
    "suggest_tool_policy",
]

MAX_SCHEMA_BYTES = 64 * 1024
MAX_DISCOVERY_BYTES = 512 * 1024
MAX_SCHEMA_DEPTH = 32

_TOOL_NAME_RE = re.compile(TOOL_NAME)
_DEFAULT_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
_SCHEMA_VALIDATORS: dict[str, type[Draft7Validator] | type[Draft202012Validator]] = {
    _DEFAULT_SCHEMA_DIALECT: Draft202012Validator,
    "http://json-schema.org/draft-07/schema": Draft7Validator,
}
_CALL_SCHEMA_KEYS = frozenset(
    {
        "$schema",
        "type",
        "title",
        "description",
        "properties",
        "required",
        "additionalProperties",
        "minProperties",
        "maxProperties",
        "items",
        "minItems",
        "maxItems",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "enum",
        "const",
    }
)
_MAX_CALL_ENUM_VALUES = 32
_MAX_CALL_SCHEMA_PROPERTIES = 64


class InvalidToolReview(ValueError):
    """A tool policy review is stale or invalid."""


def _json_bytes(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _check_schema_shape(value: object, depth: int, remaining: int) -> int:
    # Bound the input before serializing. Count only a lower bound on each value's
    # encoded size here, then apply the exact byte limit to the serialized schema.
    if depth > MAX_SCHEMA_DEPTH or remaining <= 0:
        raise InvalidCatalog("Connector tool schema exceeds its limits")
    remaining -= 1
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise InvalidCatalog("Invalid connector tool schema")
            remaining = _check_schema_shape(child, depth + 1, remaining - len(key))
    elif isinstance(value, list):
        for child in value:
            remaining = _check_schema_shape(child, depth + 1, remaining)
    elif isinstance(value, str):
        remaining -= len(value)
    elif value is not None and not isinstance(value, (bool, int, float)):
        raise InvalidCatalog("Invalid connector tool schema")
    if remaining < 0:
        raise InvalidCatalog("Connector tool schema exceeds its limits")
    return remaining


def _schema_validator(
    schema: dict[str, object],
) -> type[Draft7Validator] | type[Draft202012Validator]:
    dialect = schema.get("$schema", _DEFAULT_SCHEMA_DIALECT)
    validator = (
        _SCHEMA_VALIDATORS.get(dialect.removesuffix("#")) if isinstance(dialect, str) else None
    )
    if validator is None:
        raise InvalidCatalog("Unsupported connector tool schema dialect")
    return validator


def _schema_bytes(schema: object) -> bytes:
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise InvalidCatalog("Connector tool input schema must describe an object")
    validator = _schema_validator(schema)
    _check_schema_shape(schema, 0, MAX_SCHEMA_BYTES)
    try:
        encoded = _json_bytes(schema)
    except (TypeError, ValueError, RecursionError):
        raise InvalidCatalog("Invalid connector tool schema") from None
    if len(encoded) > MAX_SCHEMA_BYTES:
        raise InvalidCatalog("Connector tool schema exceeds its limits")
    try:
        # Check against the local metaschema. Tool schemas are data here and their
        # references are never resolved by discovery.
        validator.check_schema(schema)
    except (SchemaError, ValueError, RecursionError):
        raise InvalidCatalog("Invalid connector tool schema") from None
    return encoded


def discover_tools(raw_tools: object) -> tuple[ConnectorTool, ...]:
    """Validate all decoded tools/list entries and return the persisted snapshot."""
    snapshot, _ = _catalog_snapshot(raw_tools)
    return snapshot


def _catalog_snapshot(
    raw_tools: object, selected_tool: str | None = None
) -> tuple[tuple[ConnectorTool, ...], bytes | None]:
    """Keep the exact hashed schema of the selected tool for same-session validation."""
    if not isinstance(raw_tools, list) or len(raw_tools) > MAX_TOOLS:
        raise InvalidCatalog("Invalid connector tool list")
    tools: dict[str, ConnectorTool] = {}
    input_bytes = 0
    selected_schema = None
    for raw in raw_tools:
        if not isinstance(raw, dict):
            raise InvalidCatalog("Invalid connector tool definition")
        name = raw.get("name")
        description = raw.get("description", "")
        if not isinstance(name, str) or not _TOOL_NAME_RE.fullmatch(name) or name in tools:
            raise InvalidCatalog("Invalid or duplicate connector tool name")
        if not isinstance(description, str) or len(description) > MAX_SCHEMA_BYTES:
            raise InvalidCatalog("Invalid connector tool description")
        try:
            input_bytes += len(name) + len(description.encode("utf-8"))
        except UnicodeError:
            raise InvalidCatalog("Invalid connector tool description") from None
        schema = _schema_bytes(raw.get("inputSchema"))
        if name == selected_tool:
            selected_schema = schema
        input_bytes += len(schema)
        if input_bytes > MAX_DISCOVERY_BYTES:
            raise InvalidCatalog("Connector tool list exceeds its limits")
        summary = " ".join(
            "".join(char if char.isprintable() else " " for char in description).split()
        )
        tools[name] = ConnectorTool(
            name=name,
            description=summary[:MAX_DESCRIPTION_CHARS],
            input_schema_hash=sha256(schema).hexdigest(),
        )
    snapshot = tuple(tools[name] for name in sorted(tools))
    if len(_json_bytes([tool.model_dump(mode="json") for tool in snapshot])) > MAX_SNAPSHOT_BYTES:
        raise InvalidCatalog("Connector tool snapshot exceeds its limits")
    return snapshot, selected_schema


def _check_call_schema(schema: object, *, root: bool = False) -> None:
    """Limit evaluation to bounded assertions without references or expressions."""
    unsupported = "Unsupported connector call schema"
    if not isinstance(schema, dict) or schema.keys() - _CALL_SCHEMA_KEYS:
        raise InvalidCatalog(unsupported)
    if "$schema" in schema and not root:
        raise InvalidCatalog(unsupported)
    if "type" in schema and not isinstance(schema["type"], str):
        raise InvalidCatalog(unsupported)
    if "additionalProperties" in schema and not isinstance(schema["additionalProperties"], bool):
        raise InvalidCatalog(unsupported)
    choices = schema.get("enum", [])
    if (
        len(choices) > _MAX_CALL_ENUM_VALUES
        or any(isinstance(value, (dict, list)) for value in choices)
        or isinstance(schema.get("const"), (dict, list))
    ):
        raise InvalidCatalog(unsupported)
    # JSON Schema checks each declared property for every object in an array.
    properties = schema.get("properties", {})
    if len(properties) > _MAX_CALL_SCHEMA_PROPERTIES:
        raise InvalidCatalog(unsupported)
    for child in properties.values():
        _check_call_schema(child)
    if "items" in schema:
        _check_call_schema(schema["items"])


def _call_schema_accepts(encoded_schema: bytes, arguments: object) -> bool:
    # The live snapshot already checked this schema against the local metaschema,
    # as well as its encoding size and depth.
    schema = json.loads(encoded_schema)
    _check_call_schema(schema, root=True)
    return _schema_validator(schema)(schema).is_valid(arguments)


def suggest_tool_policy(tool: ConnectorTool) -> ToolPolicy:
    """Produce a disabled suggestion from untrusted labels for the user to confirm."""
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", tool.name)
    words = set(re.findall(r"[a-z]+", f"{name} {tool.description}".casefold()))
    actions: set[ActionClass] = set()
    if words & {"delete", "destroy", "erase", "purge", "remove"}:
        actions.add("delete")
    if words & {"buy", "charge", "pay", "purchase", "spend"}:
        actions.add("spend")
    if words & {"notify", "publish", "send"}:
        actions.add("external.send")
    if words & {"append", "create", "edit", "save", "update", "write"}:
        if words & {"document", "file", "files", "folder", "folders"}:
            actions.add("files.write")
        if words & {"event", "issue", "note", "record", "task"}:
            actions.add("record.write")
    if words & {"fetch", "get", "list", "lookup", "read", "search", "view"}:
        actions.add("read")
    if len(actions) == 1:
        return ToolPolicy(action_class=actions.pop())
    return ToolPolicy(action_class="external.send", decision="ask")


def confirm_tool_policy(
    catalog: Sequence[ConnectorTool],
    name: str,
    expected_schema_hash: str,
    *,
    enabled: bool,
    action_class: ActionClass | None,
    decision: Verdict | None = None,
) -> ToolPolicy:
    """Validate an explicit review. The caller must also check the connector version."""
    tool = tools_by_name(catalog).get(name)
    if tool is None or tool.input_schema_hash != expected_schema_hash:
        raise InvalidToolReview("Connector tool review is out of date")
    try:
        return ToolPolicy(enabled=enabled, action_class=action_class, decision=decision)
    except ValidationError:
        raise InvalidToolReview("Invalid connector tool policy") from None
