"""Learning bot tools (m31 §3.4; L-02): read the knowledge web, suggest points and links.

The gateway injects the two callables; suggestions are routed by the user's auto-accept settings
(``mantle.learning``), so a bot never accepts a link of a thinking type on the user's behalf.
"""

from collections.abc import Awaitable, Callable, Mapping
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_protocol import LINK_TYPES, InvalidLearning, LearningNotFound

from .tools import Tool, ToolContext, ToolError, ToolResult

type Suggest = Callable[
    [TenantContext, UUID | None, UUID | None, list[JsonValue], list[JsonValue], str],
    Awaitable[str],
]
"""(ctx, source_id, space_id, nodes, links, trust) → a one-line summary for the bot."""
type GraphText = Callable[[TenantContext, UUID | None, str | None], Awaitable[str]]


def _uuid(value: JsonValue | None) -> UUID | None:
    if value in (None, ""):
        return None
    try:
        return UUID(str(value))
    except ValueError:
        raise ToolError("Expected an id") from None


def build_learning_tools(*, suggest: Suggest, graph_text: GraphText) -> list[Tool]:
    async def read(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        try:
            text = await graph_text(
                call.tenant, _uuid(args.get("space_id")), cast(str | None, args.get("query"))
            )
        except LearningNotFound:
            raise ToolError("No such learning space") from None
        return ToolResult(text)

    async def propose(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        nodes = args.get("nodes") or []
        links = args.get("links") or []
        if not isinstance(nodes, list) or not isinstance(links, list):
            raise ToolError("nodes and links must be lists")
        try:
            summary = await suggest(
                call.tenant,
                _uuid(args.get("source_id")),
                _uuid(args.get("space_id")),
                nodes,
                links,
                call.trust,
            )
        except InvalidLearning as error:
            raise ToolError(f"Invalid suggestion: {error}") from None
        except LearningNotFound:
            raise ToolError("No such source or learning space") from None
        return ToolResult(summary)

    node_schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {
            "label": {"type": "string", "minLength": 1, "maxLength": 60},
            "sense": {"type": "string", "maxLength": 80},
            "gist": {"type": "string", "maxLength": 400},
            "aliases": {
                "type": "array",
                "items": {"type": "string", "maxLength": 60},
                "maxItems": 8,
            },
        },
        "required": ["label"],
        "additionalProperties": False,
    }
    link_schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {
            "src": {"type": "string", "minLength": 1, "maxLength": 60},
            "dst": {"type": "string", "minLength": 1, "maxLength": 60},
            "type": {"type": "string", "enum": cast(list[JsonValue], list(LINK_TYPES))},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason": {"type": "string", "maxLength": 200},
            "quote": {"type": "string", "maxLength": 120},
        },
        "required": ["src", "dst", "type"],
        "additionalProperties": False,
    }
    return [
        Tool(
            "learning.graph",
            "Read the user's knowledge web: points (with what they already know) and links, for one"
            " learning space or everything; optional text filter.",
            {
                "type": "object",
                "properties": {
                    "space_id": {"type": "string", "maxLength": 36},
                    "query": {"type": "string", "maxLength": 60},
                },
                "additionalProperties": False,
            },
            "read",
            read,
        ),
        Tool(
            "learning.suggest",
            "Suggest knowledge points and typed links for the user's knowledge web, usually from a"
            " source you were asked to read (give its source_id). Confident links of simple types"
            " may be accepted automatically by the user's settings; the rest wait for the user.",
            {
                "type": "object",
                "properties": {
                    "source_id": {"type": "string", "maxLength": 36},
                    "space_id": {"type": "string", "maxLength": 36},
                    "nodes": {"type": "array", "items": node_schema, "maxItems": 40},
                    "links": {"type": "array", "items": link_schema, "maxItems": 60},
                },
                "additionalProperties": False,
            },
            "record.write",
            propose,
        ),
    ]
