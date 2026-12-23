"""Task-bound, read-only research inspection and proposals (m32 §3.4).

The second callback may persist a candidate only. No experimental operation or
confirmation endpoint is reachable through this adapter.
"""

import json
import math
import re
from collections.abc import Awaitable, Callable, Mapping
from copy import deepcopy
from datetime import datetime
from typing import cast, get_args
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.substrate.reminders_protocol import REMIND
from mantle.substrate.research_boards_protocol import SnapshotKind
from mantle.substrate.research_findings_protocol import (
    BaselineSource,
    ClaimStatus,
    FindingKind,
    FindingStatus,
)
from mantle.substrate.research_protocol import IDEA_SLUG, VARIANT_SLUG

from .research_policy import RESEARCH_READS as RESEARCH_READS
from .research_policy import RESEARCH_WRITES as RESEARCH_WRITES
from .research_policy import from_own_device, research_category, research_granted, research_project
from .tools import ActionClass, Tool, ToolContext, ToolError, ToolResult, check_arguments

type ResearchCall = Callable[[ToolContext, str, str, JsonObject], Awaitable[str]]


def _text(limit: int) -> JsonObject:
    return {"type": "string", "minLength": 1, "maxLength": limit}


def _enum(*values: str) -> JsonObject:
    return {"type": "string", "enum": list(values)}


def _object(*, optional: tuple[str, ...] = (), **fields: JsonObject) -> JsonObject:
    return {
        "type": "object",
        "properties": dict(fields),
        "additionalProperties": False,
        "required": [k for k in fields if k not in optional],
    }


_ID: JsonObject = {"type": "string", "format": "uuid", "minLength": 36, "maxLength": 36}
_VERSION: JsonObject = {"type": "integer", "minimum": 1, "maximum": 2**31 - 1}
_EVIDENCE: JsonObject = {
    "type": "array",
    "minItems": 1,
    "maxItems": 20,
    "uniqueItems": True,
    "items": _object(kind=_enum("run", "variant"), id=_ID),
}
_DATA: JsonObject = {"type": "object", "minProperties": 1}
_SCHEMAS: dict[str, tuple[str, JsonObject]] = {
    REMIND: (
        "Set a reminder for yourself in this project chat, at most 30 days ahead (m32 §0.4). "
        "At the due time you are woken here with the note and continue with your usual tools. "
        "Supply exactly one of at (ISO timestamp with offset) or after (whole seconds). "
        "context_refs contains only research run UUIDs in this project. Never include secrets.",
        _object(
            optional=("at", "after", "context_refs"),
            at={**_text(40), "format": "date-time"},
            after={"type": "integer", "minimum": 1, "maximum": 2592000},
            note=_text(600),
            context_refs={"type": "array", "maxItems": 8, "uniqueItems": True, "items": _ID},
        ),
    ),
    "research.ideas": ("List the current project's ideas.", _object()),
    "research.idea": ("Read an idea.", _object(id=_ID)),
    "research.variant": ("Read a variant.", _object(id=_ID)),
    "research.search": (
        "Search this project's research archive, papers included.",
        _object(q=_text(200)),
    ),
    "research.backlinks": (
        "Read what refers to an archive entry, in texts and by link.",
        _object(id=_ID),
    ),
    "research.codebase": (
        "Read this project's base codebase cards: overview, frameworks, datasets, models and "
        "losses (names and structure; read code excerpts with the SDK on a device).",
        _object(),
    ),
    "research.idea.create": (
        "Suggest an idea.",
        _object(
            optional=("origin",),
            slug={**_text(48), "pattern": f"^{IDEA_SLUG.pattern}$"},
            title=_text(120),
            origin=_text(8000),
        ),
    ),
    "research.variant.derive": (
        "Suggest a child variant and describe the change.",
        _object(
            idea_id=_ID,
            parent_id=_ID,
            slug={**_text(48), "pattern": f"^{VARIANT_SLUG.pattern}$"},
            title=_text(120),
            change_summary=_text(2000),
        ),
    ),
    "research.finding.add": (
        "Suggest a finding with run or variant evidence.",
        _object(
            kind=_enum(*get_args(FindingKind.__value__)),
            title=_text(200),
            body=_text(20000),
            evidence=_EVIDENCE,
        ),
    ),
    "research.doc.draft": (
        "Draft a project document in Markdown for the research library: kind domain explains the "
        "field, a dataset or a method; kind manual describes how to do something here. Formulas "
        "go between dollar signs. State only what you have read, and say where it comes from "
        "with a reference the reader can open: [[F-01]] for a finding, claim, document, baseline "
        "or figure by code, [[idea/variant]] for an experiment, [[run:ID]] for a run, and "
        "[[paper:ID#anchor]] for a paragraph of a paper. Never invent marks such as 〔引〕 or 【引】; "
        "say plainly when something is your own inference. At most 18000 characters.",
        _object(
            kind=_enum("domain", "manual"),
            name=_text(200),
            summary=_text(1000),
            text=_text(18000),
        ),
    ),
    "research.finding.update": (
        "Suggest an evidence-backed finding status.",
        _object(
            finding_id=_ID,
            version=_VERSION,
            status=_enum(*get_args(FindingStatus.__value__)),
            evidence=_EVIDENCE,
        ),
    ),
    "research.claim.update": (
        "Suggest a claim assessment.",
        _object(
            claim_id=_ID,
            version=_VERSION,
            status=_enum(*get_args(ClaimStatus.__value__)),
            note=_text(4000),
        ),
    ),
    "research.queue.submit": (
        "Recommend queuing a variant.",
        _object(variant_id=_ID, reason=_text(1000)),
    ),
    "research.queue.reorder": (
        "Suggest a complete queue order.",
        _object(
            revision={**_VERSION, "minimum": 0},
            item_ids={
                "type": "array",
                "items": _ID,
                "minItems": 1,
                "maxItems": 500,
                "uniqueItems": True,
            },
        ),
    ),
    "research.run.stop": (
        "Recommend stopping a run and explain why.",
        _object(run_id=_ID, reason=_text(1000)),
    ),
    "research.baseline.register": (
        "Suggest a baseline. Cite reported values. For reproduced metrics supply a validation run or test evaluation.",
        _object(
            optional=("run_id", "citation", "test_eval_id"),
            method=_text(120),
            source=_enum(*get_args(BaselineSource.__value__)),
            eval_set=_enum("val", "test"),
            metrics={
                "type": "object",
                "minProperties": 1,
                "maxProperties": 50,
                "additionalProperties": {"type": "number"},
            },
            run_id=_ID,
            citation=_text(500),
            test_eval_id=_ID,
        ),
    ),
    "research.test_eval.request": (
        "Recommend a test evaluation. Always requires user approval.",
        _object(variant_id=_ID, run_id=_ID, reason=_text(1000)),
    ),
    "research.board.design": (
        "Suggest a board definition.",
        _object(board_id=_ID, version=_VERSION, definition=_DATA),
    ),
    "research.snapshot.create": (
        "Suggest a snapshot specification.",
        _object(kind=_enum(*get_args(SnapshotKind.__value__)), spec=_DATA),
    ),
}


def _uuid(value: object) -> bool:
    return isinstance(value, str) and str(UUID(value)) == value


def _valid(name: str, args: JsonObject) -> bool:
    if name not in _SCHEMAS or check_arguments(_SCHEMAS[name][1], args):
        return False
    raw = json.dumps(args, allow_nan=False, ensure_ascii=False).encode()
    if len(raw) > 65536 or b"\\u0000" in raw:
        return False
    for key, value in args.items():
        if isinstance(value, str) and not value.strip():
            return False
        if (key == "id" or key.endswith("_id")) and not _uuid(value):
            return False
        if key == "slug":
            pattern = IDEA_SLUG if name == "research.idea.create" else VARIANT_SLUG
            if not isinstance(value, str) or pattern.fullmatch(value) is None:
                return False
        if key in {"definition", "spec", "item_ids", "evidence", "metrics"} and not value:
            return False
    if name == REMIND:
        if ("at" in args) == ("after" in args):
            return False
        if "at" in args:
            stamp = str(args["at"])
            if (
                not re.fullmatch(
                    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
                    stamp,
                )
                or datetime.fromisoformat(stamp).tzinfo is None
            ):
                return False
        refs = args.get("context_refs", [])
        return (
            isinstance(refs, list)
            and all(_uuid(i) for i in refs)
            and len(set(refs)) == len(refs)
            and len(str(args["note"]).encode()) <= 1800
        )
    evidence = args.get("evidence")
    if isinstance(evidence, list):
        seen = set[tuple[str, str]]()
        for item in evidence:
            if not isinstance(item, dict) or not _uuid(item["id"]):
                return False
            seen.add((str(item["kind"]), str(item["id"])))
        return len(seen) == len(evidence)
    order = args.get("item_ids")
    if isinstance(order, list):
        return all(_uuid(i) for i in order) and len(set(order)) == len(order)
    metrics = args.get("metrics")
    if isinstance(metrics, dict):
        if len(metrics) > 50 or any(
            not key.strip()
            or len(key) > 120
            or isinstance(v, bool)
            or not isinstance(v, int | float)
            or not math.isfinite(v)
            for key, v in metrics.items()
        ):
            return False
        if args["source"] == "reported":
            return "citation" in args and "run_id" not in args and "test_eval_id" not in args
        return ("test_eval_id" if args["eval_set"] == "test" else "run_id") in args
    return True


def validate_research(call: ToolContext, name: str, args: Mapping[str, JsonValue]) -> str:
    """Resolve scope from a live task. Check before requesting approval and before dispatch."""
    acp = from_own_device(call.bot, call.trust, call.tainted_by)
    scope = research_project(call.bot, call.task.scope_id, call.tenant.user_id, acp=acp)
    if (
        not scope
        or not research_granted(call.bot, scope, name)
        or call.task.bot_id != call.bot.id
        or call.run.bot_id != call.bot.id
        or call.task.id != call.run.task_id
        or call.run.status != "running"
        or (
            name in RESEARCH_WRITES
            and (not call.invocation or call.invocation.get("mcp" if acp else "name") != name)
        )
    ):
        raise ToolError("Research tool unavailable.")
    try:
        if _valid(name, dict(args)):
            return scope
    except (ValueError, TypeError, OverflowError, RecursionError):
        pass
    raise ToolError("Invalid research arguments.")


def _tool(name: str, callback: ResearchCall) -> Tool:
    description, schema = _SCHEMAS[name]
    if name in RESEARCH_WRITES:
        description += " Draft only. Nothing is executed. The user must confirm separately."

    async def handle(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        scope = validate_research(call, name, args)
        content = await callback(call, name, scope, deepcopy(dict(args)))
        return ToolResult(content, trust="untrusted", references=(f"task:{call.task.id}",))

    category = research_category(name)
    if category not in {"read", "record.write", "job.move", "job.launch"}:
        raise ValueError("Unknown research tool policy")
    return Tool(name, description, deepcopy(schema), cast(ActionClass, category), handle)


def build_research_tools(read: ResearchCall, propose: ResearchCall | None = None) -> list[Tool]:
    tools = [_tool(name, read) for name in sorted(RESEARCH_READS)]
    if propose is not None:
        tools.extend(_tool(name, propose) for name in RESEARCH_WRITES)
    return tools
