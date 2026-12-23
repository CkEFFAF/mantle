"""An explicitly enabled native Bot can suggest text only to its current project group."""

from collections.abc import Awaitable, Callable, Mapping
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.substrate.memory_protocol import (
    MEMORY_KINDS,
    InvalidMemory,
    MemoryConflict,
    MemoryForbidden,
    MemoryKind,
    MemoryNotFound,
)

from .shared_memory_policy import PROPOSE_SHARED, proposal_target
from .tools import Tool, ToolContext, ToolError, ToolResult


def shared_memory_tool(
    propose: Callable[[ToolContext, UUID, MemoryKind, str], Awaitable[None]],
) -> Tool:
    async def prepare(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolContext:
        if proposal_target(call) is None:
            raise ToolError("No authorized group project")
        return call

    async def handle(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        if not call.permission_checked:
            raise ToolError("Approval required")
        group = proposal_target(call)
        if group is None:
            raise ToolError("No authorized group project")
        text, kind = args.get("text"), args.get("kind")
        if (
            set(args) != {"text", "kind"}
            or not isinstance(text, str)
            or not 1 <= len(text.strip()) <= 500
            or kind not in MEMORY_KINDS
            or kind == "knowledge"
        ):
            raise ToolError("Invalid shared memory proposal")
        try:
            await propose(call, group, cast(MemoryKind, kind), text)
        except (MemoryConflict, InvalidMemory, MemoryForbidden, MemoryNotFound):
            raise ToolError("Shared memory proposal unavailable") from None
        return ToolResult("Proposal submitted for human review.")

    return Tool(
        PROPOSE_SHARED,
        "Suggest a redacted shared memory for this group project. A person must confirm it.",
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": [k for k in MEMORY_KINDS if k != "knowledge"]},
                "text": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["kind", "text"],
            "additionalProperties": False,
        },
        "memory.write",
        handle,
        prepare_context=prepare,
    )
