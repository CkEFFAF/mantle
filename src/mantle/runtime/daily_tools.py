"""``daily.capture``: a bot proposes a to-do, event, goal progress or memory for the user's inbox.

The tool never writes the target itself (m34 §3.4). The gateway injects ``submit``, which applies
the user's routing rules: most captures wait in the inbox; a rule the user allowed may accept or
ignore one. Content a run read from outside (mail, web, files) marks the capture untrusted, and
untrusted captures always wait for the user.
"""

import hashlib
from collections.abc import Awaitable, Callable, Mapping
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.captures_protocol import (
    CAPTURE_KINDS,
    Capture,
    CaptureKind,
    CaptureNotFound,
    CaptureSource,
    InvalidCapture,
)

from .tools import Tool, ToolContext, ToolError, ToolResult

type Submit = Callable[[TenantContext, Capture], Awaitable[tuple[str, UUID | None]]]
"""Returns the outcome (``pending``, ``accepted`` or ``ignored``) and the capture id."""

_REPLIES = {
    "pending": "Saved to the user's inbox; it is added only after the user confirms.",
    "accepted": "Recorded: the user's rules accept this kind of capture without asking.",
    "ignored": "Not saved: the user asked to ignore captures like this one.",
}


def dedupe_key(bot: UUID, kind: str, text: str) -> str:
    digest = hashlib.sha256("".join(text.split()).casefold().encode()).hexdigest()[:24]
    return f"bot:{bot}:{kind}:{digest}"


def build_daily_tools(*, submit: Submit, ids: IdSource) -> list[Tool]:
    async def capture(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        kind = cast(CaptureKind, args["kind"])
        text = str(args["text"])
        proposal = args.get("proposal")
        if not isinstance(proposal, dict):
            raise ToolError("proposal must be an object")
        conversation = call.task.conversation_id
        draft = Capture(
            ids(),
            kind,
            text,
            proposal,
            CaptureSource(
                "conversation" if conversation else "workspace",
                str(conversation) if conversation else f"run:{call.run.id}",
                f"和{call.bot.name}的对话"[:80] if conversation else call.bot.name[:80],
            ),
            quote=str(args["quote"]) if args.get("quote") else None,
            bot_id=call.bot.id,
            trust="internal" if call.trust != "untrusted" else "untrusted",
            explicit=bool(args.get("explicit", False)) and call.trust != "untrusted",
            dedupe_key=dedupe_key(call.bot.id, kind, text),
        )
        try:
            outcome, _ = await submit(call.tenant, draft)
        except InvalidCapture as error:
            raise ToolError(f"Invalid capture field: {error}") from None
        except CaptureNotFound:
            raise ToolError("The capture refers to something that does not exist") from None
        except LookupError:
            raise ToolError("The goal, milestone or key result does not exist") from None
        return ToolResult(_REPLIES.get(outcome, _REPLIES["pending"]))

    return [
        Tool(
            "daily.capture",
            "Put something the user mentioned into their daily inbox for confirmation: a to-do,"
            " a calendar event, progress on one of their goals, or a fact worth remembering."
            " Use it when the user says something actionable in passing (「对了，周五要交台账」)."
            " Set explicit=true only when the user plainly asked you to record it (「记一下…」)."
            " Dates are ISO (2026-12-24 or 2026-12-24T15:00); times without a zone are the"
            " user's local time.",
            {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": cast(list[JsonValue], list(CAPTURE_KINDS))},
                    "text": {"type": "string", "minLength": 1, "maxLength": 300},
                    "quote": {"type": "string", "maxLength": 300},
                    "explicit": {"type": "boolean"},
                    "proposal": {
                        "type": "object",
                        "description": "todo: {title, due?, priority? 1-3, goal_id?};"
                        " event: {title, start, end?, all_day?, location?, kind?};"
                        " goal_progress: {goal_id, milestone_id | key_result_id, delta, note?};"
                        " memory: {text, kind? fact|preference|decision|procedure}",
                    },
                },
                "required": ["kind", "text", "proposal"],
                "additionalProperties": False,
            },
            "record.write",
            capture,
        )
    ]
