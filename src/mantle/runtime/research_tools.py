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
from mantle.substrate.research_citations_protocol import MAX_QUOTE, marks_in
from mantle.substrate.research_findings_protocol import (
    BaselineSource,
    ClaimStatus,
    FindingKind,
    FindingStatus,
)
from mantle.substrate.research_protocol import (
    ANALYSIS_RULE,
    BRIEF,
    IDEA_SLUG,
    VARIANT_SLUG,
    IdeaStatus,
    analysis_gaps,
    summary_gaps,
)
from mantle.substrate.research_records_protocol import DECISIONS

from .research_policy import (
    CITE,
    PLAN,
    QUEUE,
    WEEKLY,
    WEEKLY_WRITE,
    from_own_device,
    research_category,
    research_granted,
    research_project,
)
from .research_policy import RESEARCH_READS as RESEARCH_READS
from .research_policy import RESEARCH_WRITES as RESEARCH_WRITES
from .tools import ActionClass, Tool, ToolContext, ToolError, ToolResult, check_arguments

type ResearchCall = Callable[[ToolContext, str, str, JsonObject], Awaitable[str]]
type ResearchCite = Callable[[ToolContext, str, JsonObject], Awaitable[ToolResult]]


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
    "research.read": (
        "Read one archive entry in full, with its id and version, by ref: D-01 or M-01 "
        "(document), F-01 (finding), C-01 (paper claim), B-01, an idea or idea/variant, board:ID, or "
        "run:ID (everything a run logged: metrics by step, best values, checkpoints, events). "
        "Read it before you suggest a change to it. The ref boards lists the boards, what is "
        "logged to draw from, and how a board is written.",
        _object(ref=_text(160)),
    ),
    QUEUE: (
        "The experiment queue: what each device has left (GPU memory, CPU threads, memory), what "
        "runs there and how much it uses, and what waits and why. Read it before "
        "research.queue.plan.",
        _object(),
    ),
    PLAN: (
        "Decide how a waiting run uses a machine. It counts at once; the run keeps its place in "
        "the queue. mode: auto (a card to itself when one is empty, else part of a card if "
        "its memory fits; gpu_mem_gb is what it needs on each card, max_per_card how many may be "
        "on one, 2 unless given), exclusive (never shares; for timing) or cpu (no card). cpus (threads) and ram_gb go with any mode: the run "
        "waits until its device has that much left. min_mem_gb asks for cards with at least that "
        "much memory in total. A run goes to any device its code is ready on: once you have copied the "
        "code and data to another device and checked there that it starts, say ready_on (the device) "
        "and workdir (the folder there). device_id ties it to one device, only when it must be that "
        "one; anywhere=true undoes that. What you leave out goes back to its default, except these. reason says in a sentence what the numbers rest on; the "
        "owner sees it. Decide this yourself, without asking the owner.",
        _object(
            optional=(
                "gpus",
                "gpu_mem_gb",
                "max_per_card",
                "min_mem_gb",
                "cpus",
                "ram_gb",
                "device_id",
                "anywhere",
                "ready_on",
                "workdir",
            ),
            item_id=_ID,
            mode=_enum("auto", "exclusive", "cpu"),
            gpus={"type": "integer", "minimum": 0, "maximum": 16},
            gpu_mem_gb={"type": "number", "exclusiveMinimum": 0, "maximum": 1024},
            max_per_card={"type": "integer", "minimum": 1, "maximum": 16},
            min_mem_gb={"type": "number", "minimum": 0, "maximum": 1024},
            cpus={"type": "number", "exclusiveMinimum": 0, "maximum": 1024},
            ram_gb={"type": "number", "exclusiveMinimum": 0, "maximum": 16384},
            device_id=_ID,
            anywhere={"type": "boolean"},
            ready_on=_ID,
            workdir=_text(1024),
            reason=_text(300),
        ),
    ),
    WEEKLY: (
        "The weekly report being written: the experiments the server picked with their numbers, "
        "the findings and documents of the week, the rules a text has to keep, and what is "
        "written already. With doc, the text of one of those documents. Read it before "
        "research.weekly.write.",
        _object(optional=("doc",), doc=_ID),
    ),
    WEEKLY_WRITE: (
        "Write one part of the weekly report. It counts at once; writing a part again replaces "
        "it. The server fills in every number, chart and table. content by part:\n"
        "experiments {items: 1-5 of {ref, role: lead|edge|clue, title ≤28, why ≤80, design ≤100, "
        "result ≤120, metrics: up to 6 metric keys to draw, next ≤80}}\n"
        "figures {items: 1-3 of {ref, caption ≤60, nodes: 3-12 of {id, label ≤16, note ≤26, "
        "kind: input|module|new|loss|output}, edges: {from, to, label ≤12}}}\n"
        "findings {items: 1-6 of {ref: F-01, say ≤100, so ≤70: what it means}}\n"
        "paper {doc: id, say ≤120, items: up to 4 texts, gap ≤100}\n"
        "summary {headline ≤60, points: 1-3 of {text ≤80, ref}, next: 1-4 of {text ≤60, "
        "why ≤80}}, written last",
        _object(
            part=_enum("experiments", "figures", "findings", "paper", "summary"),
            content=_DATA,
        ),
    ),
    CITE: (
        "Cite a source. The server looks the quote up in the source, word for word, and returns a "
        "mark such as [^s3] to put right after the statement it supports; the reader sees a small "
        "number that opens the source. Give either ref or path. ref is what goes between double "
        "brackets: F-01, D-01, B-01, idea/variant, run:ID or paper:ID#anchor. path is a text file "
        "on a device, with device as its name or id (your own device when left out): cite the "
        "script that computed a number and the file it wrote, not only the conclusion. quote is "
        "copied exactly from the source, short but enough to find; for a measured value give its "
        "name, such as val/mR, or val/mR = 0.412. Write your own inference as [^推论:s3,s5] with "
        "the marks it rests on. For a web page use an ordinary Markdown link instead.",
        _object(
            optional=("ref", "device", "path"),
            ref=_text(160),
            device=_text(100),
            path=_text(1024),
            quote=_text(MAX_QUOTE),
        ),
    ),
    "research.idea.create": (
        "Suggest an idea. origin says in a sentence or two what was observed and what is to be "
        "tried, with [[F-01]] or [[D-04]] for the rest; do not copy what those already say.",
        _object(
            optional=("origin",),
            slug={**_text(48), "pattern": f"^{IDEA_SLUG.pattern}$"},
            title=_text(120),
            origin=_text(BRIEF["origin"]),
        ),
    ),
    "research.idea.update": (
        "Suggest a new text for an idea: read it with research.read first, then give its id and "
        "version and only the fields that change, each as the whole new Markdown. origin says "
        "in a sentence or two what was observed and what is to be tried. Refer to what a finding, "
        "document or paper already says with [[F-01]] or [[D-04]] instead of copying it; what is "
        "nowhere else yet and needs room goes into a finding or document first. Progress and "
        "results belong to the variants and to conclusion.",
        _object(
            optional=("title", "origin", "conclusion", "status", "tags"),
            idea_id=_ID,
            version=_VERSION,
            title=_text(120),
            origin=_text(BRIEF["origin"]),
            conclusion=_text(BRIEF["conclusion"]),
            status=_enum(*get_args(IdeaStatus.__value__)),
            tags={"type": "array", "maxItems": 16, "uniqueItems": True, "items": _text(40)},
        ),
    ),
    "research.variant.update": (
        "Suggest a new text for a variant: read it with research.read first, then give its id and "
        "version and only the fields that change. change_summary says what differs from its "
        "parent in one line; result_summary is the conclusion shown on the page. "
        "analysis is written once the run is over and explains why, it does not repeat the "
        "metrics. It is refused when a part is missing. " + ANALYSIS_RULE + " "
        "decision says what follows: keep, drop, retest (more seeds or a missing control) or "
        "combine. Refer to longer analysis with [[F-01]].",
        _object(
            optional=(
                "title",
                "change_summary",
                "result_summary",
                "status",
                "analysis",
                "decision",
            ),
            variant_id=_ID,
            version=_VERSION,
            title=_text(120),
            change_summary=_text(BRIEF["change_summary"]),
            result_summary=_text(BRIEF["result_summary"]),
            status=_enum("idea", "ready", "done", "abandoned"),
            analysis=_text(BRIEF["analysis"]),
            decision=_object(do=_enum(*DECISIONS), why=_text(300)),
        ),
    ),
    "research.variant.derive": (
        "Suggest a variant and say in one line what changes. parent_id is the variant the change was "
        "made on, also when it belongs to another idea: the score counts only what is gained over "
        "it. Leave it out only if it starts from nothing on record.",
        _object(
            optional=("parent_id",),
            idea_id=_ID,
            parent_id=_ID,
            slug={**_text(48), "pattern": f"^{VARIANT_SLUG.pattern}$"},
            title=_text(120),
            change_summary=_text(BRIEF["change_summary"]),
        ),
    ),
    "research.finding.add": (
        "Suggest a finding with run or variant evidence. A phenomenon or problem seen before any "
        "experiment needs none, but its body cites where it was seen, with research.cite.",
        _object(
            optional=("evidence",),
            kind=_enum(*get_args(FindingKind.__value__)),
            title=_text(200),
            body=_text(20000),
            evidence=_EVIDENCE,
        ),
    ),
    "research.doc.draft": (
        "Draft a project document in Markdown for the research library: kind domain explains the "
        "field, a dataset or a method; kind manual describes how to do something here. Formulas "
        "go between dollar signs. State only what you have read. Cite each fact with research.cite "
        "and put the mark it returns, such as [^s3], after the statement; [^推论:s3,s5] marks your "
        "own inference and what it rests on. To mention an object without citing it write "
        "[[F-01]], [[idea/variant]], [[run:ID]] or [[paper:ID#anchor]]. A draft with other marks, "
        "such as 〔引〕, 【引】 or [^1], is refused. At most 18000 characters. To revise a saved "
        "document give its code, such as D-02, in updates and hand in the whole new text: the "
        "owner sees what changed and it becomes that document's next version.",
        _object(
            optional=("updates",),
            updates={"type": "string", "pattern": "^[DM]-[0-9]{2,4}$"},
            kind=_enum("domain", "manual"),
            name=_text(200),
            summary=_text(1000),
            text=_text(18000),
        ),
    ),
    "research.finding.update": (
        "Suggest a change to a finding: a status with the run or variant that supports it, or a "
        "better title or body, given whole. Read it with research.read first.",
        _object(
            optional=("status", "evidence", "kind", "title", "body"),
            finding_id=_ID,
            version=_VERSION,
            kind=_enum(*get_args(FindingKind.__value__)),
            title=_text(200),
            body=_text(20000),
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
        "Suggest a baseline, one call for each method. Numbers written down somewhere (paper, "
        "document, log of an earlier evaluation) are source reported: put all their metrics in "
        "metrics and in citation where they are written, such as [[D-03]] or the file. For "
        "source reproduced supply a validation run or test evaluation of this project; its numbers "
        "come from what the script logged. The same numbers are taken once.",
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
        "Suggest a board: a new one with name, or a change to one with its board_id and version. "
        "research.read with the ref boards first: it shows how one is written and which metrics "
        "there are. When a run has no metrics yet, load them first: mantle device sdk import FILE "
        "--run RUN_ID --step epoch, on the device that has the file.",
        _object(
            optional=("board_id", "version", "name"),
            board_id=_ID,
            version=_VERSION,
            name=_text(120),
            definition=_DATA,
        ),
    ),
    "research.snapshot.create": (
        "Suggest a snapshot specification.",
        _object(kind=_enum(*get_args(SnapshotKind.__value__)), spec=_DATA),
    ),
}

_CHANGES = {
    "research.idea.update": {"title", "origin", "conclusion", "status", "tags"},
    "research.variant.update": {
        "title",
        "change_summary",
        "result_summary",
        "status",
        "analysis",
        "decision",
    },
    "research.finding.update": {"status", "kind", "title", "body"},
}
"""What an update may change; it has to change something."""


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
    if name == CITE:
        # One source: an object by reference, or a file by its place.
        return ("ref" in args) != ("path" in args) and not ("ref" in args and "device" in args)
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
    if name in _CHANGES and not _CHANGES[name] & args.keys():
        return False
    if name == "research.finding.update" and "status" in args and "evidence" not in args:
        return False
    if name == "research.finding.add" and "evidence" not in args:
        return args["kind"] in ("phenomenon", "problem") and bool(marks_in(str(args["body"])))
    if name == "research.board.design":
        return ("board_id" in args) == ("version" in args) and (
            "board_id" in args or "name" in args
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
    problem = check_arguments(_SCHEMAS[name][1], dict(args))
    if problem:
        raise ToolError(f"Invalid research arguments: {problem[:300]}.")
    if name == "research.variant.update":
        gaps = summary_gaps(str(args.get("result_summary", "")))
        gaps += analysis_gaps(str(args["analysis"])) if "analysis" in args else []
        if gaps:
            raise ToolError(f"没有写入，还要改：{'；'.join(gaps)}。\n{ANALYSIS_RULE}")
    try:
        if _valid(name, dict(args)):
            return scope
    except (ValueError, TypeError, OverflowError, RecursionError):
        pass
    raise ToolError(
        "Invalid research arguments: each field is allowed, but they do not fit together or an id "
        f"is malformed. Read the description of {name} again."
    )


def _tool(name: str, callback: ResearchCall) -> Tool:
    description, schema = _SCHEMAS[name]
    if name in RESEARCH_WRITES and name not in (PLAN, WEEKLY_WRITE):
        description += " Draft only. Nothing is executed. The user must confirm separately."

    async def handle(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        scope = validate_research(call, name, args)
        content = await callback(call, name, scope, deepcopy(dict(args)))
        return ToolResult(content, trust="untrusted", references=(f"task:{call.task.id}",))

    category = research_category(name)
    if category not in {"read", "record.write", "job.move", "job.launch"}:
        raise ValueError("Unknown research tool policy")
    return Tool(name, description, deepcopy(schema), cast(ActionClass, category), handle)


def _cite_tool(callback: ResearchCite) -> Tool:
    description, schema = _SCHEMAS[CITE]

    async def handle(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        return await callback(call, validate_research(call, CITE, args), dict(args))

    return Tool(CITE, description, deepcopy(schema), "read", handle, timeout_s=90)


def build_research_tools(
    read: ResearchCall, propose: ResearchCall | None = None, cite: ResearchCite | None = None
) -> list[Tool]:
    tools = [_tool(name, read) for name in sorted(RESEARCH_READS)]
    if propose is not None:
        tools.extend(_tool(name, propose) for name in RESEARCH_WRITES)
    if cite is not None:
        tools.append(_cite_tool(cite))
    return tools
