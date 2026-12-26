"""Learning bot tools (m31 §3.4; L-02): read the knowledge web, suggest points and links.

The gateway injects the two callables; suggestions are routed by the user's auto-accept settings
(``mantle.learning``), so a bot never accepts a link of a thinking type on the user's behalf.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.learning_protocol import (
    LINK_TYPES,
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
)

from .tools import ActionClass, Tool, ToolContext, ToolError, ToolResult

type Suggest = Callable[
    [TenantContext, UUID | None, UUID | None, list[JsonValue], list[JsonValue], str],
    Awaitable[str],
]
"""(ctx, source_id, space_id, nodes, links, trust) → a one-line summary for the bot."""
type GraphText = Callable[[TenantContext, UUID | None, str | None], Awaitable[str]]
type ChapterText = Callable[[TenantContext, UUID], Awaitable[str]]
type WriteSection = Callable[[TenantContext, UUID, int, str, JsonValue, str], Awaitable[str]]
"""(ctx, chapter_id, idx, title, blocks, author) → a one-line confirmation."""
type WriteQuestion = Callable[[TenantContext, dict[str, JsonValue], str], Awaitable[str]]


def _uuid(value: JsonValue | None) -> UUID | None:
    if value in (None, ""):
        return None
    try:
        return UUID(str(value))
    except ValueError:
        raise ToolError("Expected an id") from None


@dataclass(frozen=True, slots=True)
class LearningCall:
    """Duties have an authenticated principal and bot, without a chat or chat run."""

    tenant: TenantContext
    bot: Bot
    trust: TrustLevel = "untrusted"


type LearningHandler = Callable[
    [ToolContext | LearningCall, Mapping[str, JsonValue]], Awaitable[ToolResult]
]


def build_learning_tools(
    *,
    suggest: Suggest,
    graph_text: GraphText,
    chapter_text: ChapterText | None = None,
    write_section: WriteSection | None = None,
    write_question: WriteQuestion | None = None,
    suggest_edit: WriteQuestion | None = None,
    write_visual: WriteQuestion | None = None,
    explain_from_known: GraphText | None = None,
    scoped_explain: Callable[[ToolContext, UUID | None, str], Awaitable[str]] | None = None,
    duty_handlers: dict[str, LearningHandler] | None = None,
) -> list[Tool]:
    def define(
        name: str,
        description: str,
        schema: dict[str, JsonValue],
        action: ActionClass,
        handler: LearningHandler,
    ) -> Tool:
        if duty_handlers is not None:
            duty_handlers[name] = handler
        return Tool(name, description, schema, action, handler)

    async def from_known(
        call: ToolContext | LearningCall, args: Mapping[str, JsonValue]
    ) -> ToolResult:
        space = _uuid(args.get("space_id"))
        if "space_id" in args and space is None:
            raise ToolError("Expected a learning space id")
        concept = args.get("concept")
        if not isinstance(concept, str) or not concept.strip():
            raise ToolError("Expected a concept")
        try:
            if scoped_explain is not None:
                if not isinstance(call, ToolContext):
                    raise ToolError("Learning conversation required")
                return ToolResult(await scoped_explain(call, space, concept), trust="untrusted")
            assert explain_from_known is not None
            return ToolResult(await explain_from_known(call.tenant, space, concept))
        except LearningNotFound:
            raise ToolError("No such learning space") from None

    async def visual(call: ToolContext | LearningCall, args: Mapping[str, JsonValue]) -> ToolResult:
        assert write_visual is not None
        try:
            return ToolResult(await write_visual(call.tenant, dict(args), call.bot.name))
        except InvalidLearning as error:
            raise ToolError(f"Invalid visual: {error}") from None
        except LearningNotFound:
            raise ToolError("No such learning space or point") from None
        except LearningConflict:
            raise ToolError("A visual with this key already exists in the space") from None

    async def edit(call: ToolContext | LearningCall, args: Mapping[str, JsonValue]) -> ToolResult:
        assert suggest_edit is not None
        try:
            return ToolResult(await suggest_edit(call.tenant, dict(args), call.bot.name))
        except InvalidLearning as error:
            raise ToolError(f"Invalid edit: {error}") from None
        except LearningNotFound:
            raise ToolError("No such section") from None

    async def question(
        call: ToolContext | LearningCall, args: Mapping[str, JsonValue]
    ) -> ToolResult:
        assert write_question is not None
        try:
            return ToolResult(await write_question(call.tenant, dict(args), call.bot.name))
        except InvalidLearning as error:
            raise ToolError(f"Invalid question: {error}") from None
        except LearningNotFound:
            raise ToolError("No such book or point") from None

    async def chapter(
        call: ToolContext | LearningCall, args: Mapping[str, JsonValue]
    ) -> ToolResult:
        assert chapter_text is not None
        key = _uuid(args.get("chapter_id"))
        if key is None:
            raise ToolError("chapter_id is required")
        try:
            return ToolResult(await chapter_text(call.tenant, key))
        except LearningNotFound:
            raise ToolError("No such chapter") from None

    async def write(call: ToolContext | LearningCall, args: Mapping[str, JsonValue]) -> ToolResult:
        assert write_section is not None
        key = _uuid(args.get("chapter_id"))
        if key is None:
            raise ToolError("chapter_id is required")
        try:
            done = await write_section(
                call.tenant,
                key,
                int(cast(int, args.get("idx", 0))),
                str(args.get("title", "")),
                args.get("blocks"),
                call.bot.name,
            )
        except InvalidLearning as error:
            raise ToolError(f"Invalid section: {error}") from None
        except LearningNotFound:
            raise ToolError("No such chapter") from None
        except LearningConflict:
            raise ToolError("The chapter's outline is not approved yet, or it is final") from None
        return ToolResult(done)

    async def read(call: ToolContext | LearningCall, args: Mapping[str, JsonValue]) -> ToolResult:
        try:
            text = await graph_text(
                call.tenant, _uuid(args.get("space_id")), cast(str | None, args.get("query"))
            )
        except LearningNotFound:
            raise ToolError("No such learning space") from None
        return ToolResult(text)

    async def propose(
        call: ToolContext | LearningCall, args: Mapping[str, JsonValue]
    ) -> ToolResult:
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
        define(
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
        define(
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
        *(
            [
                define(
                    "learning.chapter",
                    "Read the writing brief of a chapter: outline, points, links and source excerpts.",
                    {
                        "type": "object",
                        "properties": {"chapter_id": {"type": "string", "maxLength": 36}},
                        "required": ["chapter_id"],
                        "additionalProperties": False,
                    },
                    "read",
                    chapter,
                ),
                define(
                    "learning.section.write",
                    "Write (or rewrite) one section of an approved chapter. Every sentence needs a"
                    " cite: {kind:'source', source_id, quote} | {kind:'link', link_id, quote} |"
                    " {kind:'calc', expr} | {kind:'reason'} (a question, a step of the reasoning or an example) |"
                    " {kind:'unsourced'}.",
                    {
                        "type": "object",
                        "properties": {
                            "chapter_id": {"type": "string", "maxLength": 36},
                            "idx": {"type": "integer", "minimum": 0, "maximum": 19},
                            "title": {"type": "string", "minLength": 1, "maxLength": 80},
                            "blocks": {"type": "array", "maxItems": 64},
                        },
                        "required": ["chapter_id", "idx", "title", "blocks"],
                        "additionalProperties": False,
                    },
                    "record.write",
                    write,
                ),
            ]
            if chapter_text is not None and write_section is not None
            else []
        ),
        *(
            [
                define(
                    "learning.question.write",
                    "Draft an exam question for a chapter (types: hot, blank, order, match, grid, tf,"
                    " single, multi, crash, short, case; shapes as in m31a §7). Drafts wait for the user.",
                    {
                        "type": "object",
                        "properties": {
                            "book_id": {"type": "string", "maxLength": 36},
                            "chapter_idx": {"type": "integer", "minimum": -1, "maximum": 49},
                            "node_id": {"type": "string", "maxLength": 36},
                            "type": {"type": "string", "maxLength": 8},
                            "body": {"type": "object"},
                            "answer": {},
                            "hints": {
                                "type": "array",
                                "items": {"type": "string", "maxLength": 200},
                                "maxItems": 3,
                            },
                            "explain": {"type": "string", "maxLength": 800},
                        },
                        "required": ["book_id", "chapter_idx", "type", "body"],
                        "additionalProperties": False,
                    },
                    "record.write",
                    question,
                )
            ]
            if write_question is not None
            else []
        ),
        *(
            [
                define(
                    "learning.edit.suggest",
                    "Suggest a rewrite of one block of a section (plainer, shorter, an example, a fix)."
                    " It waits for the user; you cannot apply it yourself.",
                    {
                        "type": "object",
                        "properties": {
                            "section_id": {"type": "string", "maxLength": 36},
                            "block_idx": {"type": "integer", "minimum": 0, "maximum": 63},
                            "edited": {"type": "string", "minLength": 1, "maxLength": 4000},
                            "reason": {"type": "string", "maxLength": 300},
                            "auto": {"type": "boolean"},
                        },
                        "required": ["section_id", "block_idx", "edited"],
                        "additionalProperties": False,
                    },
                    "record.write",
                    edit,
                )
            ]
            if suggest_edit is not None
            else []
        ),
        *(
            [
                define(
                    "learning.visual.write",
                    "Propose a diagram for the user's library: a component spec (m31a §3: components of"
                    " types tokens/vector/matrix/heatmap/pagetree/chain/lanes/numberline/bars/plot/flowbox/box/"
                    "arrow/label/bitmap/pictogram/svg/image, unique ids, steps with say or caption,"
                    " legend variables only, safe SVG or image prompts; steps act things out with send, move,"
                    " morph, hide, camera and {step} values) and its explanation (what,"
                    " legend, steps — one per spec step, ≥ 2 myths, remember, quiz {q, a}). It waits as a"
                    " candidate until the user approves.",
                    {
                        "type": "object",
                        "properties": {
                            "space_id": {"type": "string", "maxLength": 36},
                            "key": {"type": "string", "maxLength": 40},
                            "title": {"type": "string", "minLength": 1, "maxLength": 80},
                            "kind": {
                                "type": "string",
                                "enum": ["flow", "lab", "structure", "sequence"],
                            },
                            "spec": {"type": "object"},
                            "explanation": {"type": "object"},
                            "node_ids": {
                                "type": "array",
                                "items": {"type": "string", "maxLength": 36},
                                "maxItems": 12,
                            },
                        },
                        "required": ["space_id", "key", "title", "kind", "spec", "explanation"],
                        "additionalProperties": False,
                    },
                    "record.write",
                    visual,
                )
            ]
            if write_visual is not None
            else []
        ),
        *(
            [
                define(
                    "learning.explain_from_known",
                    "For 「用我懂的讲一遍」: the verified links from a concept to points the user already"
                    " knows (≤ 5). Use space_id to limit both points to one learning space."
                    " Build the explanation only from these.",
                    {
                        "type": "object",
                        "properties": {
                            "concept": {"type": "string", "minLength": 1, "maxLength": 60},
                            "space_id": {"type": "string", "minLength": 1, "maxLength": 36},
                        },
                        "required": ["concept"],
                        "additionalProperties": False,
                    },
                    "read",
                    from_known,
                )
            ]
            if explain_from_known is not None or scoped_explain is not None
            else []
        ),
    ]
